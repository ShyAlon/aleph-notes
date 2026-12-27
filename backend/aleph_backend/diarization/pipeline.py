from ..monitoring.audit import audited, span
"""Optional local-only pyannote adapter. No models are downloaded at runtime."""
from importlib.metadata import version, PackageNotFoundError
import logging
import os
from time import monotonic
import numpy as np
import soundfile as sf
from .progress import SpeakerProgress

logger = logging.getLogger(__name__)

class LocalDiarizer:
    def __init__(self, model_path):
        self.model_path = model_path
        self.pipeline = None
        self.pause_check = None
        self.progress_callback = None

    def installed(self):
        try: version('pyannote.audio')
        except PackageNotFoundError: return False
        return (self.model_path / 'config.yaml').is_file()

    def available(self):
        return self.installed() and (self.model_path / '.aleph-ready.json').is_file()

    @audited('diarization.model_load')
    def load(self):
        if self.pipeline is None:
            if not self.installed():
                raise RuntimeError('Speaker model not installed. See docs/speakers.md.')
            # Set before imports so both Hub access and telemetry are disabled.
            os.environ['HF_HUB_OFFLINE'] = '1'
            os.environ['PYANNOTE_METRICS_ENABLED'] = '0'
            from huggingface_hub import constants
            constants.HF_HUB_OFFLINE = True
            import torch
            threads=max(1,min(8,int(os.getenv('ALEPH_SPEAKER_THREADS','2'))))
            torch.set_num_threads(threads)
            from pyannote.audio import Pipeline
            logger.info('diarization.model_load_started',extra={'context':{'cpu_threads':threads,'device':'cpu'}})
            pipeline = Pipeline.from_pretrained(str(self.model_path))
            if pipeline is None: raise RuntimeError('Could not load local speaker model')
            # The downloaded configuration uses batches of 32. Override after
            # loading so both chunk and whole-meeting inference use less workspace.
            pipeline.segmentation_batch_size = 4
            pipeline.embedding_batch_size = 4
            self.pipeline = pipeline
            logger.info('diarization.model_load_completed',extra={'context':{
                'cpu_threads':threads,'device':'cpu',
                'segmentation_batch_size':pipeline.segmentation_batch_size,
                'embedding_batch_size':pipeline.embedding_batch_size}})
        return self.pipeline

    @audited('diarization.inference')
    def diarize(self, chunks):
        import torch
        pipeline = self.load()
        duration = max(c['start_sec'] + c['duration'] for c in chunks)
        # Mono 16 kHz float32 (~230 MB per hour), using persisted offsets rather
        # than concatenation so a crash gap never shifts transcript timestamps.
        with span('diarization.audio_prepare', audio_seconds=duration, chunk_count=len(chunks)):
            waveform = np.zeros(round(duration * 16000), dtype=np.float32)
            for chunk in chunks:
                if self.pause_check:self.pause_check()
                samples, rate = sf.read(chunk['path'], dtype='float32')
                if rate != 16000 or samples.ndim != 1:
                    raise ValueError('Speaker labeling requires mono 16 kHz chunks')
                offset = round(chunk['start_sec'] * 16000)
                count = min(len(samples), len(waveform)-offset)
                waveform[offset:offset+count] = samples[:count]
        started = monotonic()
        with span('diarization.model_execute', audio_seconds=duration), torch.inference_mode():
            output = pipeline({'waveform': torch.from_numpy(waveform).unsqueeze(0), 'sample_rate': 16000}, hook=SpeakerProgress(check=self.pause_check,callback=self.progress_callback))
        annotation = output.exclusive_speaker_diarization
        turns = [(float(turn.start), float(turn.end), str(speaker)) for turn, speaker in annotation]
        logger.info('diarization.inference_completed', extra={'context': {
            'audio_seconds': duration, 'duration_seconds': round(monotonic()-started, 3),
            'speaker_count': len({speaker for _, _, speaker in turns})}})
        return turns

    @audited('diarization.live_chunk')
    def diarize_chunk(self,chunk):
        """Bounded inference with embeddings; no meeting-sized waveform."""
        import torch
        pipeline=self.load()
        samples,rate=sf.read(chunk['path'],dtype='float32')
        if rate!=16000 or samples.ndim!=1:raise ValueError('Expected mono 16 kHz speaker chunk')
        if len(samples)>121*16000:raise ValueError('Live speaker window exceeds two minutes')
        with torch.inference_mode():
            output=pipeline({'waveform':torch.from_numpy(samples).unsqueeze(0),'sample_rate':16000},
                hook=SpeakerProgress(check=self.pause_check,callback=self.progress_callback))
        regular=list(output.speaker_diarization.itertracks(yield_label=True))
        overlaps=[]
        for index,(turn,_,speaker) in enumerate(regular):
            for other,_,other_speaker in regular[index+1:]:
                left=max(turn.start,other.start);right=min(turn.end,other.end)
                if speaker!=other_speaker and right-left>.1:overlaps.append((left,right))
        turns=[];seconds={}
        for turn,_,speaker in output.exclusive_speaker_diarization.itertracks(yield_label=True):
            ambiguous=any(min(turn.end,right)>max(turn.start,left) for left,right in overlaps)
            turns.append((float(turn.start),float(turn.end),None if ambiguous else str(speaker)))
            if not ambiguous:seconds[str(speaker)]=seconds.get(str(speaker),0)+turn.end-turn.start
        embeddings=output.speaker_embeddings
        labels=output.speaker_diarization.labels()
        candidates=[]
        if embeddings is not None and len(embeddings)==len(labels):
            candidates=[dict(speaker=str(label),embedding=np.asarray(embeddings[index]).tolist(),seconds=seconds.get(str(label),0)) for index,label in enumerate(labels)]
        return dict(turns=turns,candidates=candidates)
