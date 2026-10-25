import logging
from time import monotonic
from threading import Lock
logger = logging.getLogger(__name__)
class ModelLoader:
    def __init__(self, config):
        self.config, self.model, self.lock = config, None, Lock()
    def load(self):
        with self.lock:
            if self.model is None:
                started = monotonic()
                logger.info('model.load_started', extra={'context': {'model': self.config.model, 'device': 'cpu', 'compute_type': 'int8', 'local_files_only': self.config.local_model_only}})
                from faster_whisper import WhisperModel
                self.model = WhisperModel(self.config.model, device="cpu", compute_type="int8",
                    cpu_threads=4, num_workers=1, local_files_only=self.config.local_model_only)
                logger.info('model.load_completed', extra={'context': {'duration_seconds': round(monotonic()-started, 3)}})
            return self.model
    def release(self):
        with self.lock:
            self.model = None
        import gc
        gc.collect()
