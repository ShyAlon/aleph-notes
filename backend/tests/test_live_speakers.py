import json
from types import SimpleNamespace
import numpy as np
import pytest
from fastapi.testclient import TestClient
from aleph_backend.diarization.live import match_speakers,visible_segments
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from test_pipeline import Capture,Transcriber


def candidates(reverse=False):
    return [dict(speaker='LOCAL_A',embedding=[0,1,0] if reverse else [1,0,0],seconds=8),dict(speaker='LOCAL_B',embedding=[1,0,0] if reverse else [0,1,0],seconds=8)]


def words():return [dict(start=0,end=5,text='first '),dict(start=10,end=15,text='second '),dict(start=22,end=25,text='uncertain')]


class Voices:
    pause_check=None
    progress_callback=None
    def available(self):return True
    def diarize_chunk(self,chunk):
        return dict(candidates=candidates(chunk['chunk_number']%2==1),turns=[(0,10,'LOCAL_A'),(10,20,'LOCAL_B'),(20,30,None)])


def test_identity_survives_local_label_changes_and_bad_embeddings():
    mapping,added=match_speakers([],candidates())
    assert mapping==dict(LOCAL_A='Speaker #1',LOCAL_B='Speaker #2')
    mapping,more=match_speakers(added,candidates(True))
    assert mapping==dict(LOCAL_A='Speaker #2',LOCAL_B='Speaker #1') and not more
    uncertain=[dict(speaker='short',embedding=[1,0,0],seconds=.5),dict(speaker='ambiguous',embedding=[.7,.7,0],seconds=5),dict(speaker='invalid',embedding=[float('nan'),0,0],seconds=5),dict(speaker='different_model',embedding=[1,0],seconds=5)]
    mapping,more=match_speakers(added,uncertain)
    assert all(value is None for value in mapping.values()) and not more


def setup_chunks(tmp_path):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);segments=SegmentRepository(db)
    m=repo.create('session',speaker_labels=True,retain_audio=True)
    with db.connect() as sql:
        sql.execute('UPDATE meetings SET live_speakers=1')
        for i in range(2):
            sql.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status,live_speaker_status) VALUES(?,?,?,?,?,'done','pending')",(m['id'],i,i*30,30,str(tmp_path/f'{i}.flac')))
            sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,words) VALUES(?,?,?,?,?,?)',(m['id'],i,i*30,i*30+25,'first second uncertain',json.dumps(words())))
    return db,repo,segments,m


def test_worker_live_labels_checkpoint_and_survive_accurate_pass(tmp_path):
    db,repo,segments,m=setup_chunks(tmp_path)
    class ASR:
        def transcribe_accurate(self,chunk,chunks):return [(0,25,'first second uncertain',words(),False)]
    now=[0.]
    worker=TranscriptionWorker(db,segments,ASR(),diarizer=Voices(),clock=lambda:now[0])
    assert worker.step();now[0]+=11
    # Recreate worker to prove anchors/checkpoints are durable.
    worker=TranscriptionWorker(db,segments,ASR(),diarizer=Voices(),clock=lambda:now[0])
    assert worker.step();now[0]+=11
    rows=segments.list(m['id'])
    assert [r['speaker'] for r in rows]==['Speaker #1','Speaker #2',None,'Speaker #2','Speaker #1',None]
    assert rows[2]['speaker_uncertain']==1 and rows[5]['speaker_uncertain']==1
    assert len(db.all('SELECT * FROM session_speakers'))==2
    assert len(db.all('SELECT * FROM speaker_chunk_results'))==2
    repo.end(m['id'])
    with db.connect() as sql:sql.execute("UPDATE meetings SET accurate_status='pending',only_speaker='Speaker #1'")
    worker.step();worker.step();worker.step()
    assert repo.get(m['id'])['diarization_status']=='done'
    assert [r['speaker'] for r in segments.list(m['id'])]==[r['speaker'] for r in rows]
    assert len(visible_segments(segments.list(m['id']),'Speaker #1'))==4
    assert len(db.all('SELECT * FROM live_transcript_chunks'))==2


def test_transcription_queue_has_priority_over_live_labels(tmp_path):
    db,repo,segments,m=setup_chunks(tmp_path)
    with db.connect() as sql:sql.execute("UPDATE chunks SET status='queued' WHERE chunk_number=1")
    called=[]
    class ASR:
        def transcribe_for_speakers(self,path):called.append('asr');return [(0,1,'text')]
        transcribe=transcribe_for_speakers
    class Speaker(Voices):
        def diarize_chunk(self,chunk):called.append('speaker');return super().diarize_chunk(chunk)
    assert TranscriptionWorker(db,segments,ASR(),diarizer=Speaker()).step()
    assert called==['asr']


def test_filter_is_reversible_persistent_and_applies_to_search(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    config=Config(data_dir=tmp_path)
    with TestClient(create_app(config,Capture,Transcriber(),diarizer=Voices())) as client:
        client.put('/settings',json={'clean_fragments':False}) # This test isolates the reversible speaker filter.
        id=client.post('/start',json={}).json()['id'];client.post('/stop')
        s=client.app.state.service
        with s.db.connect() as sql:
            sql.execute("UPDATE chunks SET status='done'")
            for speaker,text,uncertain in [('Speaker #1','keep',0),('Speaker #2','exclude',0),(None,'unknown',1),('Speaker #2','ambiguous',1)]:
                sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,speaker,speaker_uncertain) VALUES(?,0,0,1,?,?,?)',(id,text,speaker,uncertain))
        assert client.patch('/meeting/'+id+'/only-speaker',json={'speaker':'missing'}).status_code==422
        assert client.patch('/meeting/'+id+'/only-speaker',json={'speaker':'Speaker #1'}).status_code==200
        transcript=client.get('/meeting/'+id).json()
        assert [r['transcript'] for r in transcript['segments']]==['keep','unknown','ambiguous']
        assert transcript['excluded_segments']==1
        assert client.get('/search',params={'q':'exclude'}).json()==[]
        assert len(s.segments.list(id))==4 # storage remains intact
    with TestClient(create_app(config,Capture,Transcriber(),diarizer=Voices())) as client:
        assert client.get('/meetings').json()[0]['only_speaker']=='Speaker #1'
        assert len(client.get('/meeting/'+id+'/live-transcript').json())==3
        client.patch('/meeting/'+id+'/only-speaker',json={'speaker':None})
        assert len(client.get('/meeting/'+id).json()['segments'])==4


def test_failed_speaker_chunk_remains_visible_and_retryable(tmp_path):
    db,repo,segments,m=setup_chunks(tmp_path)
    class Failed(Voices):
        def diarize_chunk(self,chunk):raise ValueError('inference failed')
    worker=TranscriptionWorker(db,segments,object(),diarizer=Failed())
    assert worker.step()
    assert db.all('SELECT live_speaker_status FROM chunks WHERE chunk_number=0')[0]['live_speaker_status']=='failed'
    assert segments.list(m['id'])[0]['transcript']=='first second uncertain'
    assert not db.all('SELECT * FROM session_speakers')


def test_no_word_timestamps_across_two_voices_stays_unknown():
    from aleph_backend.diarization.alignment import label_segments
    rows=[dict(chunk_number=0,start_sec=0,end_sec=10,transcript='two voices',words=None)]
    labeled=label_segments(rows,[dict(chunk_number=0,start_sec=0)],[(0,5,'Speaker #1'),(5,10,'Speaker #2')],stable_labels=True)
    assert labeled[0]['speaker'] is None and labeled[0]['speaker_uncertain']==1


def test_bulk_review_accepts_only_visible_speaker_proposals(tmp_path,monkeypatch):
    from test_manual_review import Engine
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as client:
        s=client.app.state.service;m=s.meetings.create('review');s.meetings.end(m['id'])
        with s.db.connect() as sql:
            sql.execute("UPDATE meetings SET only_speaker='Speaker #1'")
            sql.execute("INSERT INTO review_jobs(id,meeting_id,state,phase,message) VALUES('review',?,'ready','ready','Ready')",(m['id'],))
            for i,speaker in enumerate(('Speaker #1','Speaker #2')):
                cursor=sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,speaker) VALUES(?,0,?,?,?,?)',(m['id'],i,i+1,'before',speaker))
                sql.execute("INSERT INTO review_proposals(review_id,segment_id,original,proposed,reason,uncertain,blocked,start_sec) VALUES('review',?,'before','after','fix',0,0,?)",(cursor.lastrowid,i))
        assert len(client.get('/meeting/'+m['id']+'/review').json()['proposals'])==1
        assert client.post('/meeting/'+m['id']+'/review/accept-all',json={}).json()['accepted_count']==1
        rows=s.segments.list(m['id'])
        assert [r['transcript'] for r in rows]==['after','before']


@pytest.mark.parametrize("duration",[10,120])
def test_live_chunk_adapter_marks_overlapping_speech_unknown(tmp_path,monkeypatch,duration):
    import sys
    from contextlib import nullcontext
    import soundfile as sf
    from aleph_backend.diarization.pipeline import LocalDiarizer
    class Tensor:
        def unsqueeze(self,*args):return self
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(from_numpy=lambda a:Tensor(),inference_mode=nullcontext))
    class Annotation:
        def __init__(self,turns):self.turns=turns
        def itertracks(self,yield_label):return iter([(SimpleNamespace(start=a,end=b),index,s) for index,(a,b,s) in enumerate(self.turns)])
        def labels(self):return ['A','B']
    result=SimpleNamespace(speaker_diarization=Annotation([(0,5,'A'),(4,8,'B')]),exclusive_speaker_diarization=Annotation([(0,4.5,'A'),(4.5,8,'B')]),speaker_embeddings=np.array([[1,0],[0,1]]))
    path=tmp_path/'sample.flac';sf.write(path,np.zeros(duration*16000),16000)
    diarizer=LocalDiarizer(tmp_path)
    monkeypatch.setattr(diarizer,'load',lambda:lambda *args,**kwargs:result)
    output=diarizer.diarize_chunk(dict(path=str(path)))
    assert all(speaker is None for _,_,speaker in output['turns'])
    assert all(c['seconds']==0 for c in output['candidates'])
