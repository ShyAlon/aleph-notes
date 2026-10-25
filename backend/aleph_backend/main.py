import os
import shutil
import logging
from time import monotonic
from uuid import uuid4
from contextlib import asynccontextmanager
from threading import RLock, Event, Thread
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from .config.logging import configure_logging, runtime_versions
from .config.config import Config
from .models.settings import Settings
from .models.meeting import StartRequest, RenameRequest, SpeakerRenameRequest
from .storage.database import Database
from .storage.audio_storage import AudioStorage
from .review.engine import LocalReviewEngine
from .review.service import ReviewService
from pydantic import BaseModel
from typing import Literal

class DecisionRequest(BaseModel):
    decision: Literal["accepted","rejected","pending"]
from .storage.meeting_repo import MeetingRepository, now
from .storage.segment_repo import SegmentRepository
from .audio.capture import Capture
from .audio.devices import input_devices
from .workers.recording_worker import RecordingWorker
from .workers.transcription_worker import TranscriptionWorker
from .transcription.transcriber import Transcriber
from .diarization.pipeline import LocalDiarizer
from .monitoring.health import resource_status

logger = logging.getLogger(__name__)

class Service:
    def __init__(self, config, capture_factory=Capture, transcriber=None, diarizer=None, review_engine=None):
        self.config = config
        config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(config.data_dir, 0o700)
        logger.info('service.initialize', extra={'context': {'versions': runtime_versions(), 'model': config.model, 'language': config.language, 'local_model_only': config.local_model_only, 'data_dir': str(config.data_dir)}})
        self.db = Database(config.database_path)
        self.meetings, self.segments = MeetingRepository(self.db), SegmentRepository(self.db)
        self.settings_path = config.data_dir / 'settings.json'
        self.settings = Settings.model_validate_json(self.settings_path.read_text()) if self.settings_path.exists() else Settings()
        self.capture_factory, self.active, self.lock = capture_factory, None, RLock()
        self.recording_notice = None
        self.safety_stop = Event()
        self.safety_thread = Thread(target=self.safety_loop, daemon=True, name='aleph-storage-guard')
        self.diarizer = diarizer or LocalDiarizer(config.diarization_model)
        transcriber = transcriber or Transcriber(config)
        self.reviewer = ReviewService(self.db,self.segments,review_engine or LocalReviewEngine(config.review_model),verifier=getattr(transcriber,'verify_audio',None))
        self.audio_storage = AudioStorage(self.db,config.data_dir/'audio')
        self.worker = TranscriptionWorker(self.db,self.segments,transcriber,diarizer=self.diarizer,reviewer=self.reviewer)
        self.reviewer.release = self.worker.release_models
    def start(self, title):
        with self.lock:
            if self.active: raise HTTPException(409, 'Recording already active')
            if self.db.all("SELECT 1 FROM review_jobs WHERE state IN ('queued','running') LIMIT 1"):
                raise HTTPException(409,'Finish or cancel the review before starting another recording')
            speaker_labels = self.settings.speaker_labels and self.diarizer.available()
            if shutil.disk_usage(self.config.data_dir).free < self.config.disk_reserve_bytes:
                raise HTTPException(507, 'Not enough free disk space to record. Free space or change the data location.')
            meeting = self.meetings.create(title, speaker_labels, self.settings.retain_audio_for_debug)
            recorder = RecordingWorker(self.db,self.config.data_dir/'audio',meeting['id'],self.settings.chunk_seconds, compressed=speaker_labels or self.settings.retain_audio_for_debug)
            capture = None
            try:
                capture = self.capture_factory(self.settings.input_device,recorder.receive,lambda error: setattr(recorder,'error',error))
                recorder.start()
                capture.start()
            except Exception as exc:
                logger.exception('recording.start_failed', extra={'context': {'meeting_id': meeting['id'], 'input_device': self.settings.input_device}})
                if capture:
                    try: capture.stop()
                    except Exception: logger.exception('recording.capture_cleanup_failed')
                if recorder.thread.is_alive(): recorder.stop()
                self.meetings.end(meeting['id'])
                raise HTTPException(503, f'Audio capture failed: {exc}') from exc
            logger.info('recording.started', extra={'context': {'meeting_id': meeting['id'], 'input_device': self.settings.input_device, 'chunk_seconds': self.settings.chunk_seconds}})
            self.recording_notice = ('Speaker model unavailable: recording a transcript without speaker labels. Complete speaker setup to enable them.'
                                     if self.settings.speaker_labels and not speaker_labels else None)
            if self.recording_notice:
                logger.warning('diarization.unavailable_fallback', extra={'context': {'meeting_id': meeting['id']}})
            self.active = (meeting,capture,recorder)
            return meeting
    def stop(self):
        with self.lock:
            if not self.active: raise HTTPException(409, 'No active recording')
            meeting,capture,recorder = self.active
            try: capture.stop()
            except Exception:
                logger.exception('recording.stop_failed', extra={'context': {'meeting_id': meeting['id']}})
                raise
            finally:
                recorder.stop()
                self.meetings.end(meeting['id'])
                self.active = None
            logger.info('recording.stopped', extra={'context': {'meeting_id': meeting['id'], 'chunks_written': recorder.number, 'duration_seconds': recorder.offset, 'recording_error': recorder.error}})
            return self.meetings.get(meeting['id'])

    def check_recording_storage(self):
        with self.lock:
            if not self.active: return
            recorder = self.active[2]
            reason = None
            if shutil.disk_usage(self.config.data_dir).free < self.config.disk_reserve_bytes:
                reason = 'Recording stopped automatically: low disk space. Existing saved audio and transcripts are retained.'
            elif not recorder.thread.is_alive():
                reason = 'Recording stopped automatically: audio writer failed. The last buffered audio may be missing. ' + (recorder.error or '')
            if reason:
                self.recording_notice = reason
                logger.warning('recording.automatic_stop', extra={'context': {'meeting_id': self.active[0]['id'], 'reason': reason}})
                self.stop()  # Stop capture, then flush the partial chunk using the reserve.

    def safety_loop(self):
        while not self.safety_stop.wait(0.5):
            try: self.check_recording_storage()
            except Exception: logger.exception('recording.storage_guard_failed')

    def rename(self, id, title):
        with self.lock:
            if self.meetings.get(id) is None: raise HTTPException(404, 'Meeting not found')
            result = self.meetings.rename(id, title)
            logger.info('meeting.renamed', extra={'context': {'meeting_id': id}})
            return result

    def delete(self, id):
        with self.lock:
            if self.meetings.get(id) is None: raise HTTPException(404, 'Meeting not found')
            if self.active and self.active[0]['id'] == id:
                raise HTTPException(409, 'Stop recording before deleting this meeting')
            # Only remove this meeting's managed audio folder, never stored arbitrary paths.
            folder = self.config.data_dir / 'audio' / id
            try:
                if folder.exists(): shutil.rmtree(folder)
            except OSError as exc:
                logger.exception('meeting.audio_delete_failed', extra={'context': {'meeting_id': id}})
                raise HTTPException(503, 'Could not remove meeting audio; see backend.log and retry') from exc
            self.meetings.delete(id)
            logger.info('meeting.deleted', extra={'context': {'meeting_id': id}})

def create_app(config=None, capture_factory=Capture, transcriber=None, diarizer=None, review_engine=None):
    @asynccontextmanager
    async def lifespan(app):
        resolved_config = config or Config()
        log_path = configure_logging(resolved_config.data_dir)
        try:
            service = Service(resolved_config,capture_factory,transcriber,diarizer,review_engine)
        except Exception:
            logger.exception('service.startup_failed')
            raise
        app.state.service = service
        # A crashed recording cannot resume; queued chunks remain recoverable.
        with service.db.connect() as db:
            db.execute("UPDATE meetings SET end_time=? WHERE end_time IS NULL", (now(),))
            db.execute("UPDATE review_jobs SET state='failed',message='Review interrupted; retry manually',error='The backend stopped during review' WHERE state='running'")
        logger.info('service.ready', extra={'context': {'log_file': str(log_path)}})
        service.worker.start()
        service.safety_thread.start()
        try:
            yield
        finally:
            service.safety_stop.set()
            service.safety_thread.join()
            try:
                if service.active: service.stop()
            finally:
                service.worker.stop()
                logger.info('service.stopped')
    app = FastAPI(title='Aleph Notes', lifespan=lifespan)
    @app.middleware('http')
    async def diagnostics(request, call_next):
        request_id = uuid4().hex[:12]
        request.state.request_id = request_id
        started = monotonic()
        # Templates exclude user data in URLs; never log the search query/body.
        context = {'request_id': request_id, 'method': request.method}
        try:
            response = await call_next(request)
        except Exception:
            route = request.scope.get('route')
            context['route'] = getattr(route, 'path', '<unmatched>')
            logger.exception('api.unhandled_error', extra={'context': context})
            response = JSONResponse(status_code=500, content={
                'detail': 'Internal backend error. See backend.log.', 'request_id': request_id})
        route = request.scope.get('route')
        context.update(route=getattr(route, 'path', '<unmatched>'), status=response.status_code,
                       duration_ms=round((monotonic()-started)*1000, 1))
        level = logging.ERROR if response.status_code >= 500 else logging.WARNING if response.status_code >= 400 else logging.DEBUG if request.method == 'GET' else logging.INFO
        logger.log(level, 'api.request', extra={'context': context})
        response.headers['X-Request-ID'] = request_id
        return response

    def service(): return app.state.service
    @app.get('/health')
    def health():
        s=service()
        return dict(status='ok', active_meeting_id=s.active[0]['id'] if s.active else None,
            recording_error=(s.active[2].error if s.active else None) or s.recording_notice,
            storage={'free_bytes': shutil.disk_usage(s.config.data_dir).free, 'reserve_bytes': s.config.disk_reserve_bytes},
            chunks=s.db.all('SELECT status,count(*) AS count FROM chunks GROUP BY status'),
            resources=resource_status(), processing= s.worker.memory_status, transcription_worker_alive=s.worker.thread.is_alive(),
            transcription_error=s.worker.last_error, log_file=str(s.config.data_dir/'logs'/'backend.log'))
    @app.get('/devices')
    def devices():
        try: return input_devices()
        except Exception as exc:
            logger.exception('audio.enumerate_failed')
            raise HTTPException(503, str(exc)) from exc
    @app.get('/meetings')
    def meetings(): return service().meetings.list()
    @app.get('/meeting/{id}')
    def meeting(id: str):
        result=service().meetings.get(id)
        if result is None: raise HTTPException(404, 'Meeting not found')
        return dict(**result,segments=service().segments.list(id),chunks=service().db.all('SELECT chunk_number,status,error FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(id,)))
    @app.patch('/meeting/{id}')
    def rename(id: str, request: RenameRequest): return service().rename(id, request.title)
    @app.patch('/meeting/{id}/speaker')
    def rename_speaker(id: str, request: SpeakerRenameRequest):
        s=service()
        with s.lock,s.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM meetings WHERE id=?',(id,)).fetchone():raise HTTPException(404,'Meeting not found')
            if not db.execute('SELECT 1 FROM segments WHERE meeting_id=? AND speaker=? LIMIT 1',(id,request.speaker)).fetchone():
                raise HTTPException(404,'Speaker not found in this meeting')
            if request.name==request.speaker:
                db.execute('DELETE FROM speaker_names WHERE meeting_id=? AND speaker=?',(id,request.speaker))
            else:
                db.execute('INSERT INTO speaker_names(meeting_id,speaker,name) VALUES(?,?,?) ON CONFLICT(meeting_id,speaker) DO UPDATE SET name=excluded.name',(id,request.speaker,request.name))
        logger.info('speaker.renamed',extra={'context':{'meeting_id':id}})
        return {'status':'ok'}
    @app.delete('/meeting/{id}', status_code=204)
    def delete(id: str):
        service().delete(id)
        return Response(status_code=204)
    @app.get('/search')
    def search(q: str = Query(min_length=1,max_length=500)): return service().segments.search(q)
    @app.post('/start', status_code=201)
    def start(request: StartRequest): return service().start(request.title)
    @app.post('/stop')
    def stop(): return service().stop()
    @app.get('/settings')
    def settings(): return dict(**service().settings.model_dump(),database_location=str(service().config.database_path), speaker_model_available=service().diarizer.available(),review_model=service().config.review_model)
    @app.put('/settings')
    def update(settings: Settings):
        s=service()
        with s.lock:
            if s.active: raise HTTPException(409,'Stop recording before changing settings')
            temporary=s.settings_path.with_suffix('.tmp')
            temporary.write_text(settings.model_dump_json())
            temporary.replace(s.settings_path)
            s.settings=settings
            logger.info('settings.updated', extra={'context': settings.model_dump()})
        return settings
    @app.get('/meeting/{id}/review')
    def review_status(id: str):
        if not service().meetings.get(id):raise HTTPException(404,'Meeting not found')
        return service().reviewer.status(id)
    @app.post('/meeting/{id}/review',status_code=202)
    def review_start(id: str):
        s=service()
        with s.lock:
            if s.active:raise HTTPException(409,'Stop recording before starting review')
            return s.reviewer.start(id)
    @app.post('/meeting/{id}/review/cancel')
    def review_cancel(id: str):
        with service().db.connect() as db:
            cursor=db.execute("UPDATE review_jobs SET cancel_requested=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,message=CASE WHEN state='queued' THEN 'Review cancelled' ELSE 'Cancellation requested; finishing the current section' END WHERE meeting_id=? AND state IN ('queued','running')",(id,))
            if not cursor.rowcount:raise HTTPException(409,'No running review to cancel')
        return {'status':'cancelling'}
    @app.post('/meeting/{id}/review/accept-all')
    def review_accept_all(id: str):return service().reviewer.accept_all(id)
    @app.patch('/meeting/{id}/review/{proposal_id}')
    def review_decide(id: str,proposal_id: int,request: DecisionRequest):return service().reviewer.decide(id,proposal_id,request.decision)
    @app.get('/audio/storage')
    def audio_storage():return service().audio_storage.summary()
    @app.post('/audio/cleanup')
    def audio_cleanup():
        with service().lock:return service().audio_storage.clean()
    @app.post('/meeting/{id}/audio/cleanup')
    def meeting_audio_cleanup(id: str):
        with service().lock:return service().audio_storage.clean(id)
    @app.post('/retry')
    def retry():
        with service().db.connect() as db:
            db.execute("UPDATE chunks SET status='queued',error=NULL WHERE status='failed'")
            db.execute("UPDATE meetings SET diarization_status='pending',diarization_error=NULL WHERE diarization_status='failed'")
        logger.info('transcription.retry_requested')
        return {'status':'queued'}
    return app

app = create_app()
