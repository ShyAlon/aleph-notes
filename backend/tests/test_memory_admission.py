import json
import numpy as np
from aleph_backend.review.engine import LocalReviewEngine
from aleph_backend.review.service import ReviewService
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from test_pipeline import fixture,Transcriber
from test_manual_review import Engine


def test_high_percent_does_not_pause_when_available_memory_is_sufficient(tmp_path):
    db,id,recorder=fixture(tmp_path)
    recorder.start();recorder.receive(np.zeros(1600,dtype=np.float32));recorder.stop()
    worker=TranscriptionWorker(db,SegmentRepository(db),Transcriber(),monitor=lambda:{'memory_percent':91,'available_bytes':3*1024**3})
    assert worker.step() is True
    assert db.all('SELECT status FROM chunks')[0]['status']=='done'
    assert not worker.memory_status['paused']
    worker.step()
    assert worker.memory_status['stage']=='idle' and not worker.memory_status['paused']


def test_resident_review_model_requires_only_incremental_headroom(monkeypatch):
    engine=LocalReviewEngine()
    calls=[]
    def request(method,path,**kwargs):
        calls.append(path)
        return {'models':[{'name':engine.model,'size':10*1024**3}]}
    monkeypatch.setattr(engine,'_request',request)
    assert engine.memory_requirement()<1024**3
    assert calls==['/api/ps']  # Do not count the resident model's full size twice.


def test_cold_review_model_accounts_for_weights_and_working_headroom(monkeypatch):
    engine=LocalReviewEngine()
    monkeypatch.setattr(engine,'_request',lambda method,path,**kwargs:{'models':[] if path=='/api/ps' else [{'name':engine.model,'size':7*1024**3}]})
    assert engine.memory_requirement()==7*1024**3+512*1024**2


def test_review_memory_wait_becomes_actionable_blocked_state(tmp_path):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);segments=SegmentRepository(db)
    meeting=repo.create('test');repo.end(meeting['id'])
    with db.connect() as sql:sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,?,?,?,?)',(meeting['id'],0,0,1,'ישמעו כל הידים והמומחים'))
    engine=Engine();engine.memory_requirement=lambda:8*1024**3
    reviewer=ReviewService(db,segments,engine)
    reviewer.start(meeting['id'])
    now=[0.]
    worker=TranscriptionWorker(db,segments,Transcriber(),reviewer=reviewer,
        monitor=lambda:{'memory_percent':85,'available_bytes':1024**3},clock=lambda:now[0])
    assert not worker.step()
    assert worker.memory_status['paused']
    assert '1.0 GiB available' in reviewer.status(meeting['id'])['message']
    now[0]=31
    assert not worker.step()
    status=reviewer.status(meeting['id'])
    assert status['state']=='blocked'
    assert 'smaller review model' in status['error']
    assert segments.list(meeting['id'])[0]['original_transcript'] is None
    worker.step()
    assert not worker.memory_status['paused']  # Idle is not presented as a memory error.
