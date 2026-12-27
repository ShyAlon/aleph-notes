import json
from threading import Event
import pytest
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.review.service import ReviewService
from test_pipeline import Capture, Transcriber, wait

class Engine:
    def available(self):return True
    def context(self,rows):
        return dict(domain='Legal',languages=['Hebrew'],entities=[dict(value='המומחים',kind='term',evidence_ids=[rows[0]['id']]),dict(value='invented person',kind='name',evidence_ids=[rows[0]['id']])])
    def correct(self,rows,context,neighbors):
        return [dict(segment_id=rows[0]['id'],proposed=rows[0]['text'].replace('הידים','העדים'),reason='Legal context',uncertain=False)]


def ready(client,text='ישמעו כל הידים והמומחים'):
    s=client.app.state.service
    meeting=s.meetings.create('Review test')
    s.meetings.end(meeting['id'])
    with s.db.connect() as db:db.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,?,?,?,?)',(meeting['id'],0,0,3,text))
    return meeting['id']


def test_manual_review_progress_accept_reject_undo_and_original(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        id=ready(c)
        assert c.get('/meeting/'+id+'/review').json() is None
        assert c.post('/meeting/'+id+'/review',json={}).status_code==202
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='ready')
        review=c.get('/meeting/'+id+'/review').json()
        assert review['completed']==review['total']==1
        assert review['audio_available']==0
        assert [e['value'] for e in review['analysis']['entities']]==['המומחים']
        proposal=review['proposals'][0]
        segment=c.get('/meeting/'+id).json()['segments'][0]
        assert 'הידים' in segment['transcript'] and segment['original_transcript'] is None
        assert c.post('/meeting/'+id+'/review',json={}).status_code==409
        route=f"/meeting/{id}/review/{proposal['id']}"
        assert c.patch(route,json={'decision':'accepted'}).status_code==200
        segment=c.get('/meeting/'+id).json()['segments'][0]
        assert 'העדים' in segment['transcript'] and 'הידים' in segment['original_transcript']
        assert c.get('/search',params={'q':'העדים'}).json()
        assert c.patch(route,json={'decision':'pending'}).status_code==200
        assert 'הידים' in c.get('/meeting/'+id).json()['segments'][0]['transcript']
        assert c.patch(route,json={'decision':'rejected'}).status_code==200


def test_numeric_fact_changes_are_blocked(tmp_path):
    class Numbers(Engine):
        def correct(self,rows,context,neighbors):return [dict(segment_id=rows[0]['id'],proposed='נקבע ליום 17 בשעה 9',reason='Guess',uncertain=False)]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Numbers())) as c:
        id=ready(c,'נקבע ליום 16 בשעה 9')
        c.post('/meeting/'+id+'/review',json={})
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='ready')
        p=c.get('/meeting/'+id+'/review').json()['proposals'][0]
        assert p['blocked']==1 and p['uncertain']==1
        assert c.patch(f"/meeting/{id}/review/{p['id']}",json={'decision':'accepted'}).status_code==422
        assert '16' in c.get('/meeting/'+id).json()['segments'][0]['transcript']


def test_cancellation_during_generation_preserves_transcript(tmp_path):
    entered,release=Event(),Event()
    class Blocking(Engine):
        def context(self,rows):entered.set();assert release.wait(5);return super().context(rows)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Blocking())) as c:
        try:
            id=ready(c);c.post('/meeting/'+id+'/review',json={});assert entered.wait(5)
            job=c.get('/meeting/'+id+'/review').json()
            assert job['state']=='running' and job['phase']=='context' and job['completed']==0 and job['total']==1
            assert c.post('/start',json={}).status_code==409
            assert c.post('/meeting/'+id+'/review/cancel',json={}).status_code==200
        finally:release.set()
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='cancelled')
        assert 'הידים' in c.get('/meeting/'+id).json()['segments'][0]['transcript']


def test_malformed_model_output_cannot_change_transcript(tmp_path):
    class Invalid(Engine):
        def correct(self,rows,context,neighbors):return [dict(segment_id=999999,proposed='bad',reason='bad',uncertain=False)]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Invalid())) as c:
        id=ready(c);c.post('/meeting/'+id+'/review',json={})
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='failed')
        assert 'הידים' in c.get('/meeting/'+id).json()['segments'][0]['transcript']
        assert not c.get('/meeting/'+id+'/review').json()['proposals']


def test_retention_cleanup_and_audio_review_protection(tmp_path):
    entered,release=Event(),Event()
    class Blocking(Engine):
        def context(self,rows):entered.set();assert release.wait(5);return super().context(rows)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Blocking())) as c:
        c.put('/settings',json={'speaker_labels':False,'retain_audio_for_debug':True})
        id=c.post('/start',json={}).json()['id']
        assert c.post('/meeting/'+id+'/audio/cleanup',json={}).status_code==409
        c.post('/stop')
        c.post('/meeting/'+id+'/process')
        wait(lambda:bool(c.get('/meeting/'+id).json()['segments']))
        wait(lambda:all(j['state']=='done' for j in c.get('/processing/queue').json()))
        assert list((tmp_path/'audio'/id).glob('*.flac'))
        before=c.get('/audio/storage').json()
        assert before['total_bytes']>0 and before['reclaimable_bytes']>0
        try:
            c.post('/meeting/'+id+'/review',json={});assert entered.wait(5)
            assert c.post('/meeting/'+id+'/audio/cleanup',json={}).status_code==409
            assert c.post('/audio/cleanup',json={}).json()['deleted_bytes']==0
        finally:release.set()
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='ready')
        assert c.post('/meeting/'+id+'/audio/cleanup',json={}).json()['deleted_bytes']>0
        assert c.get('/meeting/'+id).json()['segments']
        assert c.get('/audio/storage').json()['total_bytes']==0


def test_delete_during_review_does_not_resurrect_data(tmp_path):
    entered,release=Event(),Event()
    class Blocking(Engine):
        def context(self,rows):entered.set();assert release.wait(5);return super().context(rows)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Blocking())) as c:
        try:
            id=ready(c);c.post('/meeting/'+id+'/review',json={});assert entered.wait(5)
            assert c.delete('/meeting/'+id).status_code==204
        finally:release.set()
    from aleph_backend.storage.database import Database
    db=Database(tmp_path/'notes.sqlite3')
    assert db.all('SELECT * FROM review_jobs')==[] and db.all('SELECT * FROM review_proposals')==[]


def test_audio_recheck_phase_and_hypothesis_are_saved_without_applying(tmp_path):
    class Uncertain(Engine):
        def correct(self,rows,context,neighbors):return [dict(segment_id=rows[0]['id'],proposed=rows[0]['text'],reason='Unclear wording',uncertain=True)]
    class AudioTranscriber(Transcriber):
        def verify_audio(self,chunks,start,end,analysis):
            assert chunks and analysis['domains']==['Legal']
            return 'Second recognition hypothesis'
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,AudioTranscriber(),review_engine=Uncertain())) as c:
        s=c.app.state.service
        c.put('/settings',json={'speaker_labels':False,'retain_audio_for_debug':True})
        id=c.post('/start',json={}).json()['id'];c.post('/stop');c.post('/meeting/'+id+'/process')
        wait(lambda:bool(c.get('/meeting/'+id).json()['segments']))
        wait(lambda:all(j['state']=='done' for j in c.get('/processing/queue').json()))
        phases=[]
        progress=s.reviewer.progress
        def record(job,phase,done,total,message):
            phases.append((phase,done,total));return progress(job,phase,done,total,message)
        s.reviewer.progress=record
        c.post('/meeting/'+id+'/review',json={})
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='ready')
        job=c.get('/meeting/'+id+'/review').json()
        assert [p[0] for p in phases]==['context','correction','audio','audio','validation']
        assert job['proposals'][0]['audio_evidence']=='Second recognition hypothesis'
        assert job['proposals'][0]['decision']=='pending'


def test_interrupted_review_is_recoverable_on_restart(tmp_path,monkeypatch):
    from aleph_backend.storage.database import Database
    from aleph_backend.storage.meeting_repo import MeetingRepository
    monkeypatch.setattr('aleph_backend.workers.transcription_worker.TranscriptionWorker.start',lambda self:None)
    monkeypatch.setattr('aleph_backend.workers.transcription_worker.TranscriptionWorker.stop',lambda self:None)
    db=Database(tmp_path/'notes.sqlite3');m=MeetingRepository(db).create('Interrupted');MeetingRepository(db).end(m['id'])
    with db.connect() as sql:sql.execute("INSERT INTO review_jobs(id,meeting_id,state,phase,message) VALUES('interrupted',?,'running','correction','old')",(m['id'],))
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        job=c.get('/meeting/'+m['id']+'/review').json()
        assert job['state']=='queued' and 'interrupted' in job['message']


def test_review_requires_final_transcript_and_local_model(tmp_path):
    class Missing(Engine):
        def available(self):return False
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Missing())) as c:
        id=ready(c)
        assert c.post('/meeting/'+id+'/review',json={}).status_code==503
        active=c.post('/start',json={}).json()['id']
        assert c.post('/meeting/'+active+'/review',json={}).status_code==409


def test_review_resume_skips_completed_calls(tmp_path):
    from aleph_backend.storage.database import Database
    from aleph_backend.storage.meeting_repo import MeetingRepository
    from aleph_backend.storage.segment_repo import SegmentRepository
    db=Database(tmp_path/'resume.sqlite3');repo=MeetingRepository(db)
    meeting=repo.create('Resume');repo.end(meeting['id'])
    with db.connect() as sql:
        for i in range(3):sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,?,?,?,?)',(meeting['id'],i,i*3,i*3+3,'הידים '*100))
    class Interrupted(Engine):
        contexts=0;corrections=0;interrupt=True
        def context(self,rows):self.contexts+=1;return super().context(rows)
        def correct(self,rows,context,neighbors):
            self.corrections+=1
            if self.corrections==2 and self.interrupt:raise RuntimeError('interrupted')
            return super().correct(rows,context,neighbors)
    engine=Interrupted();service=ReviewService(db,SegmentRepository(db),engine)
    service.start(meeting['id']);service.run_next()
    assert service.status(meeting['id'])['state']=='failed'
    contexts=engine.contexts;engine.interrupt=False
    service=ReviewService(db,SegmentRepository(db),engine)
    service.start(meeting['id']);service.run_next()
    assert service.status(meeting['id'])['state']=='ready'
    assert engine.contexts==contexts and engine.corrections==4
