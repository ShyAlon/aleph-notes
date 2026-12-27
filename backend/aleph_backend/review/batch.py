"""Durable sequential review orchestration; inference stays on the one worker."""
import logging
from uuid import uuid4
from threading import RLock
from fastapi import HTTPException
from ..monitoring.audit import emit
from ..storage.meeting_repo import now

logger=logging.getLogger(__name__)


class BatchReviewService:
    def __init__(self,db,reviewer,lock=None):
        self.db,self.reviewer=db,reviewer
        self.lock=lock or RLock()

    def prune_deleted(self):
        with self.db.connect() as db:
            db.execute('DELETE FROM review_batch_items WHERE NOT EXISTS(SELECT 1 FROM meetings m WHERE m.id=review_batch_items.meeting_id)')
            finished=db.execute("SELECT id FROM review_batches WHERE state IN ('running','paused') AND NOT EXISTS(SELECT 1 FROM review_batch_items i WHERE i.batch_id=review_batches.id AND i.state IN ('pending','running'))").fetchall()
            for batch in finished:
                db.execute("UPDATE review_batches SET state='completed',message='Review All finished; suggestions require your approval' WHERE id=?",(batch['id'],))
        for batch in finished:emit('audit.batch_completed',batch_id=batch['id'])

    def start(self):
        with self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute("SELECT id FROM review_batches WHERE state IN ('running','paused') ORDER BY rowid DESC LIMIT 1").fetchone()
            if not existing:
                id=uuid4().hex
                db.execute("INSERT INTO review_batches(id,state,created_at,message) VALUES(?,'running',?,'Preparing unreviewed sessions')",(id,now()))
                meetings=db.execute("""SELECT m.id,m.title FROM meetings m LEFT JOIN review_jobs j ON j.meeting_id=m.id
                    WHERE j.id IS NULL OR j.state!='ready' ORDER BY m.sort_order,m.start_time DESC,m.id""").fetchall()
                for m in meetings:
                    db.execute("INSERT INTO review_batch_items(batch_id,meeting_id,title,state) VALUES(?,?,?,'pending')",(id,m['id'],m['title']))
        return self.status()

    def status(self):
        self.prune_deleted()
        rows=self.db.all('SELECT * FROM review_batches ORDER BY rowid DESC LIMIT 1')
        if not rows:return None
        batch=rows[0]
        batch['items']=self.db.all('''SELECT i.*,j.phase,j.completed,j.total,j.message AS review_message
            FROM review_batch_items i JOIN meetings m ON m.id=i.meeting_id LEFT JOIN review_jobs j ON j.id=i.review_id WHERE i.batch_id=? ORDER BY m.sort_order,m.start_time DESC,m.id''',(batch['id'],))
        batch['total']=len(batch['items'])
        for state in ('succeeded','failed','skipped'):
            batch[state]=sum(i['state']==state for i in batch['items'])
        batch['completed']=batch['succeeded']+batch['failed']+batch['skipped']
        return batch

    def result(self,item,state,message):
        with self.db.connect() as db:
            db.execute('UPDATE review_batch_items SET state=?,message=? WHERE id=?',(state,message,item['id']))
        emit('audit.batch_item',batch_id=item['batch_id'],meeting_id=item['meeting_id'],outcome=state)

    def step(self):
        with self.lock:self._step()

    def _step(self):
        self.prune_deleted()
        batches=self.db.all("SELECT * FROM review_batches WHERE state='running' ORDER BY rowid LIMIT 1")
        if not batches:return
        batch=batches[0]
        items=self.db.all("""SELECT i.* FROM review_batch_items i JOIN meetings m ON m.id=i.meeting_id
            WHERE i.batch_id=? AND i.state IN ('pending','running')
            ORDER BY (i.state='running') DESC,m.sort_order,m.start_time DESC,m.id LIMIT 1""",(batch['id'],))
        if not items:
            with self.db.connect() as db:db.execute("UPDATE review_batches SET state='completed',message='Review All finished; suggestions require your approval' WHERE id=?",(batch['id'],))
            emit('audit.batch_completed',batch_id=batch['id'])
            return
        item=items[0]
        try:self.advance(batch,item)
        except HTTPException as exc:self.result(item,'failed',str(exc.detail))
        except Exception as exc:
            logger.error('review.batch_item_failed',extra={'context':{'batch_id':batch['id'],'meeting_id':item['meeting_id'],'error_type':type(exc).__name__}})
            self.result(item,'failed','Could not review this session. Check backend logs and retry Review All.')

    def advance(self,batch,item):
        meetings=self.db.all('SELECT * FROM meetings WHERE id=?',(item['meeting_id'],))
        if not meetings:
            self.result(item,'skipped','Session was deleted');return
        meeting=meetings[0]
        jobs=self.db.all('SELECT * FROM review_jobs WHERE meeting_id=?',(item['meeting_id'],))
        job=jobs[0] if jobs else None
        if item['state']=='running':
            if not job or job['id']!=item['review_id']:
                self.result(item,'failed','The review was removed or replaced');return
            if job['state']=='ready':self.result(item,'succeeded','Suggestions ready for manual approval')
            elif job['state'] in ('failed','blocked','cancelled'):
                self.result(item,'failed',job['error'] or job['message'])
            elif job['state']=='paused' or meeting['processing_paused']:
                with self.db.connect() as db:db.execute("UPDATE review_batches SET state='paused',message='Paused; completed sessions and review sections are saved' WHERE id=?",(batch['id'],))
            else:
                recording=bool(self.db.all('SELECT 1 FROM meetings WHERE end_time IS NULL LIMIT 1'))
                message='Waiting for recording to stop' if recording else 'Reviewing unreviewed sessions'
                if batch['message']!=message:
                    with self.db.connect() as db:db.execute('UPDATE review_batches SET message=? WHERE id=?',(message,batch['id']))
            return
        if job and job['state']=='ready':
            self.result(item,'skipped','Already reviewed');return
        if not meeting['end_time']:
            self.result(item,'skipped','Session is still recording');return
        if meeting['processing_paused']:
            self.result(item,'skipped','Session processing is paused; resume it before retrying');return
        if self.db.all('SELECT 1 FROM meetings WHERE end_time IS NULL LIMIT 1'):
            with self.db.connect() as db:db.execute("UPDATE review_batches SET message='Waiting for recording to stop' WHERE id=?",(batch['id'],))
            return
        chunks=self.db.all('SELECT status FROM chunks WHERE meeting_id=?',(item['meeting_id'],))
        if meeting['accurate_status']=='failed' or meeting['diarization_status']=='failed' or any(c['status']=='failed' for c in chunks):
            self.result(item,'failed','Transcription or speaker labeling failed; retry that processing first');return
        if meeting['accurate_status']=='pending' or meeting['diarization_status']=='pending' or any(c['status']!='done' for c in chunks):
            with self.db.connect() as db:db.execute("UPDATE review_batches SET message='Waiting for transcription and speaker labeling' WHERE id=?",(batch['id'],))
            return
        if not self.db.all('SELECT 1 FROM segments WHERE meeting_id=? LIMIT 1',(item['meeting_id'],)):
            self.result(item,'skipped','No transcript to review');return
        if not job or job['state'] not in ('queued','running'):
            job=self.reviewer.start(item['meeting_id'])
        with self.db.connect() as db:
            # A concurrent Pause must not be undone by queuing the next item.
            db.execute("UPDATE review_batch_items SET state='running',review_id=?,message='Reviewing session' WHERE id=?",(job['id'],item['id']))
            db.execute("UPDATE review_batches SET message='Reviewing unreviewed sessions' WHERE id=?",(batch['id'],))
