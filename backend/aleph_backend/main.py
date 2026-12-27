import os
import json
from tempfile import NamedTemporaryFile
import shutil
import logging
from time import monotonic
from uuid import uuid4
from contextlib import asynccontextmanager
from threading import RLock, Event, Thread
from fastapi import FastAPI, HTTPException, Query, Request, BackgroundTasks
from fastapi.responses import JSONResponse, Response
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from .config.logging import configure_logging, runtime_versions, logging_error
from .config.config import Config
from .build_info import BUILD_NUMBER
from .models.settings import Settings, LanguageRequest, ReviewSettings
from .models.meeting import StartRequest, RenameRequest, SpeakerRenameRequest, ReorderRequest, OnlySpeakerRequest, NotesRequest
from .storage.database import Database
from .storage.audio_storage import AudioStorage
from .review.engine import LocalReviewEngine, ReviewProviderError
from .review.cloud import CloudReviewEngine
from .review.service import ReviewService
from .review.batch import BatchReviewService
from pydantic import BaseModel, SecretStr
from typing import Literal

class AudioExportRequest(BaseModel):
    destination: str

class MaterialTermsRequest(BaseModel):
    terms: list[str]

class DecisionRequest(BaseModel):
    decision: Literal["accepted","rejected","pending"]
from .storage.meeting_repo import MeetingRepository, now
from .storage.segment_repo import SegmentRepository
from .audio.capture import Capture
from .audio.devices import input_devices
from .workers.recording_worker import RecordingWorker
from .workers.transcription_worker import TranscriptionWorker
from .transcription.transcriber import Transcriber, transcription_hints
from .diarization.pipeline import LocalDiarizer
from .monitoring.session_status import sidebar_meetings
from .monitoring.health import resource_status
from .monitoring.audit import emit

logger = logging.getLogger(__name__)

def make_review_engine(config):
    provider, model, key = config
    if provider == 'ollama':
        return LocalReviewEngine(model)
    return CloudReviewEngine(provider, model, key)


class Service:
    def __init__(self, config, capture_factory=Capture, transcriber=None, diarizer=None, review_engine=None):
        self.config = config
        config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(config.data_dir, 0o700)
        logger.info('service.initialize', extra={'context': {'versions': runtime_versions(), 'model': config.model, 'language': config.language, 'local_model_only': config.local_model_only, 'data_dir': str(config.data_dir)}})
        self.db = Database(config.database_path)
        self.meetings, self.segments = MeetingRepository(self.db), SegmentRepository(self.db)
        self.settings_path = config.data_dir / 'settings.json'
        saved_settings=json.loads(self.settings_path.read_text()) if self.settings_path.exists() else {}
        saved_settings.setdefault('language', config.language or 'auto')
        saved_settings.setdefault('transcription_engine',config.transcription_engine)
        self.settings=Settings.model_validate(saved_settings)
        from .materials.service import MaterialService
        self.materials=MaterialService(self.db,config.data_dir)
        self.capture_factory, self.active, self.lock = capture_factory, None, RLock()
        self.recording_notice = None
        self.safety_stop = Event()
        self.safety_thread = Thread(target=self.safety_loop, daemon=True, name='aleph-storage-guard')
        self.diarizer = diarizer or LocalDiarizer(config.diarization_model)
        transcriber = transcriber or Transcriber(config,language_provider=self.transcription_language,
            hints_provider=self.hints_for_audio,profile_provider=self.profile_for_audio,context_provider=self.context_for_audio,
            filters_provider=lambda:self.settings.audio_filters.model_dump())
        self.reviewer = ReviewService(self.db,self.segments,review_engine or make_review_engine(self.settings.review_config(config.review_model)),verifier=getattr(transcriber,'verify_audio',None))
        self.batch_reviews=BatchReviewService(self.db,self.reviewer,self.lock)
        self.audio_storage = AudioStorage(self.db,config.data_dir/'audio')
        self.worker = TranscriptionWorker(self.db,self.segments,transcriber,diarizer=self.diarizer,reviewer=self.reviewer)
        self.worker.batch_reviews=self.batch_reviews
        self.reviewer.release = self.worker.release_models
        self.reviewer.context_provider=self.materials.context
    def save_settings(self, settings):
        data = settings.model_dump()
        for field in ('openai_api_key', 'deepseek_api_key'):
            key = getattr(settings, field)
            if key:
                data[field] = key.get_secret_value()
        with NamedTemporaryFile(mode='w', dir=self.settings_path.parent, delete=False) as temporary:
            temporary_path = self.settings_path.with_name(os.path.basename(temporary.name))
            try:
                json.dump(data, temporary)
                temporary.close()
                temporary_path.replace(self.settings_path)
            finally:
                temporary_path.unlink(missing_ok=True)
        self.settings = settings

    def profile_for_audio(self,path):
        from pathlib import Path
        rows=self.db.all('SELECT transcription_model,transcription_language,transcription_engine FROM meetings WHERE id=?',(Path(path).parent.name,)) if path else []
        return rows[0] if rows else {'transcription_model':self.settings.transcription_model,'transcription_language':self.settings.language,'transcription_engine':self.settings.transcription_engine}

    def hints_for_audio(self,path):
        from pathlib import Path
        if path:
            rows=self.db.all('SELECT transcription_prompt FROM meetings WHERE id=?',(Path(path).parent.name,))
            if rows:return rows[0]['transcription_prompt']
        return transcription_hints(self.settings.transcription_topic,self.settings.transcription_vocabulary)

    def context_for_audio(self,path,query=''):
        import re
        from pathlib import Path
        parsed=Path(path) if path else None
        id=parsed.parent.name if parsed else None
        if id and not query:
            number=int(parsed.stem) if parsed.stem.isdigit() else None
            if number is not None:
                query=' '.join(r['transcript'] for r in self.db.all('SELECT transcript FROM segments WHERE meeting_id=? AND chunk_number BETWEEN ? AND ? ORDER BY start_sec',(id,max(0,number-1),number)))
        context=self.materials.context(id,query)
        context['prompt']='; '.join(part for part in (context.get('notes','')[:600],self.hints_for_audio(path),', '.join(context['terms'])) if part)[:1200]
        context['hotwords']=' '.join(context['terms'])[:900]
        return context

    def transcription_language(self):
        language=self.settings.language
        return None if language=='auto' else language

    def start(self, title):
        with self.lock:
            if getattr(self,'restarting',False):raise HTTPException(409,'Backend is restarting; recording will be available after reconnection')
            if self.active: raise HTTPException(409, 'Recording already active')
            if self.db.all("SELECT 1 FROM review_jobs j JOIN meetings m ON m.id=j.meeting_id WHERE j.state IN ('queued','running') AND m.processing_paused=0 LIMIT 1"):
                raise HTTPException(409,'Finish or cancel the review before starting another recording')
            if shutil.disk_usage(self.config.data_dir).free < self.config.disk_reserve_bytes:
                raise HTTPException(507, 'Not enough free disk space to record. Free space or change the data location.')
            meeting = self.meetings.create(title, False, True,
                transcription_hints(self.settings.transcription_topic,self.settings.transcription_vocabulary))
            with self.db.connect() as db:
                db.execute('UPDATE meetings SET accurate_status=?,transcription_model=?,transcription_language=?,retain_audio=?,live_speakers=?,ingestion_cleanup=? WHERE id=?',
                    ('disabled',self.settings.transcription_model,self.settings.language,1,0,int(self.settings.clean_fragments),meeting['id']))
                db.execute("UPDATE meetings SET manual_processing=1,processing_paused=1,diarization_status='disabled' WHERE id=?",(meeting['id'],))
                db.execute('UPDATE meeting_materials SET meeting_id=? WHERE meeting_id IS NULL',(meeting['id'],))
                db.execute("UPDATE material_term_edits SET target=? WHERE target='draft'",(meeting['id'],))
            recorder = RecordingWorker(self.db,self.config.data_dir/'audio',meeting['id'],self.settings.chunk_seconds, compressed=True)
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
            self.recording_notice = None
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
            try:
                self.worker.sleep_guard.sync_power()
                self.check_recording_storage()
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
            self.materials.remove_meeting(id)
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
            db.execute("UPDATE review_jobs SET state=CASE WHEN cancel_requested=1 THEN 'cancelled' ELSE 'queued' END,message='Review interrupted; resuming saved sections',error=NULL WHERE state='running'")
            # Recover old standalone duplicates that were paused while a newer pass completed.
            db.execute("""
                UPDATE processing_queue AS duplicate
                SET state='cancelled', error='A newer matching transcription completed'
                WHERE stage='transcription' AND state IN ('queued','paused') AND prerequisite_id IS NULL
                  AND NOT EXISTS (SELECT 1 FROM processing_queue child WHERE child.prerequisite_id=duplicate.id)
                  AND EXISTS (
                      SELECT 1 FROM processing_queue completed
                      WHERE completed.meeting_id=duplicate.meeting_id AND completed.stage=duplicate.stage
                        AND completed.engine=duplicate.engine AND completed.state='done'
                        AND completed.rowid > duplicate.rowid
                  )
            """)
            service.segments.reconcile_completed_transcriptions(db)
        emit('audit.session', review_model=getattr(service.reviewer.engine, 'model', None), review_provider=service.settings.review_provider, transcription_model=resolved_config.model, language=service.settings.language, versions=runtime_versions(), heartbeat_seconds=10)
        logger.info('service.ready', extra={'context': {'log_file': str(log_path)}})
        service.worker.processing_lock=service.lock
        service.worker.prepare_processing=prepare_processing
        service.worker.start()
        service.safety_thread.start()
        service.materials.start()
        try:
            yield
        finally:
            service.materials.stop()
            service.safety_stop.set()
            service.safety_thread.join()
            try:
                if service.active: service.stop()
            finally:
                service.worker.stop()
                logger.info('service.stopped')
    app = FastAPI(title='Aleph Notes', lifespan=lifespan)
    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path in ('/settings', '/settings/review/test'):
            return JSONResponse(status_code=422, content={
                'detail': 'Check the settings fields and enter the model ID and API key as text.',
            })
        return await request_validation_exception_handler(request, exc)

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
                'detail': 'Internal backend error. See app.log.', 'request_id': request_id})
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
        return dict(status='ok', processing_queue_supported=True, frontend_disconnect_supported=True,
            restart_supported=callable(getattr(app.state,'restart_callback',None)),
            app_managed=os.getenv('ALEPH_APP_LAUNCHED') == '1',
            app_shutdown_supported=callable(getattr(app.state,'restart_callback',None)),
            sleep_prevention=s.worker.sleep_guard.status(), backend_build=BUILD_NUMBER, logging_error=logging_error(), active_meeting_id=s.active[0]['id'] if s.active else None,
            recording_error=(s.active[2].error if s.active else None) or s.recording_notice,
            storage={'free_bytes': shutil.disk_usage(s.config.data_dir).free, 'reserve_bytes': s.config.disk_reserve_bytes},
            chunks=s.db.all('SELECT status,count(*) AS count FROM chunks GROUP BY status'),
            resources=resource_status(), processing= s.worker.memory_status, processing_control=s.worker.control_status(), transcription_worker_alive=s.worker.thread.is_alive(),
            transcription_error=s.worker.last_error, log_file=str(s.config.data_dir/'logs'/'app.log'))
    @app.post('/processing/pause')
    def pause_processing():
        s=service()
        with s.lock,s.db.connect() as db:
            db.execute("""UPDATE meetings SET processing_paused=1 WHERE end_time IS NOT NULL AND
                (accurate_status IN ('pending','failed') OR diarization_status IN ('pending','failed') OR EXISTS(SELECT 1 FROM chunks c WHERE c.meeting_id=meetings.id AND c.status IN ('queued','failed'))
                OR EXISTS(SELECT 1 FROM review_jobs j WHERE j.meeting_id=meetings.id AND j.state IN ('queued','running','paused')))""")
            db.execute("UPDATE processing_queue SET state='paused' WHERE state='queued'")
            db.execute("UPDATE review_batches SET state='paused',message='Paused; completed sessions saved' WHERE state='running'")
            db.execute("UPDATE review_jobs SET state='paused',message='Review paused; saved sections retained' WHERE state='queued' AND meeting_id IN (SELECT id FROM meetings WHERE processing_paused=1)")
        emit('audit.pause_requested')
        return s.worker.control_status()
    @app.post('/backend/restart')
    def restart_backend(background: BackgroundTasks):
        s=service()
        with s.lock:
            if s.active:raise HTTPException(409,'Stop recording before restarting the backend')
            callback=getattr(app.state,'restart_callback',None)
            if not callable(callback):raise HTTPException(503,'Backend restart is unavailable in this host')
            if not getattr(s,'restarting',False):
                s.restarting=True
                s.worker.stopping.set()  # Finish only the in-flight chunk, retaining queued work.
                background.add_task(callback)
                emit('audit.backend_restart_requested')
        return {'status':'restarting'}
    @app.post('/app/shutdown', status_code=202)
    def shutdown_app_backend(background: BackgroundTasks):
        s = service()
        with s.lock:
            callback = getattr(app.state, 'restart_callback', None)
            if not callable(callback) or os.getenv('ALEPH_APP_LAUNCHED') != '1':
                raise HTTPException(409, 'This backend is managed outside the app.')
            if s.active:
                s.stop()
            pause_processing()
            s.worker.stopping.set()
            background.add_task(callback)
        emit('audit.app_shutdown_requested')
        return {'status': 'shutting_down'}

    @app.post('/app/disconnect')
    def disconnect_app():
        # Keep the listener alive while an in-flight model call reaches its saved
        # boundary. A reopened frontend can immediately start a new recording.
        s=service()
        with s.lock:
            if s.active:s.stop()
            pause_processing()
            if os.getenv('ALEPH_APP_LAUNCHED')=='1':
                from .serve import detach_console
                detach_console()
        emit('audit.frontend_disconnected')
        return {'status':'ready','recording_stopped':True}
    @app.post('/processing/resume')
    def resume_processing():
        s=service()
        with s.lock,s.db.connect() as db:
            if db.execute("SELECT 1 FROM processing_queue WHERE state='stopping' LIMIT 1").fetchone():
                raise HTTPException(409,'Wait for processing to stop before resuming the queue')
            db.execute("UPDATE processing_queue SET state='queued' WHERE state='paused'")
            db.execute("UPDATE review_batches SET state='running',message='Resuming Review All' WHERE state='paused'")
            db.execute('UPDATE meetings SET processing_paused=0 WHERE processing_paused=1')
            db.execute("UPDATE review_jobs SET state='queued',cancel_requested=0,message='Resuming saved sections' WHERE state='paused'")
        emit('audit.resume_requested')
        return s.worker.control_status()
    @app.get('/material-history')
    def material_history():
        return service().materials.history()
    @app.post('/materials/{target}/reuse/{digest}')
    def reuse_material(target: str, digest: str):
        s=service()
        with s.lock:
            id=(s.active[0]['id'] if s.active else None) if target=='draft' else target
            if id and not s.meetings.get(id):raise HTTPException(404,'Meeting not found')
            return s.materials.reuse(id,digest)
    @app.post('/materials/{target}/terms')
    def edit_material_terms(target: str, request: MaterialTermsRequest):
        s=service()
        with s.lock:
            id=(s.active[0]['id'] if s.active else None) if target=='draft' else target
            if id and not s.meetings.get(id):raise HTTPException(404,'Meeting not found')
            return s.materials.set_terms(id,request.terms)
    @app.get('/materials/{target}')
    def material_status(target: str):
        id=None if target=='draft' else target
        if id and not service().meetings.get(id):raise HTTPException(404,'Meeting not found')
        return service().materials.overview(id)
    @app.post('/materials/{target}')
    async def upload_material(target: str, request: Request, filename: str=Query(max_length=200)):
        import tempfile
        from pathlib import Path
        from .materials.service import MAX_FILE
        s=service();id=None if target=='draft' else target
        if id and not s.meetings.get(id):raise HTTPException(404,'Meeting not found')
        if Path(filename).suffix.lower() not in ('.pdf','.pptx'):raise HTTPException(422,'Choose a PDF or PPTX file')
        with tempfile.NamedTemporaryFile(dir=s.materials.root,suffix='.upload',delete=False) as stream:
            path=Path(stream.name);size=0
            try:
                async for block in request.stream():
                    size+=len(block)
                    if size>MAX_FILE:raise HTTPException(413,'Lecture files must be at most 40 MB')
                    stream.write(block)
            except BaseException:path.unlink(missing_ok=True);raise
        try:
            with s.lock:
                # A recording can begin while the upload is in flight.
                if target=='draft' and s.active:id=s.active[0]['id']
                if id and not s.meetings.get(id):raise HTTPException(404,'Meeting was deleted during import')
                result=s.materials.add(id,filename,path)
                if id and s.settings.clean_fragments:
                    with s.db.connect() as db:db.execute('UPDATE meetings SET ingestion_cleanup=1 WHERE id=?',(id,))
                return result
        finally:path.unlink(missing_ok=True)
    @app.post('/material/{id}/reextract')
    def reextract_material(id: str):
        service().materials.reextract(id)
        return {'status':'queued'}
    @app.post('/material/{id}/retry')
    def retry_material(id: str):
        service().materials.retry(id)
        return {'status':'queued'}
    @app.delete('/material/{id}')
    def delete_material(id: str):
        service().materials.remove(id)
        return {'status':'removed'}
    @app.get('/devices')
    def devices():
        try: return input_devices()
        except Exception as exc:
            logger.exception('audio.enumerate_failed')
            raise HTTPException(503, str(exc)) from exc
    @app.put('/meetings/order')
    def reorder_meetings(request: ReorderRequest):
        s=service()
        with s.lock:return s.meetings.reorder(request.ids)
    @app.get('/meetings')
    def meetings(): return sidebar_meetings(service())
    @app.get('/meeting/{id}')
    def meeting(id: str, include_fragments: bool=False):
        result=service().meetings.get(id)
        if result is None: raise HTTPException(404, 'Meeting not found')
        from .diarization.live import visible_segments
        rows=service().segments.list(id)
        if result.get('ingestion_cleanup') and not include_fragments:
            from .transcription.fragments import reading_rows
            rows=[r for r in reading_rows(rows) if not r['suppressed_fragment']]
        visible=visible_segments(rows,result['only_speaker'])
        return dict(**result,segments=visible,excluded_segments=len(rows)-len(visible),chunks=service().db.all('SELECT chunk_number,status,error,live_speaker_status,live_speaker_error FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(id,)))
    @app.get('/processing/queue')
    def processing_queue():
        rows = service().db.all("""
            SELECT q.*, m.title, (q.state='running' AND m.processing_paused=1) AS is_paused,
                   parent.stage AS prerequisite_stage
            FROM processing_queue q JOIN meetings m ON q.meeting_id=m.id
            LEFT JOIN processing_queue parent ON parent.id=q.prerequisite_id AND parent.state!='done'
            ORDER BY CASE WHEN q.state IN ('running','stopping') THEN 0
                          WHEN q.state IN ('queued','paused') THEN 1 ELSE 2 END,
                     CASE WHEN q.state IN ('queued','paused') THEN q.position ELSE q.rowid END,
                     q.rowid
        """)
        for row in rows:
            row['is_paused'] = bool(row['is_paused'])
        return rows

    @app.post('/processing/queue/{job_id}/manage')
    def manage_processing_task(job_id: str, action: Literal['pause','resume','top','bottom','delete']):
        s = service()
        with s.lock, s.db.connect() as db:
            job = db.execute('SELECT meeting_id,state FROM processing_queue WHERE id=?', (job_id,)).fetchone()
            if not job:
                raise HTTPException(404, 'Task not found')
            state = job['state']
            waiting = state in ('queued', 'paused')
            if action == 'delete':
                if state in ('running', 'stopping'):
                    raise HTTPException(409, 'Stop this task before deleting it')
                if state == 'done':
                    db.execute('UPDATE processing_queue SET prerequisite_id=NULL WHERE prerequisite_id=?', (job_id,))
                db.execute('DELETE FROM processing_queue WHERE id=?', (job_id,))
            elif action in ('top', 'bottom'):
                if not waiting:
                    raise HTTPException(409, 'Only waiting tasks can move in the queue')
                low, high = db.execute("""
                    SELECT MIN(position), MAX(position) FROM processing_queue
                    WHERE state IN ('queued','paused')
                """).fetchone()
                position = low - 1 if action == 'top' else high + 1
                db.execute('UPDATE processing_queue SET position=? WHERE id=?', (position, job_id))
            elif waiting:
                db.execute('UPDATE processing_queue SET state=? WHERE id=?',
                           ('paused' if action == 'pause' else 'queued', job_id))
            elif state == 'running':
                paused = action == 'pause'
                db.execute('UPDATE meetings SET processing_paused=? WHERE id=?', (int(paused), job['meeting_id']))
                if not paused:
                    db.execute("UPDATE review_jobs SET state='queued' WHERE meeting_id=? AND state='paused'",
                               (job['meeting_id'],))
            else:
                raise HTTPException(409, 'This task cannot be paused or resumed')
        return {'status': 'updated'}

    @app.post('/processing/queue/{job_id}/cancel')
    def cancel_queued_processing(job_id: str):
        with service().db.connect() as db:
            job=db.execute('SELECT state FROM processing_queue WHERE id=?',(job_id,)).fetchone()
            if not job:raise HTTPException(404,'Queue item not found')
            if job['state'] not in ('queued','paused'):raise HTTPException(409,'Only queued operations can be cancelled here; pause running processing instead')
            if db.execute("UPDATE processing_queue SET state='cancelled' WHERE id=? AND state IN ('queued','paused')",(job_id,)).rowcount==0:
                raise HTTPException(409,'This operation has already started; pause running processing instead')
        return {'status':'cancelled'}
    @app.post('/processing/queue/{job_id}/stop',status_code=202)
    def stop_running_processing(job_id: str, pause_queue: bool = True):
        s=service()
        with s.lock,s.db.connect() as db:
            job=db.execute('SELECT meeting_id,stage,state FROM processing_queue WHERE id=?',(job_id,)).fetchone()
            if not job:raise HTTPException(404,'Queue item not found')
            if job['state']=='stopping':return {'status':'stopping'}
            if job['state']!='running':raise HTTPException(409,'This operation is no longer running')
            db.execute("UPDATE processing_queue SET state='stopping' WHERE id=?",(job_id,))
            if pause_queue:
                db.execute("UPDATE processing_queue SET state='paused' WHERE state='queued'")
            db.execute('UPDATE meetings SET processing_requested=0,processing_paused=1 WHERE id=?',(job['meeting_id'],))
            if job['stage']=='review':
                db.execute("""UPDATE review_jobs SET cancel_requested=1,
                    state=CASE WHEN state IN ('queued','paused') THEN 'cancelled' ELSE state END
                    WHERE meeting_id=? AND state IN ('queued','running','paused')""",(job['meeting_id'],))
        emit('audit.processing_stop_requested',meeting_id=job['meeting_id'],stage=job['stage'])
        return {'status':'stopping'}
    @app.post('/meeting/{id}/process',status_code=202)
    def enqueue_processing(id: str, stage: Literal['transcription','accurate','speakers','review','cycle']='transcription'):
        from pathlib import Path
        s=service()
        with s.lock,s.db.connect() as db:
            meeting=db.execute('SELECT * FROM meetings WHERE id=?',(id,)).fetchone()
            if not meeting:raise HTTPException(404,'Meeting not found')
            if not meeting['end_time']:raise HTTPException(409,'Stop this recording before enqueueing it')
            chunks=db.execute('SELECT path FROM chunks WHERE meeting_id=?',(id,)).fetchall()
            if not chunks or any(not Path(c['path']).is_file() for c in chunks):raise HTTPException(409,'Complete retained audio is required; the existing transcript is unchanged')
            stages = ('transcription', 'speakers', 'review') if stage == 'cycle' else (stage,)
            jobs = []
            for step in stages:
                engine = s.settings.transcription_engine if step == 'transcription' else 'cpu'
                if stage != 'cycle':
                    existing = db.execute("""
                        SELECT q.id, q.state FROM processing_queue q
                        WHERE q.meeting_id=? AND q.stage=? AND q.engine=?
                          AND q.state IN ('running','queued','paused')
                          AND q.prerequisite_id IS NULL
                          AND NOT EXISTS (SELECT 1 FROM processing_queue child WHERE child.prerequisite_id=q.id)
                        ORDER BY CASE q.state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, q.position
                    """, (id, step, engine)).fetchone()
                    if existing:
                        return {'id': existing['id'], 'status': existing['state']}
                job = uuid4().hex
                db.execute("""
                    INSERT INTO processing_queue(id,meeting_id,stage,state,created_at,engine,position,prerequisite_id)
                    VALUES(?,?,?,'queued',?,?,(SELECT COALESCE(MAX(position),0)+1 FROM processing_queue),?)
                """, (job, id, step, now(), engine, jobs[-1] if jobs else None))
                jobs.append(job)
        for step in stages:
            emit('audit.processing_enqueued', meeting_id=id, stage=step)
        return {'id': jobs[0], 'status': 'queued', 'ids': jobs} if stage == 'cycle' else {'id': jobs[0], 'status': 'queued'}
    def prepare_processing(id,stage,engine='cpu'):
        import json
        from pathlib import Path
        s=service()
        with s.lock:
            if s.active:raise HTTPException(409,'Stop recording before processing audio')
            if not s.worker.execution_lock.acquire(blocking=False):raise HTTPException(409,'Wait for the current processing operation to finish, then try again')
            try:
                meeting=s.meetings.get(id)
                if not meeting:raise HTTPException(404,'Meeting not found')
                if s.db.all("SELECT 1 FROM meeting_materials WHERE meeting_id=? AND state!='ready'",(id,)):raise HTTPException(409,'Wait for context files to finish extraction, or remove failed sources, before processing')
                chunks=s.db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(id,))
                if not chunks or any(not Path(c['path']).is_file() for c in chunks):raise HTTPException(409,'Complete retained audio is required; the existing transcript is unchanged')
                if stage!='transcription' and any(c['status']!='done' for c in chunks):raise HTTPException(409,'Transcribe all audio before requesting refinement or speaker labels')
                if stage=='accurate' and not hasattr(s.worker.transcriber,'transcribe_accurate'):raise HTTPException(409,'Accurate transcription is unavailable')
                if stage=='review' and not s.reviewer.engine.available():raise HTTPException(503,'Review model unavailable. Check Settings → Review and run Test connection.')
                if stage=='speakers' and meeting['accurate_status']=='failed':raise HTTPException(409,'Retry the failed refinement or transcribe again before identifying speakers')
                if stage=='speakers' and not s.diarizer.available():raise HTTPException(409,'Speaker model is unavailable')
                if s.db.all("SELECT 1 FROM review_jobs WHERE meeting_id=? AND state IN ('running','queued')",(id,)):raise HTTPException(409,'Finish or cancel review before reprocessing')
                snapshot=dict(meeting=meeting,context=s.materials.overview(id),segments=s.segments.list(id),reviews=s.db.all('SELECT * FROM review_jobs WHERE meeting_id=?',(id,)),proposals=s.db.all('SELECT p.* FROM review_proposals p JOIN review_jobs j ON p.review_id=j.id WHERE j.meeting_id=?',(id,)))
                with s.db.connect() as db:
                    db.execute('UPDATE meetings SET transcription_engine=? WHERE id=?',(engine,id))
                    db.execute('INSERT INTO processing_history(meeting_id,created_at,snapshot_json) VALUES(?,?,?)',(id,now(),json.dumps(snapshot,ensure_ascii=False)))
                    db.execute('DELETE FROM review_jobs WHERE meeting_id=?',(id,))
                    db.execute("UPDATE meetings SET manual_processing=1,processing_requested=1,processing_paused=0,retain_audio=1,live_speakers=0,accurate_status=CASE WHEN accurate_status='pending' THEN 'disabled' ELSE accurate_status END,diarization_status=CASE WHEN diarization_status='pending' THEN 'disabled' ELSE diarization_status END WHERE id=?",(id,))
                    if stage=='transcription':
                        db.execute("UPDATE chunks SET status='queued',error=NULL,accurate_done=0,live_speaker_status='disabled',live_speaker_error=NULL WHERE meeting_id=?",(id,))
                        db.execute("UPDATE meetings SET accurate_status='disabled',accurate_error=NULL,diarization_status='disabled',diarization_error=NULL,only_speaker=NULL WHERE id=?",(id,))
                        for table in ('live_transcript_chunks','ingestion_sources','speaker_chunk_results','session_speakers','speaker_names','diarization_checkpoints'):
                            db.execute(f'DELETE FROM {table} WHERE meeting_id=?',(id,))
                    elif stage=='accurate':
                        db.execute('UPDATE chunks SET accurate_done=0 WHERE meeting_id=?',(id,))
                        db.execute("UPDATE meetings SET accurate_status='pending',accurate_error=NULL,diarization_status='disabled',diarization_error=NULL,only_speaker=NULL WHERE id=?",(id,))
                        for table in ('speaker_chunk_results','session_speakers','speaker_names','diarization_checkpoints'):
                            db.execute(f'DELETE FROM {table} WHERE meeting_id=?',(id,))
                    elif stage=='speakers':
                        db.execute('DELETE FROM diarization_checkpoints WHERE meeting_id=?',(id,))
                        db.execute("UPDATE meetings SET diarization_status='pending',diarization_error=NULL WHERE id=?",(id,))
                if stage=='review':s.reviewer.start(id)
                emit('audit.processing_requested',meeting_id=id,stage=stage)
                return {'status':'queued','stage':stage}
            finally:s.worker.execution_lock.release()
    @app.post('/meeting/{id}/accurate/retry')
    def retry_accurate(id: str, model: Literal["hebrew","hebrew_large","multilingual"] | None=None):
        s=service()
        with s.lock,s.db.connect() as db:
            meeting=db.execute('SELECT * FROM meetings WHERE id=?',(id,)).fetchone()
            if not meeting:raise HTTPException(404,'Meeting not found')
            if meeting['accurate_status']!='failed':raise HTTPException(409,'No failed accurate pass to resume')
            if meeting['manual_processing']:
                if model:db.execute('UPDATE meetings SET transcription_model=? WHERE id=?',(model,id))
                db.commit()
                return enqueue_processing(id,'accurate')
            if model and model!=meeting['transcription_model']:
                db.execute('UPDATE chunks SET accurate_done=0 WHERE meeting_id=?',(id,))
                db.execute('UPDATE meetings SET transcription_model=? WHERE id=?',(model,id))
            db.execute("UPDATE meetings SET accurate_status='pending',accurate_error=NULL,processing_paused=0 WHERE id=?",(id,))
        emit('audit.accurate_retry',meeting_id=id)
        return {'status':'queued'}
    @app.post('/meeting/{id}/audio/export')
    def export_audio(id: str, request: AudioExportRequest):
        from pathlib import Path
        from .storage.audio_export import write_session_audio
        s=service()
        with s.lock:
            if not s.meetings.get(id):raise HTTPException(404,'Meeting not found')
            if s.active and s.active[0]['id']==id:raise HTTPException(409,'Stop recording before exporting session audio')
            chunks=s.db.all('SELECT chunk_number,start_sec,duration,path FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(id,))
        destination=Path(request.destination).expanduser()
        if not destination.is_absolute() or destination.suffix.lower()!='.flac':
            raise HTTPException(422,'Choose an absolute destination path with a .flac extension')
        if destination.resolve().is_relative_to(s.config.data_dir.resolve()):
            raise HTTPException(422,'Choose a destination outside the app storage folder to preserve session data')
        try:write_session_audio(chunks,destination)
        except (OSError,ValueError,RuntimeError) as exc:
            logger.exception('audio.export_failed')
            raise HTTPException(409,'Audio export failed: '+str(exc)) from exc
        return {'status':'exported'}
    @app.get('/meeting/{id}/audio-clip')
    def audio_clip(id: str, start: float=Query(ge=0), end: float=Query(gt=0)):
        import io, math
        import soundfile as sf
        from .transcription.accurate import audio_window
        if not math.isfinite(start) or not math.isfinite(end) or not 0<end-start<=45:raise HTTPException(422,'Choose an audio clip of up to 45 seconds')
        chunks=service().db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(id,))
        if not chunks:raise HTTPException(404,'No retained audio for this session')
        end=min(end,max(c['start_sec']+c['duration'] for c in chunks))
        if end<=start:raise HTTPException(404,'No audio in this interval')
        try:audio=audio_window(chunks,start,end)
        except (OSError,ValueError):raise HTTPException(404,'Retained audio is unavailable for this interval')
        output=io.BytesIO();sf.write(output,audio,16000,format='WAV',subtype='PCM_16')
        return Response(output.getvalue(),media_type='audio/wav',headers={'Cache-Control':'no-store'})
    @app.get('/meeting/{id}/live-transcript')
    def live_transcript(id: str, include_fragments: bool=False):
        import json
        meeting=service().meetings.get(id)
        if meeting is None:raise HTTPException(404,'Meeting not found')
        saved=service().db.all('SELECT chunk_number,segments_json FROM live_transcript_chunks WHERE meeting_id=?',(id,))
        captured={row['chunk_number'] for row in saved}
        baseline=[segment for row in saved for segment in json.loads(row['segments_json'])]
        baseline += [row for row in service().segments.list(id) if row['chunk_number'] not in captured]
        names={r['speaker']:r['name'] for r in service().db.all('SELECT speaker,name FROM speaker_names WHERE meeting_id=?',(id,))}
        for row in baseline:row['speaker_name']=names.get(row.get('speaker'))
        if meeting.get('ingestion_cleanup') and not include_fragments:
            from .transcription.fragments import reading_rows
            baseline=[r for r in reading_rows(sorted(baseline,key=lambda r:(r['start_sec'],r['id']))) if not r['suppressed_fragment']]
        from .diarization.live import visible_segments
        return visible_segments(sorted(baseline,key=lambda r:(r['start_sec'],r['id'])),meeting['only_speaker'])
    @app.patch('/meeting/{id}')
    def rename(id: str, request: RenameRequest): return service().rename(id, request.title)
    @app.patch('/meeting/{id}/notes')
    def save_notes(id: str, request: NotesRequest):
        s = service()
        with s.lock:
            return s.meetings.save_notes(id, request.notes)
    @app.patch('/meeting/{id}/only-speaker')
    def only_speaker(id: str, request: OnlySpeakerRequest):
        s=service()
        with s.lock,s.db.connect() as db:
            if not db.execute('SELECT 1 FROM meetings WHERE id=?',(id,)).fetchone():raise HTTPException(404,'Meeting not found')
            if request.speaker and not db.execute('SELECT 1 FROM segments WHERE meeting_id=? AND speaker=? LIMIT 1',(id,request.speaker)).fetchone():raise HTTPException(422,'Choose an identified speaker from this session')
            db.execute('UPDATE meetings SET only_speaker=? WHERE id=?',(request.speaker,id))
        emit('audit.only_speaker',meeting_id=id,enabled=request.speaker is not None)
        return {'speaker':request.speaker}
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
    def settings():
        s = service()
        public = s.settings.model_dump()
        public['review_model'] = s.settings.review_model or s.config.review_model
        return dict(public, database_location=str(s.config.database_path),
                    speaker_model_available=s.diarizer.available(),
                    openai_key_saved=bool(s.settings.openai_api_key),
                    deepseek_key_saved=bool(s.settings.deepseek_api_key))

    @app.get('/settings/review/models')
    def review_models():
        try:
            return LocalReviewEngine().models()
        except ReviewProviderError as exc:
            raise HTTPException(502, str(exc)) from None

    @app.post('/settings/review/test')
    def test_review(request: ReviewSettings):
        s = service()
        try:
            engine = make_review_engine(request.review_config(s.config.review_model, s.settings))
            engine.test()
        except (ReviewProviderError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None
        return {'message': 'The model answered the Hello world test.'}

    @app.patch('/settings/language')
    def change_language(request: LanguageRequest):
        s=service()
        with s.lock:
            s.save_settings(s.settings.model_copy(update={'language': request.language}))
            emit('audit.language_changed',language=request.language,applies_to='next_inference')
        return {'language':request.language}

    @app.put('/settings')
    def update(settings: Settings):
        s = service()
        with s.lock:
            if s.active:
                raise HTTPException(409, 'Stop recording before changing settings')
            settings = settings.model_copy(update={
                field: getattr(s.settings, field) for field in ReviewSettings.model_fields
                if field not in settings.model_fields_set
            })
            for field in ('openai_api_key', 'deepseek_api_key'):
                key = getattr(settings, field)
                if key is not None:
                    setattr(settings, field, SecretStr(key.get_secret_value().strip()))
            review_config = settings.review_config(s.config.review_model)
            if review_config == s.settings.review_config(s.config.review_model):
                s.save_settings(settings)
            else:
                try:
                    engine = make_review_engine(review_config)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from None
                if not s.worker.execution_lock.acquire(blocking=False):
                    raise HTTPException(409, 'Wait for the current processing step to finish before changing the review provider or model.')
                try:
                    s.save_settings(settings)
                    s.reviewer.engine = engine
                finally:
                    s.worker.execution_lock.release()
            logger.info('settings.updated', extra={'context': settings.model_dump()})
        return settings

    @app.get('/reviews/batch')
    def batch_review_status():return service().batch_reviews.status()
    @app.post('/reviews/batch',status_code=202)
    def batch_review_start():
        s=service()
        with s.lock:return s.batch_reviews.start()
    @app.get('/meeting/{id}/review')
    def review_status(id: str):
        meeting=service().meetings.get(id)
        if not meeting:raise HTTPException(404,'Meeting not found')
        result=service().reviewer.status(id)
        only=meeting['only_speaker']
        if result and only:
            from .diarization.live import visible_segments
            visible={r['id'] for r in visible_segments(service().segments.list(id),only)}
            result['proposals']=[p for p in result['proposals'] if p['segment_id'] in visible]
        return result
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
        s=service()
        for meeting in s.db.all("SELECT * FROM meetings WHERE manual_processing=1 AND (diarization_status='failed' OR accurate_status='failed' OR EXISTS(SELECT 1 FROM chunks WHERE meeting_id=meetings.id AND status='failed'))"):
            stage='transcription' if s.db.all("SELECT 1 FROM chunks WHERE meeting_id=? AND status='failed'",(meeting['id'],)) else 'accurate' if meeting['accurate_status']=='failed' else 'speakers'
            enqueue_processing(meeting['id'],stage)
        with service().db.connect() as db:
            db.execute("UPDATE chunks SET status='queued',error=NULL WHERE status='failed' AND meeting_id IN (SELECT id FROM meetings WHERE manual_processing=0)")
            db.execute("UPDATE chunks SET live_speaker_status='pending',live_speaker_error=NULL WHERE live_speaker_status='failed' AND meeting_id IN (SELECT id FROM meetings WHERE manual_processing=0)")
            db.execute("UPDATE meetings SET diarization_status='pending',diarization_error=NULL WHERE diarization_status='failed' AND manual_processing=0")
        logger.info('transcription.retry_requested')
        return {'status':'queued'}
    return app

app = create_app()
