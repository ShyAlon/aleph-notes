from ..monitoring.control import ProcessingPaused
from ..monitoring.audit import audited, emit
from ..monitoring.priority import lower_processing_priority
from ..monitoring.sleep_guard import ProcessingSleepGuard
import logging
import json
import hashlib
from threading import Event, Thread, RLock
from pathlib import Path
from time import monotonic
from ..monitoring.health import resource_status
from ..diarization.alignment import label_segments

logger = logging.getLogger(__name__)

class TranscriptionWorker:
    def __init__(self, db, segments, transcriber, monitor=resource_status, diarizer=None, reviewer=None, clock=monotonic, sleep_guard=None):
        self.db, self.segments, self.transcriber, self.monitor = db, segments, transcriber, monitor
        self.sleep_guard=sleep_guard if sleep_guard is not None else ProcessingSleepGuard()
        self.reviewer = reviewer
        self.diarizer = diarizer
        self.stopping = Event()
        self.last_error = None
        self.memory_paused = False
        self.clock=clock
        self.released_task=None
        self.memory_wait={}
        self.last_audit_sample=None
        self.processing_lock=RLock()
        self.prepare_processing=None
        self.execution_lock=RLock()
        self.live_next_at=0.
        self.activity=None
        self.current_meeting=None
        self.current_stage=None
        self.speaker_progress=None
        self.yielded_for_recording=False
        self.batch_reviews=None
        self.memory_status={'stage':'idle','paused':False,'reason':None}
        self.thread = Thread(target=self.run, daemon=True, name='aleph-transcription')
    def report_speaker_progress(self,step,completed,total):
        self.speaker_progress=(str(step),int(completed) if completed is not None else None,int(total) if total is not None else None)
        activity=self.activity
        if activity:self.activity={**activity,'speaker_progress':self.speaker_progress}

    def check_pause(self,id):
        if self.stopping.is_set():raise ProcessingPaused()
        if self.db.all('SELECT 1 FROM meetings WHERE id=? AND processing_paused=1',(id,)):raise ProcessingPaused()
        if self.db.all('SELECT 1 FROM meetings WHERE end_time IS NULL AND id!=? LIMIT 1',(id,)):
            self.yielded_for_recording=True
            raise ProcessingPaused()

    def control_status(self):
        paused=self.db.all("SELECT COUNT(*) AS count FROM meetings WHERE (processing_paused=1 AND (manual_processing=0 OR processing_requested=1)) OR id IN (SELECT meeting_id FROM processing_queue WHERE state='paused')")[0]['count']
        pausing=bool(self.current_meeting and self.db.all('SELECT 1 FROM meetings WHERE id=? AND processing_paused=1',(self.current_meeting,)))
        pending=self.db.all("""SELECT COUNT(*) AS count FROM meetings m WHERE m.end_time IS NOT NULL AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1) AND
            (m.accurate_status='pending' OR m.diarization_status='pending' OR EXISTS(SELECT 1 FROM chunks c WHERE c.meeting_id=m.id AND c.status='queued')
            OR EXISTS(SELECT 1 FROM review_jobs j WHERE j.meeting_id=m.id AND j.state IN ('queued','running')))""")[0]['count']
        batch_paused=self.db.all("SELECT COUNT(*) AS count FROM review_batches WHERE state='paused'")[0]['count']
        batch_running=bool(self.db.all("SELECT 1 FROM review_batches WHERE state='running' LIMIT 1"))
        runnable = bool(self.db.all("""
            SELECT 1 FROM processing_queue task
            JOIN meetings meeting ON meeting.id=task.meeting_id
            LEFT JOIN processing_queue parent ON parent.id=task.prerequisite_id
            WHERE (task.state='running' AND meeting.processing_paused=0)
               OR (task.state='queued' AND (task.prerequisite_id IS NULL OR parent.state='done')
                   AND NOT EXISTS (SELECT 1 FROM processing_queue WHERE state='running'))
            LIMIT 1
        """))
        return dict(paused_meetings=paused, paused_batches=batch_paused, pausing=pausing,
                    can_pause=bool(pending or batch_running or runnable), current_stage=self.current_stage)

    def start(self): self.thread.start()
    def run(self):
        lower_processing_priority()
        logger.info('transcription.worker_started')
        try:
            while not self.stopping.is_set():
                try:
                    if self.step():continue
                except ProcessingPaused:
                    self.sleep_guard.set_processing(False)
                    continue
                except Exception as exc:
                    self.sleep_guard.set_processing(False)
                    self.last_error = str(exc)
                    logger.exception('transcription.worker_iteration_failed')
                self.stopping.wait(0.5)
        finally:self.sleep_guard.close()
        logger.info('transcription.worker_stopped')

    def step(self):
        with self.execution_lock:
            return self._step()

    def advance_processing_queue(self):
        with self.processing_lock:
            return self._advance_processing_queue()

    def _advance_processing_queue(self):
        if not self.prepare_processing:return
        # This runs under the worker's execution lock, after any in-flight chunk.
        with self.db.connect() as db:
            db.execute("UPDATE processing_queue SET state='cancelled' WHERE state='stopping'")
        running=self.db.all("SELECT * FROM processing_queue WHERE state='running' ORDER BY rowid LIMIT 1")
        if running:
            job=running[0];id=job['meeting_id'];stage=job['stage']
            meeting=self.db.all('SELECT * FROM meetings WHERE id=?',(id,))
            if not meeting:return
            m=meeting[0];chunks=self.db.all('SELECT status,accurate_done FROM chunks WHERE meeting_id=?',(id,))
            failed=any(c['status']=='failed' for c in chunks) if stage=='transcription' else m['accurate_status']=='failed' if stage=='accurate' else m['diarization_status']=='failed'
            done=all(c['status']=='done' for c in chunks) if stage=='transcription' else m['accurate_status']=='done' if stage=='accurate' else m['diarization_status']=='done'
            if stage=='review':
                reviews=self.db.all('SELECT state FROM review_jobs WHERE meeting_id=?',(id,))
                failed=bool(reviews and reviews[0]['state'] in ('failed','blocked','cancelled'))
                done=bool(reviews and reviews[0]['state']=='ready')
            if not failed and not done:return
            with self.db.connect() as db:
                db.execute('UPDATE processing_queue SET state=?,error=? WHERE id=?',('failed' if failed else 'done','Processing failed; see session details' if failed else None,job['id']))
                db.execute('UPDATE meetings SET processing_requested=0,processing_paused=0 WHERE id=?', (id,))
                if stage == 'transcription' and not failed:
                    # Older versions could enqueue a duplicate while the same pass was running.
                    db.execute("""
                        UPDATE processing_queue AS duplicate
                        SET state='cancelled', error='A matching transcription completed'
                        WHERE meeting_id=? AND stage='transcription' AND engine=?
                          AND state IN ('queued','paused') AND prerequisite_id IS NULL
                          AND NOT EXISTS (
                              SELECT 1 FROM processing_queue child WHERE child.prerequisite_id=duplicate.id
                          )
                    """, (id, job['engine']))
        if self.db.all('SELECT 1 FROM meetings WHERE end_time IS NULL LIMIT 1'):return
        with self.db.connect() as db:
            db.execute("""
                UPDATE processing_queue AS task
                SET state='failed', error='An earlier step in this cycle failed, was stopped, or was deleted'
                WHERE state IN ('queued','paused') AND prerequisite_id IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM processing_queue parent WHERE parent.id=task.prerequisite_id
                    AND parent.state NOT IN ('failed','cancelled')
                  )
            """)
        queued = self.db.all("""
            SELECT task.* FROM processing_queue task
            LEFT JOIN processing_queue parent ON parent.id=task.prerequisite_id
            WHERE task.state='queued' AND (task.prerequisite_id IS NULL OR parent.state='done')
            ORDER BY task.position, task.rowid LIMIT 1
        """)
        if not queued:return
        job=queued[0]
        if self.db.all("SELECT 1 FROM meeting_materials WHERE meeting_id=? AND state IN ('queued','extracting')",(job['meeting_id'],)):return
        with self.db.connect() as db:
            if db.execute("UPDATE processing_queue SET state='running',error=NULL WHERE id=? AND state='queued'",(job['id'],)).rowcount==0:return
        try:
            self.prepare_processing(job['meeting_id'],job['stage'],job.get('engine','cpu'))
        except Exception as error:
            if getattr(error,'detail',None)=='Stop recording before processing audio':
                with self.db.connect() as db:db.execute("UPDATE processing_queue SET state='queued' WHERE id=?",(job['id'],))
                return
            with self.db.connect() as db:db.execute("UPDATE processing_queue SET state='failed',error=? WHERE id=?",(str(getattr(error,'detail','Could not prepare processing'))[:300],job['id']))

    def _step(self):
        self.advance_processing_queue()
        if self.batch_reviews:self.batch_reviews.step()
        if self.last_audit_sample is None or self.clock()-self.last_audit_sample>=10:
            self.last_audit_sample=self.clock()
            emit('audit.queue', chunks=self.db.all('SELECT status,COUNT(*) AS count,SUM(duration) AS audio_seconds FROM chunks GROUP BY status'),
                 reviews=self.db.all('SELECT state,COUNT(*) AS count FROM review_jobs GROUP BY state'),
                 speakers=self.db.all('SELECT diarization_status AS state,COUNT(*) AS count FROM meetings GROUP BY diarization_status'),
                 **self.memory_status)
        heads=self.db.all("""SELECT i.meeting_id FROM review_batch_items i JOIN review_batches b ON b.id=i.batch_id JOIN meetings m ON m.id=i.meeting_id
            WHERE b.state='running' AND i.state IN ('pending','running') AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1)
            ORDER BY b.rowid,(i.state='running') DESC,m.sort_order,m.start_time DESC,m.id LIMIT 1""")
        head=heads[0]['meeting_id'] if heads else None
        chunks=self.db.all("SELECT c.* FROM chunks c JOIN meetings m ON m.id=c.meeting_id WHERE c.status='queued' AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1) ORDER BY (m.end_time IS NULL) DESC,(m.id=?) DESC,c.rowid LIMIT 1",(head,))
        recording=bool(self.db.all('SELECT 1 FROM meetings WHERE end_time IS NULL LIMIT 1'))
        meetings=[];reviews=[]
        if not recording:
            reviews=self.db.all("""SELECT j.* FROM review_jobs j JOIN meetings m ON m.id=j.meeting_id
                JOIN review_batch_items i ON i.review_id=j.id JOIN review_batches b ON b.id=i.batch_id
                WHERE j.state='queued' AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1) AND i.state='running' AND b.state='running'
                ORDER BY i.id LIMIT 1""")
            if reviews:chunks=[]
        if not chunks and not reviews and self.diarizer and hasattr(self.diarizer,'diarize_chunk'):
            chunks=self.db.all("""SELECT c.* FROM chunks c JOIN meetings m ON m.id=c.meeting_id
                WHERE m.live_speakers=1 AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1) AND c.status='done' AND c.live_speaker_status='pending'
                ORDER BY (m.end_time IS NULL) DESC,(m.id=?) DESC,m.sort_order,c.chunk_number LIMIT 1""",(head,))
            if chunks:chunks[0]['_live_speakers']=True
        if not chunks and not reviews and not recording and hasattr(self.transcriber,'transcribe_accurate'):
            chunks=self.db.all("""SELECT c.* FROM chunks c JOIN meetings m ON m.id=c.meeting_id
                WHERE m.end_time IS NOT NULL AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1) AND m.accurate_status='pending'
                AND c.status='done' AND c.accurate_done=0
                AND NOT EXISTS(SELECT 1 FROM chunks q WHERE q.meeting_id=m.id AND q.status!='done')
                ORDER BY (m.id=?) DESC,m.sort_order,c.chunk_number LIMIT 1""",(head,))
            if chunks:chunks[0]['_accurate']=True
            with self.db.connect() as db:
                db.execute("""UPDATE meetings SET accurate_status='done' WHERE end_time IS NOT NULL AND accurate_status='pending'
                    AND NOT EXISTS(SELECT 1 FROM chunks c WHERE c.meeting_id=meetings.id AND (c.status!='done' OR c.accurate_done=0))""")
        if not chunks and not reviews and not recording and self.diarizer:
            meetings=self.db.all("""SELECT * FROM meetings m WHERE m.end_time IS NOT NULL
                AND m.diarization_status='pending' AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1) AND m.accurate_status IN ('done','disabled')
                AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.meeting_id=m.id AND c.status!='done')
                ORDER BY (m.id=?) DESC,m.sort_order,m.start_time LIMIT 1""",(head,))
        if not chunks and not meetings and not reviews and not recording and self.reviewer:
            reviews=self.db.all("SELECT j.* FROM review_jobs j JOIN meetings m ON m.id=j.meeting_id WHERE j.state='queued' AND m.processing_paused=0 AND (m.manual_processing=0 OR m.processing_requested=1) ORDER BY j.rowid LIMIT 1")
        if not chunks and not meetings and not reviews:
            self.sleep_guard.set_processing(False)
            self.memory_status={'stage':'idle','paused':False,'reason':None,'mode':'low_power' if recording else 'normal'}
            self.memory_paused=False
            return False
        stage=('live_speakers' if chunks[0].get('_live_speakers') else 'accurate' if chunks[0].get('_accurate') else 'transcription') if chunks else 'diarization' if meetings else 'review'
        key=(stage,(chunks or meetings or reviews)[0].get('id',chunks[0]['meeting_id'] if chunks else ''))
        if recording and stage!='transcription' and self.clock()<self.live_next_at:
            self.memory_status={'stage':stage,'paused':False,'reason':'Resting briefly between live operations','mode':'low_power','cooling_down':True}
            return False
        if meetings:self.release_models()
        if chunks and chunks[0].get('_live_speakers'):
            loader=getattr(self.transcriber,'loader',None)
            if loader and hasattr(loader,'release'):loader.release()
        elif chunks and self.diarizer and getattr(self.diarizer,'pipeline',None) is not None:
            self.diarizer.pipeline=None
            import gc
            gc.collect()
        memory=self.monitor()
        if recording and memory.get('cpu_percent',0)>=85:
            self.sleep_guard.set_processing(False)
            self.memory_status={'stage':stage,'paused':True,'reason':('Speaker labeling' if stage=='live_speakers' else 'Live transcription')+' waiting for system CPU usage to fall below 85%','mode':'low_power'}
            return False
        # The fallback supports injected legacy test monitors; production always
        # reports psutil.available, which includes reclaimable macOS memory.
        available=memory.get('available_bytes',int((100-memory.get('memory_percent',0))/100*16*1024**3))
        loader=getattr(self.transcriber,'loader',None)
        if chunks and chunks[0].get('_live_speakers'):required=2*1024**3
        elif chunks:
            provider=getattr(self.transcriber,'profile_provider',None)
            profile=provider(chunks[0]['path']) if provider else {}
            full=profile.get('transcription_model')=='hebrew_large' and (chunks[0].get('language') or profile.get('transcription_language'))=='he'
            required=(768 if full else 384)*1024**2 if loader and getattr(loader,'model',None) is not None else (4 if full else 2)*1024**3
            if stage=='transcription' and profile.get('transcription_engine')=='mlx':
                resident=getattr(loader,'engine','cpu')=='mlx' and getattr(loader,'model',None) is not None
                required=(1536 if full else 1024)*1024**2 if resident else (6 if full else 4)*1024**3
        elif meetings:
            duration=self.db.all('SELECT MAX(start_sec+duration) AS duration FROM chunks WHERE meeting_id=?',(meetings[0]['id'],))[0]['duration'] or 0
            required=2*1024**3+int(duration*16000*4)
        else:required=self.reviewer.engine.memory_requirement() if hasattr(self.reviewer.engine,'memory_requirement') else 2*1024**3
        paused=available<required
        reason=(f'{stage.capitalize()} waiting for memory: {available/1024**3:.1f} GiB available; approximately {required/1024**3:.1f} GiB additional headroom needed. '
                'Close an unused large model or choose a smaller review model, then retry.') if paused else None
        self.memory_status={'stage':stage,'paused':paused,'reason':reason,'available_bytes':available,'required_bytes':required,'mode':'low_power' if recording else 'normal'}
        if paused != self.memory_paused:
            emit('audit.memory_admission', stage=stage, paused=paused, available_bytes=available, required_bytes=required)
            logger.log(logging.WARNING if paused else logging.INFO,'processing.memory_paused' if paused else 'processing.memory_resumed',
                extra={'context':{'stage':stage,'available_bytes':available,'required_bytes':required}})
        self.memory_paused=paused
        if paused:
            self.sleep_guard.set_processing(False)
            if self.released_task != key:
                self.release_models()  # Release Aleph-owned caches only, never another process.
                self.released_task=key
            if reviews:
                job=reviews[0]
                started=self.memory_wait.setdefault(job['id'],self.clock())
                with self.db.connect() as db:
                    if self.clock()-started >= 30:
                        db.execute("UPDATE review_jobs SET state='blocked',message='Review could not start: insufficient memory',error=? WHERE id=? AND state='queued'",(reason,job['id']))
                    else:
                        db.execute("UPDATE review_jobs SET message=? WHERE id=? AND state='queued'",(reason,job['id']))
            return False
        self.released_task=None
        self.current_meeting=(chunks or meetings or reviews)[0].get('meeting_id') if not meetings else meetings[0]['id']
        self.current_stage=stage
        self.speaker_progress=None
        self.activity=dict(meeting_id=self.current_meeting,stage=stage,speaker_progress=None)
        self.yielded_for_recording=False
        self.sleep_guard.set_processing(True)
        try:
            if self.db.all("SELECT 1 FROM processing_queue WHERE meeting_id=? AND state='stopping'",(self.current_meeting,)):
                return False
            if chunks:
                started=self.clock()
                if chunks[0].get('_live_speakers'):self.label_chunk(chunks[0])
                elif chunks[0].get('_accurate'):self.process_accurate(chunks[0])
                else:self.process(chunks[0])
                completed=self.db.all("SELECT status FROM chunks WHERE meeting_id=? AND chunk_number=?",(chunks[0]['meeting_id'],chunks[0]['chunk_number']))
                if recording and stage!='transcription' and completed and completed[0]['status']=='done':
                    rest=min(10.,max(.5,self.clock()-started))
                    self.live_next_at=self.clock()+rest
                    emit('audit.live_processing_rest',rest_seconds=rest)
                else:self.live_next_at=0.
            elif meetings:self.label_meeting(meetings[0])
            else:
                self.memory_wait.pop(reviews[0]['id'],None)
                self.reviewer.run_next(reviews[0]['id'])
        finally:
            id=self.current_meeting
            self.activity=None
            self.current_meeting=None
            self.current_stage=None
            if self.stopping.is_set() or self.yielded_for_recording or (id and self.db.all('SELECT 1 FROM meetings WHERE id=? AND processing_paused=1',(id,))):
                self.sleep_guard.set_processing(False)
                self.release_models()
        return True

    @audited('transcription.chunk', lambda self, chunk: {'meeting_id':chunk['meeting_id'],'chunk_number':chunk['chunk_number'],'audio_seconds':chunk['duration']})
    def process(self, chunk):
        queue=self.db.all("SELECT COUNT(*) AS queued_chunks,COALESCE(SUM(duration),0) AS queued_audio_seconds FROM chunks WHERE meeting_id=? AND status='queued'",(chunk['meeting_id'],))[0]
        context = {'meeting_id': chunk['meeting_id'], 'chunk_number': chunk['chunk_number'], 'audio_seconds': chunk['duration'], **queue}
        started = monotonic()
        # An active retry is not a continuation of the previous failure. Keep
        # per-chunk failure history in SQLite, but clear the live health warning.
        self.last_error = None
        logger.info('transcription.chunk_started', extra={'context': context})
        try:
            meeting = self.db.all('SELECT diarization_status,retain_audio,manual_processing FROM meetings WHERE id=?', (chunk['meeting_id'],))
            transcribe = self.transcriber.transcribe
            if meeting and (meeting[0]['diarization_status'] == 'pending' or meeting[0]['manual_processing']):
                transcribe = getattr(self.transcriber, 'transcribe_for_speakers', transcribe)
            segments = transcribe(chunk['path'])
            if hasattr(self.transcriber,'last_language'):
                with self.db.connect() as db:db.execute('UPDATE chunks SET language=? WHERE meeting_id=? AND chunk_number=?',(self.transcriber.last_language or 'auto',chunk['meeting_id'],chunk['chunk_number']))
            if self.segments.complete(chunk, segments) is False:
                logger.info('transcription.chunk_cancelled', extra={'context': context})
                return
            self.last_error = None
        except Exception as exc:
            if not self.db.all("SELECT id FROM meetings WHERE id=?", (chunk['meeting_id'],)):
                logger.info('transcription.chunk_cancelled', extra={'context': context})
                return
            self.last_error = str(exc)
            logger.exception('transcription.chunk_failed', extra={'context': {**context, 'duration_seconds': round(monotonic()-started, 3)}})
            with self.db.connect() as db:
                db.execute("UPDATE chunks SET status='failed',error=? WHERE meeting_id=? AND chunk_number=?",
                           (str(exc),chunk['meeting_id'],chunk['chunk_number']))
            return
        elapsed=monotonic()-started
        pending=self.db.all("SELECT COUNT(*) AS queued_chunks,COALESCE(SUM(duration),0) AS queued_audio_seconds FROM chunks WHERE meeting_id=? AND status='queued'",(chunk['meeting_id'],))[0]
        emit('audit.transcription_throughput',meeting_id=chunk['meeting_id'],chunk_number=chunk['chunk_number'],
             audio_seconds=chunk['duration'],duration_seconds=round(elapsed,3),
             real_time_factor=round(elapsed/chunk['duration'],4) if chunk['duration'] else None,**pending)
        logger.info('transcription.chunk_completed', extra={'context': {**context, 'duration_seconds': round(elapsed, 3), 'segment_count': len(segments)}})
        meeting = self.db.all('SELECT diarization_status,retain_audio,manual_processing FROM meetings WHERE id=?', (chunk['meeting_id'],))
        if meeting and (meeting[0]['retain_audio'] or meeting[0]['diarization_status'] in ('pending', 'failed')): return
        try: Path(chunk['path']).unlink(missing_ok=True)
        except OSError:
            logger.exception('transcription.audio_cleanup_failed', extra={'context': context})
    @audited('transcription.accurate',lambda self,chunk:{'meeting_id':chunk['meeting_id'],'chunk_number':chunk['chunk_number']})
    def process_accurate(self,chunk):
        try:
            self.check_pause(chunk['meeting_id'])
            chunks=self.db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(chunk['meeting_id'],))
            rows=self.transcriber.transcribe_accurate(chunk,chunks)
            self.check_pause(chunk['meeting_id'])
            saved=self.db.all('SELECT turns_json FROM speaker_chunk_results WHERE meeting_id=? AND chunk_number=?',(chunk['meeting_id'],chunk['chunk_number']))
            if saved:
                source=[dict(chunk_number=chunk['chunk_number'],start_sec=chunk['start_sec']+row[0],end_sec=chunk['start_sec']+row[1],transcript=row[2],words=json.dumps(row[3]) if len(row)>3 and row[3] else None,recognition_uncertain=int(row[4]) if len(row)>4 else 0) for row in rows]
                labeled=label_segments(source,[chunk],json.loads(saved[0]['turns_json']),stable_labels=True)
                rows=[(r['start_sec']-chunk['start_sec'],r['end_sec']-chunk['start_sec'],r['transcript'],None,r['recognition_uncertain'],r['speaker'],r['speaker_uncertain']) for r in labeled]
            self.segments.complete(chunk,rows,accurate=True)
            self.last_error=None
        except ProcessingPaused:raise
        except Exception:
            logger.exception('transcription.accurate_failed',extra={'context':{'meeting_id':chunk['meeting_id'],'chunk_number':chunk['chunk_number']}})
            with self.db.connect() as db:db.execute("UPDATE meetings SET accurate_status='failed',accurate_error='Accurate pass failed. Live transcript and audio are preserved; check cached model and retained audio, then retry.' WHERE id=?",(chunk['meeting_id'],))

    def apply_chunk_labels(self,chunk,turns,connection=None):
        if connection is None:
            with self.db.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                self.apply_chunk_labels(chunk,turns,db)
            return
        db=connection
        if not db.execute('SELECT 1 FROM meetings WHERE id=?',(chunk['meeting_id'],)).fetchone():return
        rows=[dict(r) for r in db.execute('SELECT * FROM segments WHERE meeting_id=? AND chunk_number=? ORDER BY start_sec,id',(chunk['meeting_id'],chunk['chunk_number']))]
        labeled=label_segments(rows,[chunk],turns,stable_labels=True)
        db.execute('DELETE FROM segments WHERE meeting_id=? AND chunk_number=?',(chunk['meeting_id'],chunk['chunk_number']))
        for row in labeled:
            db.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,speaker,recognition_uncertain,speaker_uncertain) VALUES(?,?,?,?,?,?,?,?)',
                (chunk['meeting_id'],chunk['chunk_number'],row['start_sec'],row['end_sec'],row['transcript'],row['speaker'],row.get('recognition_uncertain',0),row.get('speaker_uncertain',0)))

    @audited('diarization.chunk',lambda self,chunk:{'meeting_id':chunk['meeting_id'],'chunk_number':chunk['chunk_number'],'audio_seconds':chunk['duration']})
    def label_chunk(self,chunk):
        from ..diarization.live import match_speakers
        id=chunk['meeting_id']
        try:
            self.check_pause(id)
            self.diarizer.pause_check=lambda:self.check_pause(id)
            self.diarizer.progress_callback=self.report_speaker_progress
            output=self.diarizer.diarize_chunk(chunk)
            self.check_pause(id)
            profiles=self.db.all('SELECT speaker,embedding_json FROM session_speakers WHERE meeting_id=? ORDER BY rowid',(id,))
            mapping,added=match_speakers(profiles,output['candidates'])
            turns=[(chunk['start_sec']+left,chunk['start_sec']+right,mapping.get(speaker)) for left,right,speaker in output['turns']]
            with self.db.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute('SELECT 1 FROM meetings WHERE id=?',(id,)).fetchone():return
                for profile in added:db.execute('INSERT INTO session_speakers VALUES(?,?,?)',(id,profile['speaker'],profile['embedding_json']))
                db.execute('INSERT OR REPLACE INTO speaker_chunk_results VALUES(?,?,?)',(id,chunk['chunk_number'],json.dumps(turns)))
                self.apply_chunk_labels(chunk,turns,db)
                db.execute("UPDATE chunks SET live_speaker_status='done',live_speaker_error=NULL WHERE meeting_id=? AND chunk_number=?",(id,chunk['chunk_number']))
            self.last_error=None
        except ProcessingPaused:raise
        except Exception:
            logger.exception('diarization.chunk_failed',extra={'context':{'meeting_id':id,'chunk_number':chunk['chunk_number']}})
            with self.db.connect() as db:db.execute("UPDATE chunks SET live_speaker_status='failed',live_speaker_error='Speaker labeling failed; speech remains visible without a speaker label.' WHERE meeting_id=? AND chunk_number=?",(id,chunk['chunk_number']))

    @audited('diarization.meeting', lambda self, meeting: {'meeting_id':meeting['id']})
    def label_meeting(self, meeting):
        id = meeting['id']
        if meeting.get('live_speakers'):
            pending=self.db.all("SELECT live_speaker_status FROM chunks WHERE meeting_id=? AND live_speaker_status!='done'",(id,))
            failed=any(r['live_speaker_status']=='failed' for r in pending)
            with self.db.connect() as db:db.execute('UPDATE meetings SET diarization_status=?,diarization_error=? WHERE id=?',
                ('failed' if failed else 'pending' if pending else 'done','Some speaker chunks failed; unidentified speech remains visible. Retry speaker labeling.' if failed else None,id))
            return
        context = {'meeting_id': id}
        logger.info('diarization.meeting_started', extra={'context': context})
        chunks = self.db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number', (id,))
        try:
            self.check_pause(id)
            if hasattr(self.diarizer,'pause_check'):self.diarizer.pause_check=lambda:self.check_pause(id)
            self.diarizer.progress_callback=self.report_speaker_progress
            fingerprint=hashlib.sha256(json.dumps([{k:c[k] for k in ('chunk_number','path','start_sec','duration')} for c in chunks],sort_keys=True).encode()).hexdigest()
            saved=self.db.all('SELECT * FROM diarization_checkpoints WHERE meeting_id=?',(id,))
            emit('audit.speaker_checkpoint', cache_hit=bool(saved and saved[0]['fingerprint']==fingerprint))
            if saved and saved[0]['fingerprint']==fingerprint:
                turns=json.loads(saved[0]['turns_json'])
                logger.info('diarization.resuming_alignment',extra={'context':context})
            else:
                turns = self.diarizer.diarize(chunks) if chunks else []
                with self.db.connect() as db:
                    if not db.execute('SELECT 1 FROM meetings WHERE id=?',(id,)).fetchone():return
                    db.execute('INSERT OR REPLACE INTO diarization_checkpoints VALUES(?,?,?)',(id,fingerprint,json.dumps(turns)))
            self.check_pause(id)
            originals = self.db.all('SELECT * FROM segments WHERE meeting_id=? ORDER BY start_sec,id', (id,))
            labeled = label_segments(originals, chunks, turns)
            with self.db.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute('SELECT 1 FROM meetings WHERE id=?', (id,)).fetchone():
                    logger.info('diarization.meeting_cancelled', extra={'context': context})
                    return
                db.execute('DELETE FROM segments WHERE meeting_id=?', (id,))
                for segment in labeled:
                    db.execute("""INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,speaker,recognition_uncertain)
                        VALUES(?,?,?,?,?,?,?)""", (id,segment['chunk_number'],segment['start_sec'],segment['end_sec'],segment['transcript'],segment['speaker'],segment.get('recognition_uncertain',0)))
                db.execute("UPDATE meetings SET diarization_status='done',diarization_error=NULL WHERE id=?", (id,))
                db.execute('DELETE FROM diarization_checkpoints WHERE meeting_id=?',(id,))
            logger.info('diarization.meeting_completed', extra={'context': {**context, 'segment_count': len(labeled)}})
        except ProcessingPaused:
            emit('audit.processing_paused',meeting_id=id,stage='diarization',resume_boundary='saved_turns_or_restart_inference')
            return
        except Exception as exc:
            if not self.db.all('SELECT 1 FROM meetings WHERE id=?', (id,)):
                logger.info('diarization.meeting_cancelled', extra={'context': context})
                return
            logger.exception('diarization.meeting_failed', extra={'context': context})
            with self.db.connect() as db:
                db.execute("UPDATE meetings SET diarization_status='failed',diarization_error=? WHERE id=?", (str(exc),id))
            return  # Keep transcript and audio for retry.
        retained=self.db.all('SELECT retain_audio FROM meetings WHERE id=?',(id,))
        if retained and retained[0]['retain_audio']:return
        for chunk in chunks:
            try: Path(chunk['path']).unlink(missing_ok=True)
            except OSError: logger.exception('diarization.audio_cleanup_failed', extra={'context': context})

    @audited('models.release')
    def release_models(self):
        loader=getattr(self.transcriber,'loader',None)
        if loader and hasattr(loader,'release'):loader.release()
        if self.diarizer and hasattr(self.diarizer,'pipeline'):self.diarizer.pipeline=None
        import gc
        gc.collect()

    def stop(self):
        self.stopping.set()
        if self.reviewer:self.reviewer.shutdown.set()
        self.thread.join()  # finish current chunk before closing storage
