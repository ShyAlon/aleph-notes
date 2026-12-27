import json
from types import SimpleNamespace
import numpy as np
import pytest
import soundfile as sf
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from aleph_backend.transcription.accurate import owned_segments,audio_window,HEBREW_MODEL
from aleph_backend.transcription.transcriber import Transcriber
from aleph_backend.config.config import Config
from aleph_backend.monitoring.control import ProcessingPaused
from aleph_backend.review.text import bulk_eligible


def fixture(tmp_path,count=2):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);segments=SegmentRepository(db)
    m=repo.create('future',retain_audio=True);repo.end(m['id'])
    with db.connect() as sql:
        sql.execute("UPDATE meetings SET accurate_status='pending' WHERE id=?",(m['id'],))
        for i in range(count):
            path=tmp_path/f'{i}.flac';sf.write(path,np.zeros(30*16000),16000)
            sql.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status,language) VALUES(?,?,?,?,?,'done','he')",(m['id'],i,i*30,30,str(path)))
            sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,?,?,?,?)',(m['id'],i,i*30,i*30+1,'live'))
    return db,repo,segments,m


def test_overlap_assigns_each_word_to_only_one_chunk_and_marks_low_confidence():
    words=[SimpleNamespace(start=1,end=1.5,word=' קודם',probability=1),SimpleNamespace(start=2,end=3,word=' עכשיו',probability=.2)]
    row=SimpleNamespace(start=1,end=3,text='קודם עכשיו',words=words,avg_logprob=0,no_speech_prob=0)
    result=owned_segments([row],28,dict(start_sec=30,duration=30))
    assert len(result)==1 and result[0][2]=='עכשיו' and result[0][4]
    assert result[0][0]==0 and result[0][3][0]['end']==1


def test_audio_gaps_fail_instead_of_inventing_silence(tmp_path):
    path=tmp_path/'a.flac';sf.write(path,np.zeros(16000),16000)
    with pytest.raises(ValueError,match='Missing audio'):audio_window([dict(path=str(path),start_sec=0,duration=1)],0,2)


def test_accurate_checkpoints_are_atomic_and_resume_without_repeating(tmp_path):
    db,repo,segments,m=fixture(tmp_path)
    calls=[]
    class ASR:
        def transcribe_accurate(self,chunk,chunks):
            calls.append(chunk['chunk_number']);return [(0,1,'accurate',None,True)]
    worker=TranscriptionWorker(db,segments,ASR())
    assert worker.step() and calls==[0]
    assert db.all('SELECT accurate_done FROM chunks ORDER BY chunk_number')==[{'accurate_done':1},{'accurate_done':0}]
    restarted=TranscriptionWorker(db,segments,ASR())
    assert restarted.step() and calls==[0,1]
    restarted.step()
    assert repo.get(m['id'])['accurate_status']=='done'
    assert [r['transcript'] for r in segments.list(m['id'])]==['accurate','accurate']
    assert all(r['recognition_uncertain'] for r in segments.list(m['id']))
    saved=db.all('SELECT segments_json FROM live_transcript_chunks')
    assert len(saved)==2 and all(json.loads(r['segments_json'])[0]['transcript']=='live' for r in saved)


def test_pause_during_accurate_inference_preserves_current_chunk(tmp_path):
    db,repo,segments,m=fixture(tmp_path,1)
    class ASR:
        def transcribe_accurate(self,chunk,chunks):
            with db.connect() as sql:sql.execute('UPDATE meetings SET processing_paused=1')
            return [(0,1,'changed')]
    worker=TranscriptionWorker(db,segments,ASR())
    with pytest.raises(ProcessingPaused):worker.step()
    assert segments.list(m['id'])[0]['transcript']=='live'
    assert db.all('SELECT accurate_done FROM chunks')[0]['accurate_done']==0


def test_failure_preserves_live_text_and_audio(tmp_path):
    db,repo,segments,m=fixture(tmp_path,1)
    class ASR:
        def transcribe_accurate(self,*args):raise ValueError('missing cached model')
    assert TranscriptionWorker(db,segments,ASR()).step()
    assert repo.get(m['id'])['accurate_status']=='failed'
    assert segments.list(m['id'])[0]['transcript']=='live'
    assert (tmp_path/'0.flac').exists()


def test_models_route_hebrew_and_english_without_network(monkeypatch):
    t=Transcriber(Config(),profile_provider=lambda path:dict(transcription_model='hebrew'))
    t.loader_for('fake','he')
    assert t.loader.config.model==HEBREW_MODEL and t.loader.config.local_model_only
    t.loader_for('fake','en')
    assert t.loader.config.model=='large-v3-turbo'
    t.loader_for('fake',None)
    assert t.loader.config.model=='large-v3-turbo'


def test_unresolved_audio_is_never_bulk_accepted():
    assert not bulk_eligible(dict(decision='pending',blocked=0,original='הידים',proposed='העדים',audio_unresolved=1))


def test_future_defaults_and_original_comparison_endpoint(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from test_pipeline import Capture,Transcriber as Fake
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    class ASR(Fake):
        def transcribe_accurate(self,chunk,chunks):return [(0,1,'refined passage',None,True)]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,ASR())) as client:
        assert client.get('/settings').json()['transcription_model']=='hebrew_large'
        m=client.post('/start',json={}).json();id=m['id']
        client.post('/stop')
        service=client.app.state.service
        assert service.meetings.get(id)['accurate_status']=='disabled'
        assert service.meetings.get(id)['retain_audio']==1
        assert client.post('/meeting/'+id+'/review',json={}).status_code==409
        assert client.post('/meeting/'+id+'/audio/cleanup').status_code==409
        client.post('/meeting/'+id+'/process')
        client.post('/meeting/'+id+'/process?stage=accurate')
        service.worker.step() # requested ASR
        live=client.get('/meeting/'+id+'/live-transcript').json()
        assert live and live[0]['transcript']!='refined passage'
        service.worker.step() # accurate pass, commit snapshot
        service.worker.step() # finalize state
        assert client.get('/meeting/'+id+'/live-transcript').json()[0]['transcript']==live[0]['transcript']
        assert client.get('/meeting/'+id).json()['segments'][0]['transcript']=='refined passage'
        assert client.get('/meetings').json()[0]['processing']['label']=='Transcribed'


def test_audio_clip_is_bounded_and_uses_retained_samples(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from test_pipeline import Capture,Transcriber as Fake
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Fake())) as client:
        id=client.post('/start',json={}).json()['id'];client.post('/stop')
        response=client.get('/meeting/'+id+'/audio-clip?start=0&end=1')
        assert response.status_code==200 and response.content.startswith(b'RIFF')
        assert response.headers['cache-control']=='no-store'
        assert client.get('/meeting/'+id+'/audio-clip?start=0&end=50').status_code==422
        assert client.get('/meeting/'+id+'/audio-clip?start=nan&end=1').status_code==422


def test_low_confidence_without_llm_edit_still_gets_audio_and_listening_flag(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from test_pipeline import Capture,Transcriber as Fake
    from test_manual_review import Engine,ready
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    class NoEdits(Engine):
        def correct(self,*args):return []
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Fake(),review_engine=NoEdits())) as client:
        id=ready(client)
        service=client.app.state.service
        with service.db.connect() as sql:sql.execute('UPDATE segments SET recognition_uncertain=1 WHERE meeting_id=?',(id,))
        checked=[]
        def verify(*args):checked.append(True);raise ValueError('unreadable audio')
        service.reviewer.verifier=verify
        # ready() does not retain audio; this should still yield a listening flag.
        client.post('/meeting/'+id+'/review',json={});service.worker.step()
        job=client.get('/meeting/'+id+'/review').json()
        assert job['state']=='ready' and len(job['proposals'])==1
        p=job['proposals'][0]
        assert p['original']==p['proposed'] and p['audio_unresolved']==1
        assert 'Needs listening' in p['reason']
        assert client.post('/meeting/'+id+'/review/accept-all',json={}).json()['accepted_count']==0


def test_model_change_on_retry_restarts_quality_only_and_preserves_baseline(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from test_pipeline import Capture,Transcriber as Fake
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    checks=[]
    class ASR(Fake):
        def transcribe_accurate(self,chunk,chunks):
            assert s.db.all('SELECT accurate_done FROM chunks WHERE meeting_id=?',(id,))[0]['accurate_done']==0
            checks.append(True)
            return [(0,.1,'refined passage')]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,ASR())) as client:
        id=client.post('/start',json={}).json()['id'];client.post('/stop')
        s=client.app.state.service
        with s.db.connect() as sql:
            sql.execute("UPDATE meetings SET accurate_status='failed',transcription_model='hebrew' WHERE id=?",(id,))
            sql.execute("UPDATE chunks SET status='done',accurate_done=1 WHERE meeting_id=?",(id,))
            sql.execute("INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,0,.1,'baseline text')",(id,))
        assert client.post('/meeting/'+id+'/accurate/retry?model=multilingual',json={}).status_code==200
        assert s.meetings.get(id)['transcription_model']=='multilingual'
        assert client.get('/processing/queue').json()[0]['stage']=='accurate'
        assert s.db.all('SELECT accurate_done FROM chunks WHERE meeting_id=?',(id,))[0]['accurate_done']==1  # queued, not executed yet
        assert s.worker.step()
        assert checks==[True]
        assert client.get('/meeting/'+id+'/live-transcript').json()[0]['transcript']=='baseline text'


def test_commit_error_rolls_back_live_snapshot_and_progress(tmp_path):
    db,repo,segments,m=fixture(tmp_path,1)
    chunk=db.all('SELECT * FROM chunks')[0]
    with pytest.raises(ValueError):segments.complete(chunk,[(0,1,'new'),('invalid',)],accurate=True)
    assert segments.list(m['id'])[0]['transcript']=='live'
    assert db.all('SELECT * FROM live_transcript_chunks')==[]
    assert db.all('SELECT accurate_done FROM chunks')[0]['accurate_done']==0


def test_speaker_alignment_preserves_low_confidence(tmp_path):
    db,repo,segments,m=fixture(tmp_path,1)
    with db.connect() as sql:
        sql.execute("UPDATE meetings SET accurate_status='done',diarization_status='pending'")
        sql.execute('UPDATE segments SET recognition_uncertain=1')
    class Speaker:
        def diarize(self,chunks):return [(0,30,'A')]
    worker=TranscriptionWorker(db,segments,object(),diarizer=Speaker())
    assert worker.step()
    row=segments.list(m['id'])[0]
    assert row['speaker']=='Speaker #1' and row['recognition_uncertain']==1


def test_full_hebrew_model_is_default_and_routes_only_explicit_hebrew():
    from aleph_backend.transcription.accurate import HEBREW_LARGE_MODEL
    from aleph_backend.models.settings import Settings
    assert Settings().transcription_model=='hebrew_large'
    t=Transcriber(Config(),profile_provider=lambda path:dict(transcription_model='hebrew_large'))
    t.loader_for('fake','he')
    assert t.loader.config.model==HEBREW_LARGE_MODEL and t.loader.config.local_model_only
    t.loader_for('fake','en')
    assert t.loader.config.model=='large-v3-turbo'
    t.loader_for('fake',None)
    assert t.loader.config.model=='large-v3-turbo'


def test_full_model_waits_for_more_memory_before_loading(tmp_path):
    db,repo,segments,m=fixture(tmp_path,1)
    class ASR:
        loader=SimpleNamespace(model=None)
        profile_provider=staticmethod(lambda path:dict(transcription_model='hebrew_large',transcription_language='he'))
        def transcribe_accurate(self,*args):raise AssertionError('Must wait for memory before loading')
    worker=TranscriptionWorker(db,segments,ASR(),monitor=lambda:dict(available_bytes=3*1024**3))
    assert worker.step() is False
    assert worker.memory_status['paused'] and worker.memory_status['required_bytes']==4*1024**3
    assert db.all('SELECT accurate_done FROM chunks')[0]['accurate_done']==0


def test_two_minute_accurate_chunk_retains_two_seconds_of_context_each_side(monkeypatch):
    window=[];called=[]
    def audio(chunks,left,right):
        window.append((left,right));return np.zeros(round((right-left)*16000),dtype=np.float32)
    class Engine:
        def transcribe(self,audio,**kwargs):
            called.append(len(audio));return [],None
    monkeypatch.setattr('aleph_backend.transcription.accurate.audio_window',audio)
    transcriber=Transcriber(Config())
    monkeypatch.setattr(transcriber,'loader_for',lambda *args:SimpleNamespace(load=lambda:Engine()))
    chunks=[dict(path=f'{i}.flac',start_sec=i*120,duration=120,language='he') for i in range(3)]
    assert transcriber.transcribe_accurate(chunks[1],chunks)==[]
    assert window==[(118,242)] and called==[124*16000]
