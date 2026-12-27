import sys
from types import SimpleNamespace

import pytest
from huggingface_hub.errors import LocalEntryNotFoundError

from aleph_backend.config.config import Config
from aleph_backend.transcription.model_loader import MissingSpeechModelError, ModelLoader


def test_missing_offline_model_has_actionable_error_and_never_enables_downloads(monkeypatch):
    calls = []
    def whisper(model, **options):
        calls.append((model, options))
        raise LocalEntryNotFoundError('no snapshot')
    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=whisper))
    loader = ModelLoader(Config(model='ivrit-ai/whisper-large-v3-ct2', local_model_only=True))
    with pytest.raises(MissingSpeechModelError, match='not downloaded on this Mac') as error:
        loader.load()
    assert 'ivrit-ai/whisper-large-v3-ct2' in str(error.value)
    assert 'saved recording is preserved' in str(error.value)
    assert len(calls) == 1 and calls[0][1]['local_files_only'] is True
    assert loader.model is None


def test_downloading_failure_and_other_load_errors_keep_their_original_cause(monkeypatch):
    original = LocalEntryNotFoundError('download failed')
    def whisper(*args, **kwargs):
        raise original
    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=whisper))
    with pytest.raises(LocalEntryNotFoundError) as error:
        ModelLoader(Config(local_model_only=False)).load()
    assert error.value is original
    original = RuntimeError('invalid model weights')
    with pytest.raises(RuntimeError, match='invalid model weights'):
        ModelLoader(Config(local_model_only=True)).load()


def test_successful_retry_reuses_loaded_model(monkeypatch):
    calls = []
    model = object()
    def whisper(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise LocalEntryNotFoundError('not installed yet')
        return model
    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=whisper))
    loader = ModelLoader(Config(local_model_only=True))
    with pytest.raises(MissingSpeechModelError):
        loader.load()
    assert loader.load() is model
    assert loader.load() is model
    assert len(calls) == 2
