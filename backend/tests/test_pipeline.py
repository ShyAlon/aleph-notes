import time
import numpy as np
import soundfile as sf
import pytest
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.recording_worker import RecordingWorker
from aleph_backend.workers.transcription_worker import TranscriptionWorker

class Capture:
    def __init__(self,device,callback,error): self.callback=callback
    def start(self): self.callback(np.zeros(1600,dtype=np.float32))
    def stop(self): pass
class Transcriber:
    def transcribe(self,path): return [(0,.1,'שלום hello')]
def wait(check):
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if check(): return
        time.sleep(.02)
    pytest.fail('Worker timed out')

def test_lifecycle(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        assert c.post('/stop').status_code==409
        assert c.post('/start',json={'title':''}).status_code==422
        assert c.put('/settings',json={'chunk_seconds':1}).status_code==422
        assert c.put('/settings',json={'chunk_seconds':5}).status_code==200
        r=c.post('/start',json={'title':'פגישה'})
        assert r.status_code==201
        id=r.json()['id']
        assert c.post('/start',json={}).status_code==409
        assert c.put('/settings',json={}).status_code==409
        assert c.get('/health').json()['active_meeting_id']==id
        assert c.post('/stop').json()['end_time']
        assert not c.get('/meeting/'+id).json()['segments']
        assert c.post('/meeting/'+id+'/process').status_code==202
        wait(lambda: c.get('/meeting/'+id).json()['segments'])
        assert c.get('/search',params={'q':'שלום'}).json()[0]['meeting_id']==id
        assert c.get('/search',params={'q':'HELLO'}).json()
        assert c.get('/search',params={'q':"' OR 1=1 --"}).json()==[]
        assert c.get('/meeting/missing').status_code==404
        assert list((tmp_path/'audio').rglob('*.flac'))  # retained for explicit reruns
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        assert c.get('/settings').json()['chunk_seconds']==5
        assert len(c.get('/meetings').json())==1

def fixture(tmp_path):
    db=Database(tmp_path/'notes.sqlite3')
    id=MeetingRepository(db).create('test')['id']
    recorder=RecordingWorker(db,tmp_path/'audio',id,30)
    return db,id,recorder

def test_wav_boundaries(tmp_path):
    db,id,r=fixture(tmp_path)
    r.start();r.receive(np.zeros(30*16000+8000,dtype=np.float32));r.stop()
    rows=db.all('SELECT * FROM chunks ORDER BY chunk_number')
    assert [v['duration'] for v in rows]==[30,.5]
    assert [v['start_sec'] for v in rows]==[0,30]
    info=sf.info(rows[0]['path'])
    assert (info.samplerate,info.channels,info.subtype)==(16000,1,'PCM_16')

def test_failure_retry_memory(tmp_path):
    db,id,r=fixture(tmp_path)
    r.start();r.receive(np.zeros(16000,dtype=np.float32));r.stop()
    class Fail:
        def transcribe(self,path): raise RuntimeError('Missing model')
    monitor={'memory_percent':90}
    w=TranscriptionWorker(db,SegmentRepository(db),Fail(),lambda:monitor)
    w.start()
    try:
        time.sleep(.6)
        assert db.all('SELECT status FROM chunks')[0]['status']=='queued'
        monitor['memory_percent']=10
        wait(lambda: db.all('SELECT status FROM chunks')[0]['status']=='failed')
        assert list((tmp_path/'audio').rglob('*.wav'))
        w.transcriber=Transcriber()
        with db.connect() as conn: conn.execute("UPDATE chunks SET status='queued'")
        wait(lambda: db.all('SELECT status FROM chunks')[0]['status']=='done')
        assert len(SegmentRepository(db).list(id))==1
    finally: w.stop()

def test_capture_failure(tmp_path):
    class Broken(Capture):
        def start(self): raise RuntimeError('Permission denied')
    with TestClient(create_app(Config(data_dir=tmp_path),Broken,Transcriber())) as c:
        assert c.post('/start',json={}).status_code==503
        assert c.get('/health').json()['active_meeting_id'] is None
        assert c.get('/meetings').json()[0]['end_time']

def test_resume_persisted_queue_and_offsets(tmp_path):
    db,id,r=fixture(tmp_path)
    r.start();r.receive(np.zeros(31*16000,dtype=np.float32));r.stop()
    # New app/service loads the queue left behind by a previous process.
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        wait(lambda: len(c.get('/meeting/'+id).json()['segments'])==2)
        rows=c.get('/meeting/'+id).json()['segments']
        assert [s['start_sec'] for s in rows]==[0,30]
        assert c.get('/meeting/'+id).json()['end_time']
        chunk=db.all('SELECT * FROM chunks ORDER BY chunk_number')[1]
        SegmentRepository(db).complete(chunk,[(0,.1,'שלום hello')])
        assert len(SegmentRepository(db).list(id))==2


def test_two_minute_chunk_and_partial_tail_are_saved_without_audio_loss(tmp_path):
    from aleph_backend.models.settings import Settings
    assert Settings().chunk_seconds==120
    assert Settings(chunk_seconds=120).chunk_seconds==120
    db=Database(tmp_path/'notes.sqlite3');id=MeetingRepository(db).create('two-minute')['id']
    recorder=RecordingWorker(db,tmp_path/'audio',id,120,compressed=True)
    recorder.start();recorder.receive(np.zeros(130*16000,dtype=np.float32));recorder.stop()
    chunks=db.all('SELECT * FROM chunks ORDER BY chunk_number')
    assert [(r['start_sec'],r['duration']) for r in chunks]==[(0,120),(120,10)]
    assert sum(sf.info(r['path']).frames for r in chunks)==130*16000
    with pytest.raises(ValueError):Settings(chunk_seconds=121)
