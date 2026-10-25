import logging
from threading import Event, Thread
from pathlib import Path
from time import monotonic
from ..monitoring.health import resource_status
from ..diarization.alignment import label_segments

logger = logging.getLogger(__name__)

class TranscriptionWorker:
    def __init__(self, db, segments, transcriber, monitor=resource_status, diarizer=None, reviewer=None, clock=monotonic):
        self.db, self.segments, self.transcriber, self.monitor = db, segments, transcriber, monitor
        self.reviewer = reviewer
        self.diarizer = diarizer
        self.stopping = Event()
        self.last_error = None
        self.memory_paused = False
        self.clock=clock
        self.released_task=None
        self.memory_wait={}
        self.memory_status={'stage':'idle','paused':False,'reason':None}
        self.thread = Thread(target=self.run, daemon=True, name='aleph-transcription')
    def start(self): self.thread.start()
    def run(self):
        logger.info('transcription.worker_started')
        while not self.stopping.is_set():
            try:
                if self.step():continue
            except Exception as exc:
                self.last_error = str(exc)
                logger.exception('transcription.worker_iteration_failed')
            self.stopping.wait(0.5)
        logger.info('transcription.worker_stopped')

    def step(self):
        chunks=self.db.all("SELECT * FROM chunks WHERE status='queued' ORDER BY rowid LIMIT 1")
        meetings=[];reviews=[]
        if not chunks and self.diarizer:
            meetings=self.db.all("""SELECT * FROM meetings m WHERE m.end_time IS NOT NULL
                AND m.diarization_status='pending'
                AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.meeting_id=m.id AND c.status!='done')
                ORDER BY m.start_time LIMIT 1""")
        if not chunks and not meetings and self.reviewer:
            reviews=self.db.all("SELECT * FROM review_jobs WHERE state='queued' ORDER BY rowid LIMIT 1")
        if not chunks and not meetings and not reviews:
            self.memory_status={'stage':'idle','paused':False,'reason':None}
            self.memory_paused=False
            return False
        stage='transcription' if chunks else 'diarization' if meetings else 'review'
        key=(stage,(chunks or meetings or reviews)[0].get('id',chunks[0]['meeting_id'] if chunks else ''))
        memory=self.monitor()
        # The fallback supports injected legacy test monitors; production always
        # reports psutil.available, which includes reclaimable macOS memory.
        available=memory.get('available_bytes',int((100-memory.get('memory_percent',0))/100*16*1024**3))
        loader=getattr(self.transcriber,'loader',None)
        if chunks:required=384*1024**2 if loader and getattr(loader,'model',None) is not None else 2*1024**3
        elif meetings:
            duration=self.db.all('SELECT MAX(start_sec+duration) AS duration FROM chunks WHERE meeting_id=?',(meetings[0]['id'],))[0]['duration'] or 0
            required=2*1024**3+int(duration*16000*4)
        else:required=self.reviewer.engine.memory_requirement() if hasattr(self.reviewer.engine,'memory_requirement') else 2*1024**3
        paused=available<required
        reason=(f'{stage.capitalize()} waiting for memory: {available/1024**3:.1f} GiB available; approximately {required/1024**3:.1f} GiB additional headroom needed. '
                'Close an unused large model or choose a smaller review model, then retry.') if paused else None
        self.memory_status={'stage':stage,'paused':paused,'reason':reason,'available_bytes':available,'required_bytes':required}
        if paused != self.memory_paused:
            logger.log(logging.WARNING if paused else logging.INFO,'processing.memory_paused' if paused else 'processing.memory_resumed',
                extra={'context':{'stage':stage,'available_bytes':available,'required_bytes':required}})
        self.memory_paused=paused
        if paused:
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
        if chunks:self.process(chunks[0])
        elif meetings:self.label_meeting(meetings[0])
        else:
            self.memory_wait.pop(reviews[0]['id'],None)
            self.reviewer.run_next()
        return True

    def process(self, chunk):
        context = {'meeting_id': chunk['meeting_id'], 'chunk_number': chunk['chunk_number'], 'audio_seconds': chunk['duration']}
        started = monotonic()
        logger.info('transcription.chunk_started', extra={'context': context})
        try:
            meeting = self.db.all('SELECT diarization_status,retain_audio FROM meetings WHERE id=?', (chunk['meeting_id'],))
            transcribe = self.transcriber.transcribe
            if meeting and meeting[0]['diarization_status'] == 'pending':
                transcribe = getattr(self.transcriber, 'transcribe_for_speakers', transcribe)
            segments = transcribe(chunk['path'])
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
        logger.info('transcription.chunk_completed', extra={'context': {**context, 'duration_seconds': round(monotonic()-started, 3), 'segment_count': len(segments)}})
        meeting = self.db.all('SELECT diarization_status,retain_audio FROM meetings WHERE id=?', (chunk['meeting_id'],))
        if meeting and (meeting[0]['retain_audio'] or meeting[0]['diarization_status'] in ('pending', 'failed')): return
        try: Path(chunk['path']).unlink(missing_ok=True)
        except OSError:
            logger.exception('transcription.audio_cleanup_failed', extra={'context': context})
    def label_meeting(self, meeting):
        id = meeting['id']
        context = {'meeting_id': id}
        logger.info('diarization.meeting_started', extra={'context': context})
        chunks = self.db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number', (id,))
        try:
            turns = self.diarizer.diarize(chunks) if chunks else []
            originals = self.db.all('SELECT * FROM segments WHERE meeting_id=? ORDER BY start_sec,id', (id,))
            labeled = label_segments(originals, chunks, turns)
            with self.db.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute('SELECT 1 FROM meetings WHERE id=?', (id,)).fetchone():
                    logger.info('diarization.meeting_cancelled', extra={'context': context})
                    return
                db.execute('DELETE FROM segments WHERE meeting_id=?', (id,))
                for segment in labeled:
                    db.execute("""INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,speaker)
                        VALUES(?,?,?,?,?,?)""", (id,segment['chunk_number'],segment['start_sec'],segment['end_sec'],segment['transcript'],segment['speaker']))
                db.execute("UPDATE meetings SET diarization_status='done',diarization_error=NULL WHERE id=?", (id,))
            logger.info('diarization.meeting_completed', extra={'context': {**context, 'segment_count': len(labeled)}})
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
