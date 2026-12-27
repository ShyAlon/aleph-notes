import json
import sqlite3
from threading import Event
import numpy as np
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.diarization.alignment import label_segments
from aleph_backend.main import create_app
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.recording_worker import RecordingWorker
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from test_pipeline import wait

class Capture:
    def __init__(self,device,callback,error): self.callback=callback
    def start(self): self.callback(np.zeros(1600,dtype=np.float32))
    def stop(self): pass
class Transcriber:
    def transcribe(self,path):
        return [(0,.1,'שלום עולם',[{'start':0,'end':.05,'text':'שלום'},{'start':.05,'end':.1,'text':' עולם'}])]
class Diarizer:
    def available(self): return True
    def diarize(self,chunks): return [(0,.05,'A'),(.05,.1,'B')]


def test_word_splitting_three_speakers_and_cross_chunk_identity():
    segments=[dict(chunk_number=0,start_sec=0,end_sec=2,transcript='one two',words=json.dumps([
        {'start':0,'end':1,'text':'one'}, {'start':1,'end':2,'text':' two'}])),
        dict(chunk_number=1,start_sec=30,end_sec=32,transcript='three one',words=json.dumps([
        {'start':0,'end':1,'text':'three'},{'start':1,'end':2,'text':' one'}]))]
    chunks=[dict(chunk_number=0,start_sec=0),dict(chunk_number=1,start_sec=30)]
    turns=[(0,1,'random7'),(1,2,'random4'),(30,31,'random9'),(31,32,'random7')]
    result=label_segments(segments,chunks,turns)
    assert [r['speaker'] for r in result]==['Speaker #1','Speaker #2','Speaker #3','Speaker #1']
    assert [r['transcript'] for r in result]==['one','two','three','one']
    assert [r['start_sec'] for r in result]==[0,1,30,31]


def test_no_voice_match_does_not_invent_speaker():
    result=label_segments([dict(chunk_number=0,start_sec=0,end_sec=1,transcript='text',words=None)],
                          [dict(chunk_number=0,start_sec=0)],[(10,11,'A')])
    assert result[0]['speaker'] is None


def test_migration_preserves_old_meetings(tmp_path):
    path=tmp_path/'notes.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript("""CREATE TABLE meetings(id TEXT PRIMARY KEY,title TEXT,start_time TEXT,end_time TEXT);
            INSERT INTO meetings VALUES('old','Existing','2026-01-01',NULL);
            CREATE TABLE segments(id INTEGER PRIMARY KEY,meeting_id TEXT,chunk_number INTEGER,start_sec REAL,end_sec REAL,transcript TEXT);
            INSERT INTO segments VALUES(1,'old',0,0,1,'ישן');""")
    db=Database(path)
    assert MeetingRepository(db).get('old')['diarization_status']=='disabled'
    assert SegmentRepository(db).list('old')[0]['speaker'] is None
    assert SegmentRepository(db).list('old')[0]['transcript']=='ישן'
    Database(path)  # repeatable migration


def test_retention_until_meeting_labels_committed(tmp_path):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);segments=SegmentRepository(db)
    meeting=repo.create('test',speaker_labels=True)
    r=RecordingWorker(db,tmp_path/'audio',meeting['id'],30)
    r.start();r.receive(np.zeros(1600,dtype=np.float32));r.stop()
    chunk=db.all('SELECT * FROM chunks')[0]
    worker=TranscriptionWorker(db,segments,Transcriber(),diarizer=Diarizer())
    worker.process(chunk)
    assert list((tmp_path/'audio').rglob('*.wav'))
    assert segments.list(meeting['id'])[0]['speaker'] is None
    repo.end(meeting['id']);worker.label_meeting(repo.get(meeting['id']))
    assert repo.get(meeting['id'])['diarization_status']=='done'
    assert [s['speaker'] for s in segments.list(meeting['id'])]==['Speaker #1','Speaker #2']
    assert not list((tmp_path/'audio').rglob('*.wav'))


def test_optional_setup_and_retry_preserve_transcript(tmp_path):
    class Failing(Diarizer):
        def diarize(self,chunks): raise RuntimeError('model unavailable')
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),Failing())) as client:
        assert client.get('/settings').json()['speaker_model_available']
        assert client.put('/settings',json={'speaker_labels':True,'clean_fragments':False}).status_code==200
        id=client.post('/start',json={}).json()['id']
        assert client.get('/meeting/'+id).json()['diarization_status']=='disabled'
        client.post('/stop')
        client.post('/meeting/'+id+'/process')
        client.post('/meeting/'+id+'/process?stage=speakers')
        wait(lambda: client.get('/meeting/'+id).json()['diarization_status']=='failed')
        result=client.get('/meeting/'+id).json()
        assert result['segments'] and result['diarization_error']=='model unavailable'
        assert list((tmp_path/'audio').rglob('*.flac'))
        client.app.state.service.worker.diarizer=Diarizer()
        client.post('/retry')
        wait(lambda: client.get('/meeting/'+id).json()['diarization_status']=='done')
        assert client.get('/search',params={'q':'שלום'}).json()[0]['speaker']=='Speaker #1'


def test_missing_model_returns_setup_error(tmp_path):
    class Missing(Diarizer):
        def available(self): return False
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),Missing())) as client:
        assert not client.get('/settings').json()['speaker_model_available']
        assert client.put('/settings',json={'speaker_labels':True}).status_code==200
        assert client.get('/settings').json()['speaker_labels']
        id=client.post('/start',json={}).json()['id']
        assert client.get('/meeting/'+id).json()['diarization_status']=='disabled'
        assert client.get('/health').json()['recording_error'] is None  # no model is needed merely to record


def test_delete_during_speaker_inference_cannot_restore_meeting(tmp_path):
    entered,release=Event(),Event()
    class Blocking(Diarizer):
        def diarize(self,chunks):
            entered.set();assert release.wait(5)
            return super().diarize(chunks)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),Blocking())) as client:
        try:
            client.put('/settings',json={'speaker_labels':True})
            id=client.post('/start',json={}).json()['id'];client.post('/stop')
            client.post('/meeting/'+id+'/process')
            client.post('/meeting/'+id+'/process?stage=speakers')
            assert entered.wait(5)
            assert client.delete('/meeting/'+id).status_code==204
        finally: release.set()
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),Diarizer())) as client:
        assert client.get('/meetings').json()==[]
        assert client.get('/search',params={'q':'שלום'}).json()==[]


def test_local_adapter_preserves_timeline_and_reads_annotation(tmp_path):
    import pytest
    torch=pytest.importorskip('torch')
    core=pytest.importorskip('pyannote.core')
    import soundfile as sf
    from types import SimpleNamespace
    from aleph_backend.diarization.pipeline import LocalDiarizer
    first=tmp_path/'0.wav';second=tmp_path/'1.wav'
    sf.write(first,np.ones(1600,dtype=np.float32)*.2,16000)
    sf.write(second,np.ones(1600,dtype=np.float32)*.4,16000)
    annotation=core.Annotation()
    annotation[core.Segment(0,.1)]='A'
    annotation[core.Segment(1,1.1)]='B'
    def pipeline(audio,hook=None):
        assert audio['sample_rate']==16000
        waveform=audio['waveform']
        assert tuple(waveform.shape)==(1,17600)
        assert torch.all(waveform[0,1600:16000]==0)
        assert torch.all(waveform[0,16000:] > .39)
        return SimpleNamespace(exclusive_speaker_diarization=annotation)
    adapter=LocalDiarizer(tmp_path)
    adapter.pipeline=pipeline
    assert adapter.diarize([dict(path=str(first),start_sec=0,duration=.1),
                            dict(path=str(second),start_sec=1,duration=.1)])==[(0,.1,'A'),(1,1.1,'B')]


def test_word_timestamps_only_requested_for_speaker_mode(tmp_path):
    from types import SimpleNamespace
    from aleph_backend.transcription.transcriber import Transcriber as RealTranscriber
    calls=[]
    class Model:
        def transcribe(self,path,**kwargs):
            calls.append(kwargs)
            word=SimpleNamespace(start=0.,end=1.,word='שלום')
            segment=SimpleNamespace(start=0.,end=1.,text='שלום',words=[word] if kwargs['word_timestamps'] else None)
            return iter([segment]),None
    transcriber=RealTranscriber(Config(data_dir=tmp_path))
    transcriber.loader=SimpleNamespace(load=lambda:Model())
    assert transcriber.transcribe('test.wav')[0][3]==[]
    assert transcriber.transcribe_for_speakers('test.wav')[0][3][0]['text']=='שלום'
    assert [call['word_timestamps'] for call in calls]==[False,True]


def test_speaker_labels_default_on_for_new_settings(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),Diarizer())) as client:
        assert client.get('/settings').json()['speaker_labels'] is True
        id=client.post('/start',json={}).json()['id']
        assert client.get('/meeting/'+id).json()['diarization_status']=='disabled'


def test_saved_speaker_opt_out_is_preserved(tmp_path):
    (tmp_path/'settings.json').write_text('{"speaker_labels":false}')
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),Diarizer())) as client:
        assert client.get('/settings').json()['speaker_labels'] is False
        id=client.post('/start',json={}).json()['id']
        assert client.get('/meeting/'+id).json()['diarization_status']=='disabled'


def test_partial_download_is_not_advertised_as_ready(tmp_path):
    from aleph_backend.diarization.pipeline import LocalDiarizer
    (tmp_path/'config.yaml').write_text('pipeline: incomplete')
    assert not LocalDiarizer(tmp_path).available()


def test_speaker_resume_reuses_durable_turns(tmp_path,monkeypatch):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);segments=SegmentRepository(db)
    meeting=repo.create('resume',speaker_labels=True)
    recording=RecordingWorker(db,tmp_path/'audio',meeting['id'],30)
    recording.start();recording.receive(np.zeros(1600,dtype=np.float32));recording.stop()
    worker=TranscriptionWorker(db,segments,Transcriber(),diarizer=Diarizer())
    worker.process(db.all('SELECT * FROM chunks')[0]);repo.end(meeting['id'])
    with monkeypatch.context() as patch:
        def interrupted(*args):raise RuntimeError('alignment interrupted')
        patch.setattr('aleph_backend.workers.transcription_worker.label_segments',interrupted)
        worker.label_meeting(repo.get(meeting['id']))
    assert db.all('SELECT * FROM diarization_checkpoints')
    class MustNotRun(Diarizer):
        def diarize(self,chunks):raise AssertionError('completed inference repeated')
    resumed=TranscriptionWorker(db,segments,Transcriber(),diarizer=MustNotRun())
    resumed.label_meeting(repo.get(meeting['id']))
    assert repo.get(meeting['id'])['diarization_status']=='done'
    assert len(segments.list(meeting['id']))==2
    assert not db.all('SELECT * FROM diarization_checkpoints')
