import sqlite3
import pytest
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from test_batch_review import meeting,finish
from test_processing_pause import manual_worker
from test_pipeline import Capture,Transcriber
from test_manual_review import Engine


def test_order_persists_and_invalid_stale_lists_do_not_change_it(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;ids=[meeting(s,str(i)) for i in range(3)]
        assert [m['id'] for m in c.get('/meetings').json()]==list(reversed(ids))
        desired=[ids[1],ids[0],ids[2]]
        assert c.put('/meetings/order',json={'ids':desired}).status_code==200
        assert [m['id'] for m in c.get('/meetings').json()]==desired
        assert c.put('/meetings/order',json={'ids':[ids[0],ids[0],ids[2]]}).status_code==422
        assert c.put('/meetings/order',json={'ids':ids[:2]}).status_code==409
        assert [m['id'] for m in c.get('/meetings').json()]==desired
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        assert [m['id'] for m in c.get('/meetings').json()]==desired
        new=meeting(c.app.state.service,'new')
        assert [m['id'] for m in c.get('/meetings').json()]==[new]+desired


def test_batch_follows_sidebar_order_and_reordering_changes_only_remaining_work(tmp_path,manual_worker):
    class Track(Engine):
        def __init__(self):self.ids=[]
        def context(self,rows):self.ids.append(rows[0]['id']);return super().context(rows)
    engine=Track()
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=engine)) as c:
        s=c.app.state.service;ids=[meeting(s,str(i)) for i in range(3)]
        segment_ids={id:s.segments.list(id)[0]['id'] for id in ids}
        s.meetings.reorder(ids)
        c.post('/reviews/batch',json={});s.worker.step()
        assert engine.ids==[segment_ids[ids[0]]]
        desired=[ids[2],ids[0],ids[1]]
        c.put('/meetings/order',json={'ids':desired})
        assert [i['meeting_id'] for i in c.get('/reviews/batch').json()['items']]==desired
        assert finish(s)['succeeded']==3
        assert engine.ids==[segment_ids[id] for id in [ids[0],ids[2],ids[1]]]


def test_legacy_meetings_keep_existing_newest_first_order_on_migration(tmp_path):
    path=tmp_path/'old.sqlite3'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,title TEXT NOT NULL,start_time TEXT NOT NULL,end_time TEXT)')
        db.executemany('INSERT INTO meetings VALUES(?,?,?,?)',[('old','Old','2026-01-01','done'),('new','New','2026-02-01','done')])
    repo=MeetingRepository(Database(path))
    assert [m['id'] for m in repo.list()]==['new','old']
    repo.reorder(['old','new'])
    assert [m['id'] for m in MeetingRepository(Database(path)).list()]==['old','new']


def test_preprocessing_of_top_session_precedes_unrelated_backlog(tmp_path,manual_worker):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as c:
        s=c.app.state.service;old=meeting(s,'Old backlog');top=meeting(s,'Top session')
        for id in (old,top):
            path=tmp_path/(id+'.flac');path.write_bytes(b'fake')
            with s.db.connect() as db:
                db.execute("UPDATE meetings SET diarization_status='pending' WHERE id=?",(id,))
                db.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status) VALUES(?,0,0,1,?,'done')",(id,str(path)))
        class Speakers:
            calls=[]
            def diarize(self,chunks):self.calls.append(chunks[0]['meeting_id']);return [(0,1,'A')]
        speakers=Speakers();s.worker.diarizer=speakers;s.meetings.reorder([top,old])
        c.post('/reviews/batch',json={})
        s.worker.step();assert speakers.calls==[top]
        s.worker.step();assert s.reviewer.status(top)['state']=='ready'
        assert speakers.calls==[top] and s.meetings.get(old)['diarization_status']=='pending'
