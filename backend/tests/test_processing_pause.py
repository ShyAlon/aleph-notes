from threading import Event,Thread
import pytest
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.monitoring.control import ProcessingPaused
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from test_manual_review import Engine,ready
from test_pipeline import Capture,Transcriber


@pytest.fixture
def manual_worker(monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)


def test_pause_review_saves_current_section_allows_new_recording_and_resume(tmp_path,manual_worker):
    entered,release=Event(),Event()
    class Gated(Engine):
        calls=0
        def context(self,rows):
            self.calls+=1;entered.set();assert release.wait(5);return super().context(rows)
    engine=Gated()
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=engine)) as c:
        id=ready(c);s=c.app.state.service
        job=c.post('/meeting/'+id+'/review',json={}).json()
        thread=Thread(target=s.worker.step);thread.start()
        try:
            assert entered.wait(3)
            assert c.post('/start',json={}).status_code==409
            result=c.post('/processing/pause',json={}).json()
            assert result['pausing'] and result['paused_meetings']==1
            new=c.post('/start',json={})
            assert new.status_code==201
            assert s.meetings.get(new.json()['id'])['processing_requested']==0
        finally:
            release.set();thread.join(5)
        assert not thread.is_alive()
        assert s.reviewer.status(id)['state']=='paused'
        assert s.db.all("SELECT 1 FROM review_checkpoints WHERE review_id=? AND phase='context'",(job['id'],))
        assert 'הידים' in s.segments.list(id)[0]['transcript']
        c.post('/stop')
        c.post('/meeting/'+new.json()['id']+'/process')
        assert not s.worker.control_status()['pausing']
        c.post('/processing/resume',json={})
        assert s.worker.step()  # new recording's queued audio
        assert s.worker.step()  # resume the previous review
        assert s.reviewer.status(id)['state']=='ready'
        assert engine.calls==1


def test_pause_flags_persist_and_queued_review_can_resume_without_checkpoint_loss(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        id=ready(c);s=c.app.state.service;c.post('/meeting/'+id+'/review',json={})
        c.post('/processing/pause',json={})
        assert s.reviewer.status(id)['state']=='paused'
        assert not s.worker.step()
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        assert c.get('/health').json()['processing_control']['paused_meetings']==1
        assert not c.app.state.service.worker.step()
        c.post('/processing/resume',json={});assert c.app.state.service.worker.step()
        assert c.app.state.service.reviewer.status(id)['state']=='ready'


@pytest.mark.parametrize('completed_result',[False,True])
def test_speaker_pause_yields_without_failure_and_reuses_completed_turns(tmp_path,completed_result):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);segments=SegmentRepository(db)
    m=repo.create('speaker',speaker_labels=True);repo.end(m['id']);path=tmp_path/'audio.flac';path.write_bytes(b'fake')
    with db.connect() as sql:
        sql.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status) VALUES(?,0,0,1,?,'done')",(m['id'],str(path)))
        sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,0,1,?)',(m['id'],'text'))
    class Speakers:
        pause_check=None
        calls=0
        def diarize(self,chunks):
            self.calls+=1
            if self.calls==1:
                with db.connect() as sql:sql.execute('UPDATE meetings SET processing_paused=1')
                if not completed_result:self.pause_check()
            return [(0,1,'A')]
    speakers=Speakers();worker=TranscriptionWorker(db,segments,Transcriber(),diarizer=speakers)
    assert worker.step()
    assert repo.get(m['id'])['diarization_status']=='pending'
    assert path.exists() and not worker.control_status()['pausing']
    assert not worker.step()
    with db.connect() as sql:sql.execute('UPDATE meetings SET processing_paused=0')
    assert worker.step() and repo.get(m['id'])['diarization_status']=='done'
    assert speakers.calls==(1 if completed_result else 2)


def test_paused_review_audio_remains_protected(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        id=ready(c);s=c.app.state.service
        folder=tmp_path/'audio'/id;folder.mkdir(parents=True);(folder/'sample.flac').write_bytes(b'audio')
        c.post('/meeting/'+id+'/review',json={});c.post('/processing/pause',json={})
        assert c.post('/meeting/'+id+'/audio/cleanup').status_code==409
        assert (folder/'sample.flac').exists()


def test_resume_arriving_before_pause_ack_does_not_orphan_review(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        id=ready(c);s=c.app.state.service;s.reviewer.start(id)
        original=s.reviewer.run
        def race(job):
            # A safe-boundary exception was raised, then Resume won the race.
            c.post('/processing/pause',json={});c.post('/processing/resume',json={})
            raise ProcessingPaused()
        s.reviewer.run=race;s.reviewer.run_next()
        assert s.reviewer.status(id)['state']=='queued'
        s.reviewer.run=original;s.reviewer.run_next()
        assert s.reviewer.status(id)['state']=='ready'


def test_shutdown_yields_speaker_inference_and_preserves_session(tmp_path):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);segments=SegmentRepository(db)
    meeting=repo.create('speaker',speaker_labels=True);repo.end(meeting['id'])
    path=tmp_path/'audio.flac';path.write_bytes(b'fake')
    with db.connect() as sql:
        sql.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status) VALUES(?,0,0,1,?,'done')",(meeting['id'],str(path)))
        sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,0,1,?)',(meeting['id'],'saved'))
    class Speakers:
        pause_check=None
        def diarize(self,chunks):
            worker.stopping.set()
            self.pause_check()
            raise AssertionError('Shutdown should yield at the callback')
    worker=TranscriptionWorker(db,segments,Transcriber(),diarizer=Speakers())
    assert worker.step()
    assert repo.get(meeting['id'])['diarization_status']=='pending'
    assert path.exists() and segments.list(meeting['id'])[0]['transcript']=='saved'


def test_app_disconnect_keeps_recording_service_available_during_inference(tmp_path,manual_worker):
    entered,release=Event(),Event()
    class Slow(Transcriber):
        def transcribe(self,path):
            entered.set();assert release.wait(5)
            return [(0,.1,'saved')]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Slow())) as c:
        old=c.post('/start',json={}).json()['id'];c.post('/stop');c.post('/meeting/'+old+'/process')
        s=c.app.state.service
        thread=Thread(target=s.worker.step);thread.start()
        try:
            assert entered.wait(3)
            result=c.post('/app/disconnect',json={})
            assert result.status_code==200
            assert c.get('/health').status_code==200
            assert s.meetings.get(old)['processing_paused']==1
            new=c.post('/start',json={})
            assert new.status_code==201
            assert s.meetings.get(new.json()['id'])['processing_requested']==0
        finally:
            release.set();thread.join(5)
        assert s.segments.list(old)
        assert c.post('/stop').status_code==200


def test_app_disconnect_flushes_capture_before_acknowledging(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        id=c.post('/start',json={}).json()['id']
        assert c.post('/app/disconnect',json={}).json()['recording_stopped']
        assert c.get('/health').json()['active_meeting_id'] is None
        s=c.app.state.service
        assert s.meetings.get(id)['end_time']
        assert s.db.all('SELECT 1 FROM chunks WHERE meeting_id=?',(id,))
        assert c.post('/app/disconnect',json={}).status_code==200
        assert c.post('/start',json={}).status_code==201


def test_backend_restart_refuses_active_capture_and_blocks_new_starts(tmp_path,manual_worker):
    calls=[]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        c.app.state.restart_callback=lambda:calls.append('restart')
        assert c.get('/health').json()['restart_supported']
        assert c.post('/start',json={}).status_code==201
        assert c.post('/backend/restart',json={}).status_code==409
        assert calls==[]
        c.post('/stop')
        assert c.post('/backend/restart',json={}).status_code==200
        assert calls==['restart']
        assert c.app.state.service.worker.stopping.is_set()
        assert c.post('/start',json={}).status_code==409
        assert c.post('/backend/restart',json={}).status_code==200
        assert calls==['restart']


def test_backend_restart_requires_host_support(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        assert not c.get('/health').json()['restart_supported']
        assert c.post('/backend/restart',json={}).status_code==503
        assert c.post('/start',json={}).status_code==201
