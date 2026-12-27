from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from test_manual_review import Engine
from test_pipeline import Capture,Transcriber
from test_processing_pause import manual_worker


def meeting(service,title,text='ישמעו כל הידים והמומחים'):
    m=service.meetings.create(title);id=m['id'];service.meetings.end(id)
    if text:
        with service.db.connect() as db:db.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,0,1,?)',(id,text))
    return id


def finish(service,limit=40):
    for _ in range(limit):
        service.worker.step()
        status=service.batch_reviews.status()
        if status['state']=='completed':return status
    raise AssertionError(service.batch_reviews.status())


def test_batch_continues_after_failure_and_preserves_prior_review_and_transcripts(tmp_path,manual_worker):
    class Mixed(Engine):
        def context(self,rows):
            if any('BAD' in r['text'] for r in rows):raise ValueError('failed generation')
            return super().context(rows)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Mixed())) as c:
        s=c.app.state.service;prior=meeting(s,'Already reviewed');s.reviewer.start(prior);s.reviewer.run_next()
        prior_job=s.reviewer.status(prior)['id']
        first=meeting(s,'First');bad=meeting(s,'Bad','BAD');last=meeting(s,'Last')
        assert c.post('/reviews/batch',json={}).status_code==202
        run=finish(s)
        assert run['total']==3 and run['succeeded']==2 and run['failed']==1
        assert [i['state'] for i in run['items']]==['succeeded','failed','succeeded']
        assert s.reviewer.status(prior)['id']==prior_job
        assert all('הידים' in s.segments.list(id)[0]['transcript'] for id in (first,last))
        assert s.reviewer.status(bad)['state']=='failed'
        assert c.get('/reviews/batch').json()['completed']==3


def test_batch_skips_empty_paused_and_deleted_sessions(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;meeting(s,'Empty',None);paused=meeting(s,'Paused');deleted=meeting(s,'Deleted')
        with s.db.connect() as db:db.execute('UPDATE meetings SET processing_paused=1 WHERE id=?',(paused,))
        c.post('/reviews/batch',json={});s.meetings.delete(deleted)
        run=finish(s)
        assert run['skipped']==2 and run['failed']==0 and run['total']==2
        assert {i['message'] for i in run['items']}=={'No transcript to review','Session processing is paused; resume it before retrying'}


def test_batch_is_idempotent_and_recovers_after_restart(tmp_path,manual_worker):
    class Counted(Engine):
        calls=0
        def context(self,rows):self.calls+=1;return super().context(rows)
    engine=Counted()
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=engine)) as c:
        s=c.app.state.service;meeting(s,'One');meeting(s,'Two')
        id=c.post('/reviews/batch',json={}).json()['id']
        assert c.post('/reviews/batch',json={}).json()['id']==id
        s.worker.step();assert engine.calls==1
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=engine)) as c:
        s=c.app.state.service;run=finish(s)
        assert run['id']==id and run['succeeded']==2 and engine.calls==2
        # The next run excludes all completed reviews, even with pending suggestions.
        c.post('/reviews/batch',json={});run=finish(s)
        assert run['total']==0 and engine.calls==2


def test_batch_pause_with_no_active_review_allows_new_session(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;meeting(s,'One');meeting(s,'Two')
        c.post('/reviews/batch',json={});s.worker.step()
        control=c.post('/processing/pause',json={}).json()
        assert control['paused_batches']==1
        assert s.batch_reviews.status()['state']=='paused'
        assert c.post('/start',json={}).status_code==201
        s.worker.step();assert s.batch_reviews.status()['completed']==0
        c.post('/stop');c.post('/processing/resume',json={})
        assert finish(s)['succeeded']==2


def test_batch_waits_for_transcription_and_reports_preprocessing_failures(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;pending=meeting(s,'Pending',None);failed=meeting(s,'Failed',None)
        for id,status in [(pending,'queued'),(failed,'failed')]:
            path=tmp_path/(id+'.wav');path.write_bytes(b'fake')
            with s.db.connect() as db:db.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status) VALUES(?,0,0,1,?,?)',(id,str(path),status))
        s.meetings.reorder([pending,failed])
        c.post('/reviews/batch',json={});run=finish(s)
        assert run['succeeded']==1 and run['failed']==1
        assert run['items'][0]['meeting_id']==pending and run['items'][0]['state']=='succeeded'


def test_memory_blocked_review_does_not_stop_batch(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;meeting(s,'One');meeting(s,'Two')
        now=[0.];s.worker.clock=lambda:now[0]
        s.worker.monitor=lambda:dict(available_bytes=1024**3)
        c.post('/reviews/batch',json={})
        for _ in range(20):
            now[0]+=31;s.worker.step()
            if s.batch_reviews.status()['state']=='completed':break
        run=s.batch_reviews.status()
        assert run['state']=='completed' and run['failed']==2
        assert all('memory' in i['message'].lower() for i in run['items'])


def test_deleted_entries_disappear_immediately_from_paused_and_completed_batches(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;first=meeting(s,'Delete me');keep=meeting(s,'Keep me')
        c.post('/reviews/batch',json={});c.post('/processing/pause',json={})
        # Simulate stale legacy metadata which was not removed on deletion.
        with s.db.connect() as db:
            db.execute('DELETE FROM segments WHERE meeting_id=?',(first,))
            db.execute('DELETE FROM meetings WHERE id=?',(first,))
        run=c.get('/reviews/batch').json()
        assert run['state']=='paused' and run['total']==1
        assert [i['meeting_id'] for i in run['items']]==[keep]
        c.post('/processing/resume',json={});assert finish(s)['succeeded']==1
        s.meetings.delete(keep)
        assert c.get('/reviews/batch').json()['items']==[]


def test_ready_reviews_do_not_wait_behind_unrelated_speaker_backlog(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;slow=meeting(s,'Slow speaker job');ready_id=meeting(s,'Ready transcript')
        with s.db.connect() as db:db.execute("UPDATE meetings SET diarization_status='pending' WHERE id=?",(slow,))
        s.meetings.reorder([ready_id,slow])
        c.post('/reviews/batch',json={})
        assert s.worker.step()
        assert s.reviewer.status(ready_id)['state']=='ready'
        assert s.meetings.get(slow)['diarization_status']=='pending'
        assert s.reviewer.status(slow) is None
