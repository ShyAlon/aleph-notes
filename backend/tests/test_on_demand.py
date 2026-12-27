import json
from pathlib import Path
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from test_pipeline import Capture,Transcriber


def test_recording_saves_audio_without_automatic_processing(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        id=c.post('/start',json={}).json()['id']
        c.post('/stop')
        s=c.app.state.service
        assert not s.worker.step()
        assert s.meetings.get(id)['retain_audio']==1
        assert s.db.all('SELECT * FROM chunks WHERE meeting_id=?',(id,))
        c.post('/processing/resume',json={})
        assert not s.worker.step()  # Resume old work cannot opt an untouched recording in.
        c.post('/materials/'+id+'/terms',json={'terms':['Custom term']})
        assert c.post('/meeting/'+id+'/process').status_code==202
        assert s.worker.step()
        assert s.segments.list(id)
        assert not s.worker.step()  # No automatic accurate/speaker/review pass.
        assert all(Path(row['path']).is_file() for row in s.db.all('SELECT path FROM chunks WHERE meeting_id=?',(id,)))
        original=s.segments.list(id)
        assert c.post('/meeting/'+id+'/process').status_code==202
        assert s.worker.step()
        history=s.db.all('SELECT snapshot_json FROM processing_history WHERE meeting_id=? ORDER BY id DESC',(id,))
        assert json.loads(history[0]['snapshot_json'])['segments']==original


def test_processing_refuses_active_capture_missing_audio_and_busy_worker(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        id=c.post('/start',json={}).json()['id']
        assert c.post('/meeting/'+id+'/process').status_code==409
        c.post('/stop');s=c.app.state.service
        s.worker.execution_lock.acquire()
        try:assert c.post('/meeting/'+id+'/process').status_code==202
        finally:s.worker.execution_lock.release()
        assert c.post('/meeting/'+id+'/process?stage=speakers').status_code==202
        for row in s.db.all('SELECT path FROM chunks WHERE meeting_id=?',(id,)):Path(row['path']).unlink()
        assert c.post('/meeting/'+id+'/process').status_code==409
        assert not s.db.all('SELECT * FROM processing_history')


def test_fifo_queue_accepts_next_session_during_running_transcription(tmp_path,monkeypatch):
    from threading import Thread,Event
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    entered,release=Event(),Event();calls=[]
    class Slow(Transcriber):
        def transcribe(self,path):
            calls.append(Path(path).parent.name)
            if len(calls)==1:entered.set();assert release.wait(5)
            return [(0,.1,'saved')]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Slow())) as c:
        first=c.post('/start',json={}).json()['id'];c.post('/stop')
        second=c.post('/start',json={}).json()['id'];c.post('/stop')
        assert c.post('/meeting/'+first+'/process').status_code==202
        worker=c.app.state.service.worker
        thread=Thread(target=worker.step);thread.start()
        try:
            assert entered.wait(3)
            second_job=c.post('/meeting/'+second+'/process').json()['id']
            assert c.post('/meeting/'+second+'/process').json()['id']==second_job
            queue=c.get('/processing/queue').json()
            assert [j['state'] for j in queue]==['running','queued']
            assert calls==[first]
        finally:release.set();thread.join(5)
        assert worker.step()
        assert calls==[first,second]
        worker.step()
        assert [j['state'] for j in c.get('/processing/queue').json()]==['done','done']


def test_queued_operation_can_be_cancelled_before_it_runs(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        id=c.post('/start',json={}).json()['id'];c.post('/stop')
        job=c.post('/meeting/'+id+'/process').json()['id']
        assert c.post('/processing/queue/'+job+'/cancel').status_code==200
        assert not c.app.state.service.worker.step()
        assert not c.app.state.service.segments.list(id)


def test_transcription_then_review_can_be_queued_for_the_same_session(tmp_path,monkeypatch):
    from test_manual_review import Engine
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        id=c.post('/start',json={}).json()['id'];c.post('/stop')
        c.post('/meeting/'+id+'/process')
        assert c.post('/meeting/'+id+'/process?stage=review').status_code==202
        worker=c.app.state.service.worker
        assert worker.step()
        assert worker.step()
        worker.step()
        assert [j['state'] for j in c.get('/processing/queue').json()]==['done','done']


def test_failed_queue_item_does_not_block_the_next_session(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        first=c.post('/start',json={}).json()['id'];c.post('/stop')
        second=c.post('/start',json={}).json()['id'];c.post('/stop')
        c.post('/meeting/'+first+'/process');c.post('/meeting/'+second+'/process')
        s=c.app.state.service
        for row in s.db.all('SELECT path FROM chunks WHERE meeting_id=?',(first,)):Path(row['path']).unlink()
        s.worker.step();s.worker.step();s.worker.step()
        assert [j['state'] for j in c.get('/processing/queue').json()]==['failed','done']
        assert s.segments.list(second)


def test_queue_persists_across_restart_and_unrequested_audio_stays_idle(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        first=c.post('/start',json={}).json()['id'];c.post('/stop')
        other=c.post('/start',json={}).json()['id'];c.post('/stop')
        c.post('/meeting/'+first+'/process')
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        assert len(c.get('/processing/queue').json())==1
        s=c.app.state.service
        assert s.worker.step()
        s.worker.step()
        assert s.segments.list(first) and not s.segments.list(other)
        assert not s.worker.step()


def test_pause_holds_waiting_queue_items_until_explicit_resume(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        first=c.post('/start',json={}).json()['id'];c.post('/stop')
        second=c.post('/start',json={}).json()['id'];c.post('/stop')
        c.post('/meeting/'+first+'/process');c.post('/meeting/'+second+'/process')
        s=c.app.state.service
        assert s.worker.step()
        c.post('/processing/pause')
        assert not s.worker.step()
        assert not s.segments.list(second)
        assert next(item for item in c.get('/processing/queue').json() if item['meeting_id'] == second)['state'] == 'paused'
        assert c.get('/health').json()['processing_control']['paused_meetings']>0
        c.post('/processing/resume')
        assert s.worker.step()
        assert s.segments.list(second)


def test_requested_refinement_invalidates_prior_labels_without_starting_speakers(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    class Refiner(Transcriber):
        def transcribe_accurate(self,chunk,chunks):return [(0,.1,'refined')]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Refiner())) as c:
        id=c.post('/start',json={}).json()['id'];c.post('/stop')
        c.post('/meeting/'+id+'/process');s=c.app.state.service
        s.worker.step();s.worker.step()
        with s.db.connect() as db:db.execute("UPDATE meetings SET diarization_status='done',only_speaker='Speaker #1' WHERE id=?",(id,))
        c.post('/meeting/'+id+'/process?stage=accurate')
        assert s.worker.step()
        assert s.meetings.get(id)['diarization_status']=='disabled'
        assert s.meetings.get(id)['only_speaker'] is None
        s.worker.step();s.worker.step()
        assert s.segments.list(id)[0]['transcript']=='refined'
        assert not s.worker.step()


def test_stop_running_transcription_keeps_saved_chunk_and_holds_queue(tmp_path, monkeypatch):
    from threading import Event, Thread

    monkeypatch.setattr(TranscriptionWorker, 'start', lambda self: None)
    monkeypatch.setattr(TranscriptionWorker, 'stop', lambda self: None)
    entered, release = Event(), Event()

    class Slow(Transcriber):
        def transcribe(self, path):
            entered.set()
            assert release.wait(5)
            return [(0, .1, 'saved')]

    with TestClient(create_app(Config(data_dir=tmp_path), Capture, Slow())) as client:
        first = client.post('/start', json={}).json()['id']
        client.post('/stop')
        second = client.post('/start', json={}).json()['id']
        client.post('/stop')
        job = client.post(f'/meeting/{first}/process').json()['id']
        client.post(f'/meeting/{second}/process')
        service = client.app.state.service
        thread = Thread(target=service.worker.step)
        thread.start()
        try:
            assert entered.wait(3)
            assert client.post(f'/processing/queue/{job}/stop').status_code == 202
            assert client.post('/processing/resume').status_code == 409
            assert [item['state'] for item in client.get('/processing/queue').json()] == ['stopping', 'paused']
        finally:
            release.set()
            thread.join(5)
        assert not thread.is_alive()
        assert not service.worker.step()
        assert service.segments.list(first)
        assert not service.segments.list(second)
        assert [item['state'] for item in client.get('/processing/queue').json()] == ['paused', 'cancelled']
        assert client.post('/processing/resume').status_code == 200
        assert service.worker.step()
        assert service.segments.list(second)


def test_queue_management_controls_worker_order(tmp_path, monkeypatch):
    monkeypatch.setattr(TranscriptionWorker, 'start', lambda self: None)
    monkeypatch.setattr(TranscriptionWorker, 'stop', lambda self: None)
    with TestClient(create_app(Config(data_dir=tmp_path), Capture, Transcriber())) as client:
        meetings, jobs = [], []
        for _ in range(3):
            meeting = client.post('/start', json={}).json()['id']
            client.post('/stop')
            meetings.append(meeting)
            jobs.append(client.post(f'/meeting/{meeting}/process').json()['id'])
        first, second, third = jobs

        def manage(job, action):
            return client.post(f'/processing/queue/{job}/manage', params={'action': action})

        def queue():
            return [(item['id'], item['state']) for item in client.get('/processing/queue').json()]

        assert manage(third, 'top').status_code == 200
        assert manage(first, 'bottom').status_code == 200
        assert queue() == [(third, 'queued'), (second, 'queued'), (first, 'queued')]
        assert manage(third, 'pause').status_code == 200
        assert queue()[0] == (third, 'paused')
        worker = client.app.state.service.worker
        worker.advance_processing_queue()
        assert queue()[0] == (second, 'running')
        assert manage(second, 'delete').status_code == 409
        assert manage(second, 'pause').status_code == 200
        assert client.get('/processing/queue').json()[0]['is_paused']
        assert manage(second, 'resume').status_code == 200
        assert not client.get('/processing/queue').json()[0]['is_paused']
        assert manage(third, 'resume').status_code == 200
        assert client.post(f'/processing/queue/{second}/stop?pause_queue=false').status_code == 202
        worker.advance_processing_queue()
        assert queue() == [(third, 'running'), (first, 'queued'), (second, 'cancelled')]
        assert manage(second, 'delete').status_code == 200
        assert client.get(f'/meeting/{meetings[1]}').status_code == 200


def test_full_cycle_preserves_dependencies_when_reordered_or_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(TranscriptionWorker, 'start', lambda self: None)
    monkeypatch.setattr(TranscriptionWorker, 'stop', lambda self: None)
    with TestClient(create_app(Config(data_dir=tmp_path), Capture, Transcriber())) as client:
        meeting = client.post('/start', json={}).json()['id']
        client.post('/stop')
        result = client.post(f'/meeting/{meeting}/process?stage=cycle')
        assert result.status_code == 202
        transcription, speakers, review = result.json()['ids']
        assert [item['stage'] for item in client.get('/processing/queue').json()] == [
            'transcription', 'speakers', 'review',
        ]
        standalone = client.post(f'/meeting/{meeting}/process?stage=review').json()['id']
        assert standalone != review
        client.post(f'/processing/queue/{standalone}/cancel')
        client.post(f'/processing/queue/{review}/manage?action=top')
        client.post(f'/processing/queue/{speakers}/manage?action=top')

        service = client.app.state.service
        assert service.worker.step()
        assert client.get('/processing/queue').json()[0]['id'] == transcription
        monkeypatch.setattr(service.diarizer, 'available', lambda: False)
        # Review must not start if speaker detection fails.
        service.worker.advance_processing_queue()
        service.worker.advance_processing_queue()
        states = {item['id']: item['state'] for item in client.get('/processing/queue').json()}
        assert states == {transcription: 'done', speakers: 'failed', review: 'failed', standalone: 'cancelled'}

        transcription, speakers, review = client.post(f'/meeting/{meeting}/process?stage=cycle').json()['ids']
        client.post(f'/processing/queue/{transcription}/cancel')
        service.worker.advance_processing_queue()
        service.worker.advance_processing_queue()
        states = {item['id']: item['state'] for item in client.get('/processing/queue').json()}
        assert [states[job] for job in (transcription, speakers, review)] == ['cancelled', 'failed', 'failed']


def test_resuming_does_not_restart_a_completed_transcription(tmp_path, monkeypatch):
    monkeypatch.setattr(TranscriptionWorker, 'start', lambda self: None)
    monkeypatch.setattr(TranscriptionWorker, 'stop', lambda self: None)
    with TestClient(create_app(Config(data_dir=tmp_path), Capture, Transcriber())) as client:
        meeting = client.post('/start', json={}).json()['id']
        client.post('/stop')
        route = f'/meeting/{meeting}/process'
        job = client.post(route).json()['id']
        service = client.app.state.service
        service.worker.advance_processing_queue()
        client.post('/processing/pause')
        assert client.post(route).json() == {'id': job, 'status': 'running'}

        # Simulate the extra waiting request an older version could leave behind.
        with service.db.connect() as db:
            db.execute("""
                INSERT INTO processing_queue(id, meeting_id, stage, state, engine, position, created_at)
                SELECT 'old-duplicate', meeting_id, stage, 'paused', engine, position+1, created_at
                FROM processing_queue WHERE id=?
            """, (job,))
        assert client.post('/processing/resume').status_code == 200
        assert service.worker.step()
        assert not service.worker.step()
        assert client.post('/processing/resume').status_code == 200
        assert not service.worker.step()
        tasks = {item['id']: item['state'] for item in client.get('/processing/queue').json()}
        assert tasks == {job: 'done', 'old-duplicate': 'cancelled'}
        assert client.get('/meetings').json()[0]['processing']['state'] == 'transcribed'
        assert service.db.all('SELECT COUNT(*) AS n FROM processing_history')[0]['n'] == 1
        assert client.post(route).json()['id'] != job  # An explicit new pass still works.


def test_restart_recognizes_transcript_retained_after_stopping_a_rerun(tmp_path, monkeypatch):
    monkeypatch.setattr(TranscriptionWorker, 'start', lambda self: None)
    monkeypatch.setattr(TranscriptionWorker, 'stop', lambda self: None)
    config = Config(data_dir=tmp_path)
    with TestClient(create_app(config, Capture, Transcriber())) as client:
        meeting = client.post('/start', json={}).json()['id']
        client.post('/stop')
        route = f'/meeting/{meeting}/process'
        client.post(route)
        service = client.app.state.service
        assert service.worker.step()
        assert not service.worker.step()
        original = service.segments.list(meeting)
        rerun = client.post(route).json()['id']
        service.worker.advance_processing_queue()
        assert client.post(f'/processing/queue/{rerun}/stop').status_code == 202
        assert not service.worker.step()
        assert client.get('/meetings').json()[0]['processing']['state'] == 'saved'

    with TestClient(create_app(config, Capture, Transcriber())) as client:
        service = client.app.state.service
        assert client.get('/meetings').json()[0]['processing']['state'] == 'transcribed'
        assert service.segments.list(meeting) == original
        assert not service.worker.step()


def test_retry_clears_previous_failure_before_inference_and_keeps_saved_audio(tmp_path,monkeypatch):
    from aleph_backend.transcription.model_loader import MissingSpeechModelError
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    calls=[]
    class Retrying(Transcriber):
        def transcribe(self,path):
            assert service.worker.last_error is None
            calls.append(path)
            if len(calls)==1:raise MissingSpeechModelError('Speech model is not downloaded')
            return super().transcribe(path)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Retrying())) as client:
        id=client.post('/start',json={}).json()['id'];client.post('/stop')
        service=client.app.state.service
        client.post('/meeting/'+id+'/process')
        assert service.worker.step()
        assert 'not downloaded' in service.worker.last_error
        service.worker.step()  # Finish the failed queue entry before retrying.
        assert client.post('/meeting/'+id+'/process').status_code==202
        assert service.worker.step()
        assert service.worker.last_error is None
        assert service.segments.list(id)
        assert all(Path(row['path']).is_file() for row in service.db.all('SELECT path FROM chunks WHERE meeting_id=?',(id,)))
