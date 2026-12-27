from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from aleph_backend.config.config import Config


def setup(tmp_path):
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db);meeting=repo.create('live')
    with db.connect() as sql:
        for i in range(2):
            path=tmp_path/f'{i}.wav';path.write_bytes(b'fake')
            sql.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path) VALUES(?,?,?,?,?)',(meeting['id'],i,i,1,str(path)))
    return db,repo,meeting['id']


def test_live_chunks_drain_without_rest_before_stop(tmp_path):
    db,repo,id=setup(tmp_path);now=[0.]
    class Fake:
        def transcribe(self,path):now[0]+=2;return [(0,1,'text')]
    worker=TranscriptionWorker(db,SegmentRepository(db),Fake(),clock=lambda:now[0])
    assert worker.step()
    assert len(SegmentRepository(db).list(id))==1 and repo.get(id)['end_time'] is None
    assert worker.step() and len(SegmentRepository(db).list(id))==2
    assert repo.get(id)['end_time'] is None
    assert not worker.step()


def test_live_processing_yields_when_system_cpu_is_busy(tmp_path):
    db,repo,id=setup(tmp_path);calls=[];cpu=[95]
    class Fake:
        def transcribe(self,path):calls.append(path);return [(0,1,'text')]
    worker=TranscriptionWorker(db,SegmentRepository(db),Fake(),monitor=lambda:dict(cpu_percent=cpu[0],available_bytes=8*1024**3))
    assert not worker.step() and not calls
    assert worker.memory_status['paused'] and 'CPU' in worker.memory_status['reason']
    cpu[0]=20;assert worker.step() and calls


def test_speaker_and_review_stages_wait_while_any_recording_is_active(tmp_path):
    db,repo,id=setup(tmp_path)
    with db.connect() as sql:sql.execute('DELETE FROM chunks')
    stopped=repo.create('older',speaker_labels=True);repo.end(stopped['id'])
    calls=[]
    class Speakers:
        def diarize(self,chunks):calls.append('speakers');return []
    class Reviewer:
        engine=object()
        def run_next(self,job_id=None):calls.append('review')
    worker=TranscriptionWorker(db,SegmentRepository(db),object(),diarizer=Speakers(),reviewer=Reviewer())
    assert not worker.step() and not calls
    repo.end(id)
    assert worker.step() and repo.get(stopped['id'])['diarization_status']=='done'
    with db.connect() as sql:sql.execute("INSERT INTO review_jobs(id,meeting_id,state,phase,message) VALUES('job',?,'queued','queued','wait')",(id,))
    live=repo.create('next')
    assert not worker.step() and not calls
    repo.end(live['id']);assert worker.step() and calls==['review']


def test_transcription_thread_default_and_bounds(monkeypatch):
    monkeypatch.delenv('ALEPH_TRANSCRIPTION_THREADS',raising=False)
    assert Config().transcription_threads==4
    monkeypatch.setenv('ALEPH_TRANSCRIPTION_THREADS','100')
    assert Config().transcription_threads==8
    monkeypatch.setenv('ALEPH_TRANSCRIPTION_THREADS','0')
    assert Config().transcription_threads==1


def test_current_recording_chunks_take_priority_over_old_backlog(tmp_path):
    db,repo,old=setup(tmp_path);repo.end(old);live=repo.create('current')
    path=tmp_path/'current.wav';path.write_bytes(b'fake')
    with db.connect() as sql:sql.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path) VALUES(?,0,0,1,?)',(live['id'],str(path)))
    class Fake:
        def transcribe(self,path):return [(0,1,'text')]
    segments=SegmentRepository(db);worker=TranscriptionWorker(db,segments,Fake())
    assert worker.step()
    assert segments.list(live['id']) and not segments.list(old)


def test_old_speaker_inference_yields_automatically_for_new_live_chunks(tmp_path):
    db,repo,old=setup(tmp_path);repo.end(old)
    with db.connect() as sql:
        sql.execute("UPDATE chunks SET status='done'")
        sql.execute("UPDATE meetings SET diarization_status='pending' WHERE id=?",(old,))
        sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,0,1,?)',(old,'old text'))
    class Speakers:
        pause_check=None
        pipeline=object()
        calls=0
        def diarize(self,chunks):
            self.calls+=1
            if self.calls==1:
                self.live=repo.create('new recording')
                self.pause_check()  # the next real model batch callback
            return [(0,1,'speaker')]
    class Fake:
        def transcribe(self,path):return [(0,1,'live words')]
    speakers=Speakers();segments=SegmentRepository(db)
    worker=TranscriptionWorker(db,segments,Fake(),diarizer=speakers)
    assert worker.step()
    assert speakers.pipeline is None  # release older speaker model before Whisper
    assert repo.get(old)['diarization_status']=='pending'
    assert repo.get(old)['processing_paused']==0  # temporary yield, not a user pause
    path=tmp_path/'live.wav';path.write_bytes(b'fake')
    with db.connect() as sql:sql.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path) VALUES(?,0,0,1,?)',(speakers.live['id'],str(path)))
    assert worker.step() and segments.list(speakers.live['id'])[0]['transcript']=='live words'
    assert repo.get(old)['diarization_status']=='pending'
    repo.end(speakers.live['id'])
    assert worker.step() and repo.get(old)['diarization_status']=='done'
    assert speakers.calls==2


def test_new_transcription_bypasses_rest_from_speaker_operation(tmp_path):
    db,repo,id=setup(tmp_path)
    class Fake:
        def transcribe(self,path):return [(0,1,'text')]
    worker=TranscriptionWorker(db,SegmentRepository(db),Fake(),clock=lambda:0.)
    worker.live_next_at=10.
    assert worker.step()
    assert len(SegmentRepository(db).list(id))==1


def test_transcription_throughput_logs_remaining_audio(tmp_path,caplog):
    import logging
    db,repo,id=setup(tmp_path)
    class Fake:
        def transcribe(self,path):return [(0,1,'text')]
    worker=TranscriptionWorker(db,SegmentRepository(db),Fake())
    with caplog.at_level(logging.INFO):assert worker.step()
    record=next(r for r in caplog.records if r.message=='audit.transcription_throughput')
    assert record.context['meeting_id']==id
    assert record.context['queued_chunks']==1 and record.context['queued_audio_seconds']==1
    assert record.context['real_time_factor']>=0
