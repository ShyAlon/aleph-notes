import os
from dataclasses import dataclass, field
from pathlib import Path

@dataclass
class Config:
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("ALEPH_DATA_DIR", "~/Library/Application Support/AlephNotes")).expanduser())
    model: str = field(default_factory=lambda: os.getenv("ALEPH_MODEL", "large-v3-turbo"))
    language: str | None = field(default_factory=lambda: os.getenv("ALEPH_LANGUAGE", "he") or None)
    local_model_only: bool = field(default_factory=lambda: os.getenv("ALEPH_LOCAL_MODEL_ONLY", "true").lower() != "false")
    diarization_model: Path = field(default_factory=lambda: Path(os.getenv("ALEPH_DIARIZATION_MODEL", "~/Library/Application Support/AlephNotes/models/speaker-diarization-community-1")).expanduser())
    disk_reserve_bytes: int = field(default_factory=lambda: max(64, int(os.getenv("ALEPH_DISK_RESERVE_MB", "512"))) * 1024 * 1024)
    review_model: str = field(default_factory=lambda: os.getenv('ALEPH_REVIEW_MODEL','gemma3:4b'))
    transcription_threads: int = field(default_factory=lambda:max(1,min(8,int(os.getenv('ALEPH_TRANSCRIPTION_THREADS','4')))))
    transcription_engine: str = field(default_factory=lambda: os.getenv("ALEPH_TRANSCRIPTION_ENGINE", "cpu"))
    @property
    def socket_path(self): return self.data_dir / "backend.sock"
    @property
    def database_path(self): return self.data_dir / "notes.sqlite3"
