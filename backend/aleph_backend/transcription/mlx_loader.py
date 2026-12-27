"""Optional Apple GPU recognition. Model downloads belong to setup, never inference."""
import gc
import platform
import sys
from pathlib import Path
from types import SimpleNamespace
from .model_loader import ModelLoader
from ..monitoring.audit import emit,audited
from time import monotonic
import importlib

MLX_MODELS={
    'hebrew_large':'mlx-community/ivrit-ai-whisper-large-v3-mlx',
    'hebrew':'mlx-community/ivrit-ai-whisper-large-v3-turbo-mlx',
    'multilingual':'mlx-community/whisper-large-v3-turbo',
}


def model_for(profile,language):
    return MLX_MODELS.get(profile.get('transcription_model','hebrew_large'),MLX_MODELS['multilingual']) if language=='he' else MLX_MODELS['multilingual']


def cached_model(repo):
    from huggingface_hub import snapshot_download
    try:
        path=Path(snapshot_download(repo,local_files_only=True,allow_patterns=['config.json','weights.safetensors','weights.npz']))
        if not (path/'config.json').is_file() or not any((path/name).is_file() for name in ('weights.safetensors','weights.npz')):
            raise FileNotFoundError()
        return str(path)
    except (OSError,ValueError) as error:
        choice=next((name for name,id in MLX_MODELS.items() if id==repo),'multilingual')
        raise RuntimeError(f'MLX model is not cached. Run .venv/bin/python scripts/setup-mlx.py --model {choice}, then retry the queued operation.') from error


class MLXWhisperAdapter:
    def __init__(self,path):self.path=path
    def transcribe(self,audio,*,language=None,beam_size=1,vad_filter=True,word_timestamps=False,initial_prompt=None,hotwords=None,condition_on_previous_text=False):
        if beam_size!=1:raise ValueError('MLX beam search is unsupported; use the CPU engine for refinement')
        import mlx_whisper
        import numpy as np
        from faster_whisper.audio import decode_audio
        from faster_whisper.vad import get_speech_timestamps,collect_chunks
        from faster_whisper.transcribe import restore_speech_timestamps
        samples=decode_audio(audio,sampling_rate=16000) if isinstance(audio,(str,Path)) else np.asarray(audio,dtype=np.float32)
        speech=get_speech_timestamps(samples) if vad_filter else None
        if speech is not None:
            if not speech:return iter(()),SimpleNamespace(language=language)
            pieces,_=collect_chunks(samples,speech)
            samples=np.concatenate(pieces)
        prompt='; '.join(dict.fromkeys(part for part in (hotwords,initial_prompt) if part))[:1200] or None
        result=mlx_whisper.transcribe(samples,path_or_hf_repo=self.path,language=language,word_timestamps=word_timestamps,
            initial_prompt=prompt,condition_on_previous_text=condition_on_previous_text,temperature=0.0,verbose=None)
        rows=[SimpleNamespace(start=float(row['start']),end=float(row['end']),text=row['text'],
            avg_logprob=row.get('avg_logprob',0),no_speech_prob=row.get('no_speech_prob',0),
            words=[SimpleNamespace(**{key:word[key] for key in ('start','end','word','probability') if key in word}) for word in row.get('words',[])])
            for row in result['segments']]
        if speech is not None:rows=list(restore_speech_timestamps(rows,speech,16000))
        import mlx.core as mx
        emit('audit.mlx_usage',device='gpu',active_bytes=mx.get_active_memory(),peak_bytes=mx.get_peak_memory())
        return iter(rows),SimpleNamespace(language=result.get('language',language))


class MLXModelLoader(ModelLoader):
    engine='mlx'
    @audited('transcription.model_load')
    def load(self):
        with self.lock:
            if self.model is None:
                if sys.platform!='darwin' or platform.machine()!='arm64':raise RuntimeError('MLX requires an Apple Silicon Mac; choose the CPU engine')
                path=cached_model(self.config.model)
                try:import mlx.core as mx
                except ImportError as error:raise RuntimeError('Install MLX with .venv/bin/python -m pip install -e "./backend[mlx]"') from error
                if not mx.metal.is_available():raise RuntimeError('Apple GPU is unavailable; choose the CPU engine')
                started=monotonic()
                emit('model.load_started',engine='mlx',device='gpu',compute_type='float16',model=self.config.model)
                module=importlib.import_module('mlx_whisper.transcribe')
                module.ModelHolder.get_model(path,mx.float16)
                self.model=MLXWhisperAdapter(path)
                emit('model.load_completed',engine='mlx',device='gpu',duration_seconds=round(monotonic()-started,3))
            return self.model
    def release(self):
        with self.lock:
            self.model=None
            module=sys.modules.get('mlx_whisper.transcribe')
            if module:
                module.ModelHolder.model=None
                module.ModelHolder.model_path=None
            gc.collect()
            mx=sys.modules.get('mlx.core')
            if mx:
                mx.synchronize()
                mx.clear_cache()
