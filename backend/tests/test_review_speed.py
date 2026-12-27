import json
import pytest
from aleph_backend.review.service import ReviewService, pieces, batches
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from test_manual_review import Engine


def setup(tmp_path,engine,verifier=None):
    db=Database(tmp_path/'notes.sqlite3');meetings=MeetingRepository(db);segments=SegmentRepository(db)
    meeting=meetings.create('speed');id=meeting['id'];meetings.end(id)
    with db.connect() as sql:
        for i in range(24):sql.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,?,?,?,?)',(id,0,i,i+1,'ישמעו כל הידים והמומחים'))
    service=ReviewService(db,segments,engine,verifier=verifier);service.start(id)
    return db,segments,id,service


class Counting(Engine):
    def __init__(self):self.context_calls=[];self.correction_calls=[];self.events=[]
    def context_incremental(self,rows,known):
        self.context_calls.append((rows,known));return super().context(rows)
    def correct(self,rows,context,neighbors):
        self.correction_calls.append(rows);return super().correct(rows,context,neighbors)
    def unload(self):self.events.append('unload')


def test_context_batches_more_rows_without_increasing_text_or_correction_limits(tmp_path):
    engine=Counting();db,segments,id,service=setup(tmp_path,engine)
    service.run_next()
    assert service.status(id)['state']=='ready'
    assert [len(rows) for rows,known in engine.context_calls]==[12,12]
    assert all(sum(len(r['text']) for r in rows)<=1000 for rows,known in engine.context_calls)
    assert len(engine.correction_calls)==6 and all(len(rows)==4 for rows in engine.correction_calls)
    assert engine.context_calls[1][1]['domains']==['Legal']


def test_legacy_completed_sections_survive_batch_change_and_next_resume(tmp_path):
    engine=Counting();db,segments,id,service=setup(tmp_path,engine)
    job=service.status(id);old=batches(pieces(segments.list(id)))
    with db.connect() as sql:
        for i in range(2):
            result=Engine().context([{'id':r['id'],'text':r['transcript']} for r in old[i]])
            sql.execute('INSERT INTO review_checkpoints VALUES(?,?,?,?)',(job['id'],'context',i,json.dumps(result)))
    # Fail after context to exercise a second resume with the saved new plan.
    correct=engine.correct
    engine.correct=lambda *a:(_ for _ in ()).throw(RuntimeError('interrupted'))
    service.run_next()
    assert service.status(id)['state']=='failed'
    assert [len(rows) for rows,known in engine.context_calls]==[12,4]
    engine.correct=correct
    resumed=ReviewService(db,segments,engine);resumed.start(id);resumed.run_next()
    assert resumed.status(id)['state']=='ready'
    assert len(engine.context_calls)==2
    plan=json.loads(db.all("SELECT result_json FROM review_checkpoints WHERE phase='context_plan'")[0]['result_json'])
    assert [len(p) for p in plan]==[4,4,12,4]


@pytest.mark.parametrize('outcome',['ready','failed','cancelled','shutdown'])
def test_unload_on_every_review_exit(tmp_path,outcome):
    engine=Counting();db,segments,id,service=setup(tmp_path,engine)
    original=engine.correct
    def correct(*args):
        if outcome=='failed':raise RuntimeError('failed')
        if outcome=='shutdown':service.shutdown.set()
        if outcome=='cancelled':
            with db.connect() as sql:sql.execute('UPDATE review_jobs SET cancel_requested=1')
        return original(*args)
    engine.correct=correct
    service.run_next()
    assert engine.events[-1]=='unload'
    assert service.status(id)['state']==('queued' if outcome=='shutdown' else outcome)


def test_unload_precedes_audio_inference(tmp_path):
    engine=Counting()
    def verify(*args):
        assert engine.events[0]=='unload';engine.events.append('audio');return 'hypothesis'
    db,segments,id,service=setup(tmp_path,engine,verify)
    audio=tmp_path/'chunk.flac';audio.write_bytes(b'fake audio')
    with db.connect() as sql:sql.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status) VALUES(?,0,0,24,?,\'done\')',(id,str(audio)))
    original=engine.correct
    def uncertain(*args):return [{**c,'uncertain':True} for c in original(*args)]
    engine.correct=uncertain;service.run_next()
    assert service.status(id)['state']=='ready' and 'audio' in engine.events
