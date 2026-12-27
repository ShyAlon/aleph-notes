from ..monitoring.audit import audited, emit
import logging
from queue import Queue, Full, Empty
from threading import Thread
from pathlib import Path
import numpy as np
import soundfile as sf
from ..audio.buffer import AudioBuffer

logger = logging.getLogger(__name__)

class RecordingWorker:
    def __init__(self, db, directory, meeting_id, seconds, compressed=False):
        self.db, self.directory, self.meeting_id = db, directory, meeting_id
        self.compressed = compressed
        self.queue = Queue(maxsize=600)  # bounded to 60 seconds of capture
        self.buffer = AudioBuffer(seconds * 16000)
        self.number, self.offset, self.error = 0, 0., None
        self.thread = Thread(target=self.run, daemon=True, name='aleph-recording')
    def start(self): self.thread.start()
    def receive(self, data):
        try: self.queue.put_nowait(data)
        except Full: self.error = 'Audio queue overflow; recording contains a gap. Stop recording.'
    @audited('recording.encode_write', lambda self, samples: {'meeting_id':self.meeting_id,'chunk_number':self.number,'audio_seconds':len(samples)/16000})
    def write(self, samples):
        if not len(samples): return
        folder = self.directory / self.meeting_id
        folder.mkdir(parents=True, exist_ok=True)
        extension = 'flac' if self.compressed else 'wav'
        path = folder / f'{self.number:06}.{extension}'
        temporary = path.with_suffix(path.suffix + '.part')
        duration = len(samples)/16000
        try:
            # Encode directly: no full-size temporary WAV or second archive copy.
            sf.write(temporary, samples, 16000, subtype='PCM_16', format=extension.upper())
            temporary.replace(path)
            file_bytes = path.stat().st_size
            with self.db.connect() as db:
                live=db.execute('SELECT live_speakers FROM meetings WHERE id=?',(self.meeting_id,)).fetchone()
                db.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,live_speaker_status) VALUES(?,?,?,?,?,?)",
                    (self.meeting_id,self.number,self.offset,duration,str(path),'pending' if live and live['live_speakers'] else 'disabled'))
        except Exception:
            for leftover in (temporary, path):
                try: leftover.unlink(missing_ok=True)
                except OSError: logger.exception('audio.partial_cleanup_failed')
            raise
        emit('audit.recording_queue', meeting_id=self.meeting_id, queue_depth=self.queue.qsize(), chunk_number=self.number, file_bytes=file_bytes, format=extension)
        logger.info('audio.chunk_written', extra={'context': {'meeting_id': self.meeting_id, 'chunk_number': self.number, 'start_sec': self.offset, 'duration_seconds': duration, 'queue_depth': self.queue.qsize(), 'format': extension, 'file_bytes': file_bytes}})
        self.number += 1
        self.offset += duration
    def run(self):
        reported_error = None
        try:
            while True:
                if self.error and self.error != reported_error:
                    logger.warning('audio.capture_warning', extra={'context': {'meeting_id': self.meeting_id, 'warning': self.error}})
                    reported_error = self.error
                try: data = self.queue.get(timeout=0.1)
                except Empty: continue
                if data is None: break
                for chunk in self.buffer.add(data): self.write(chunk)
            self.write(self.buffer.flush())
        except Exception as exc:
            self.error = str(exc)
            logger.exception('audio.writer_failed', extra={'context': {'meeting_id': self.meeting_id, 'chunk_number': self.number}})
    def stop(self):
        while self.thread.is_alive():
            try:
                self.queue.put(None, timeout=0.1)
                break
            except Full: continue
        self.thread.join()
