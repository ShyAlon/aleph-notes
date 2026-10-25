"""Optional local-only pyannote adapter. No models are downloaded at runtime."""
from importlib.metadata import version, PackageNotFoundError
import logging
import os
from time import monotonic
import numpy as np
import soundfile as sf

logger = logging.getLogger(__name__)

class LocalDiarizer:
    def __init__(self, model_path):
        self.model_path = model_path
        self.pipeline = None

    def installed(self):
        try: version('pyannote.audio')
        except PackageNotFoundError: return False
        return (self.model_path / 'config.yaml').is_file()

    def available(self):
        return self.installed() and (self.model_path / '.aleph-ready.json').is_file()

    def load(self):
        if self.pipeline is None:
            if not self.installed():
                raise RuntimeError('Speaker model not installed. See docs/speakers.md.')
            # Set before imports so both Hub access and telemetry are disabled.
            os.environ['HF_HUB_OFFLINE'] = '1'
            os.environ['PYANNOTE_METRICS_ENABLED'] = '0'
            from huggingface_hub import constants
            constants.HF_HUB_OFFLINE = True
            from pyannote.audio import Pipeline
            logger.info('diarization.model_load_started')
            self.pipeline = Pipeline.from_pretrained(str(self.model_path))
            if self.pipeline is None: raise RuntimeError('Could not load local speaker model')
            logger.info('diarization.model_load_completed')
        return self.pipeline

    def diarize(self, chunks):
        import torch
        pipeline = self.load()
        duration = max(c['start_sec'] + c['duration'] for c in chunks)
        # Mono 16 kHz float32 (~230 MB per hour), using persisted offsets rather
        # than concatenation so a crash gap never shifts transcript timestamps.
        waveform = np.zeros(round(duration * 16000), dtype=np.float32)
        for chunk in chunks:
            samples, rate = sf.read(chunk['path'], dtype='float32')
            if rate != 16000 or samples.ndim != 1:
                raise ValueError('Speaker labeling requires mono 16 kHz chunks')
            offset = round(chunk['start_sec'] * 16000)
            count = min(len(samples), len(waveform)-offset)
            waveform[offset:offset+count] = samples[:count]
        started = monotonic()
        with torch.inference_mode():
            output = pipeline({'waveform': torch.from_numpy(waveform).unsqueeze(0), 'sample_rate': 16000})
        annotation = output.exclusive_speaker_diarization
        turns = [(float(turn.start), float(turn.end), str(speaker)) for turn, speaker in annotation]
        logger.info('diarization.inference_completed', extra={'context': {
            'audio_seconds': duration, 'duration_seconds': round(monotonic()-started, 3),
            'speaker_count': len({speaker for _, _, speaker in turns})}})
        return turns
