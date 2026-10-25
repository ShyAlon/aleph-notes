import pytest


@pytest.fixture(autouse=True)
def isolate_speaker_model(tmp_path, monkeypatch):
    # Tests must not pick up real model weights from the developer's home folder.
    monkeypatch.setenv('ALEPH_DIARIZATION_MODEL', str(tmp_path/'speaker-model'))


@pytest.fixture(autouse=True)
def deterministic_system_memory(monkeypatch):
    # Worker flow tests must not depend on other apps using RAM on the host.
    # Memory-pressure behavior has dedicated tests with injected monitors.
    from types import SimpleNamespace
    import psutil
    monkeypatch.setattr(psutil,'virtual_memory',lambda:SimpleNamespace(percent=10,available=12*1024**3,total=16*1024**3))
