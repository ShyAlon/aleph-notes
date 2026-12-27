from ..monitoring.audit import audited
import logging
from time import monotonic
from threading import Lock
logger = logging.getLogger(__name__)


class MissingSpeechModelError(RuntimeError):
    """Selected local weights are unavailable; retrying inference cannot repair them."""


class ModelLoader:
    engine="cpu"
    def __init__(self, config):
        self.config, self.model, self.lock = config, None, Lock()
    @audited('transcription.model_load')
    def load(self):
        with self.lock:
            if self.model is None:
                started = monotonic()
                logger.info('model.load_started', extra={'context': {'model': self.config.model, 'device': 'cpu', 'compute_type': 'int8', 'local_files_only': self.config.local_model_only, 'cpu_threads':self.config.transcription_threads}})
                from faster_whisper import WhisperModel
                from huggingface_hub.errors import LocalEntryNotFoundError
                try:
                    self.model = WhisperModel(self.config.model, device="cpu", compute_type="int8",
                        cpu_threads=self.config.transcription_threads, num_workers=1, local_files_only=self.config.local_model_only)
                except LocalEntryNotFoundError as exc:
                    if not self.config.local_model_only:
                        raise
                    raise MissingSpeechModelError(
                        f'The selected speech model ({self.config.model}) is not downloaded on this Mac. '
                        'Install the model before retrying transcription. Your saved recording is preserved.'
                    ) from exc
                logger.info('model.load_completed', extra={'context': {'duration_seconds': round(monotonic()-started, 3)}})
            return self.model
    def release(self):
        with self.lock:
            self.model = None
        import gc
        gc.collect()
