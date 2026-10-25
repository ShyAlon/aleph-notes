"""Local diagnostics; never log request bodies, query strings, or transcripts."""
import json
import logging
import os
import platform
import sys
import time
from importlib.metadata import PackageNotFoundError, version
from logging.handlers import RotatingFileHandler

class DiagnosticFormatter(logging.Formatter):
    converter = time.gmtime

    def format(self, record):
        result = dict(time=self.formatTime(record, '%Y-%m-%dT%H:%M:%S') + 'Z',
                      level=record.levelname, logger=record.name, thread=record.threadName,
                      event=record.getMessage())
        result.update(getattr(record, 'context', {}))
        if record.exc_info:
            result['traceback'] = self.formatException(record.exc_info)
        return json.dumps(result, ensure_ascii=False, default=str)


class PrivateRotatingFileHandler(RotatingFileHandler):
    def _open(self):
        fd = os.open(self.baseFilename, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        return os.fdopen(fd, self.mode, encoding=self.encoding, errors=self.errors)


def configure_logging(data_dir):
    folder = data_dir / 'logs'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    path = folder / 'backend.log'
    level = os.getenv('ALEPH_LOG_LEVEL', 'INFO').upper()
    if level not in ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'):
        level = 'INFO'
    logger = logging.getLogger('aleph_backend')
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    # Create privately even when this module is used without the supplied launcher.
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)
    file = PrivateRotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding='utf-8')
    console = logging.StreamHandler(sys.stderr)
    for handler in (file, console):
        handler.setFormatter(DiagnosticFormatter())
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    # Include server startup/shutdown and transport errors, without access logs.
    server = logging.getLogger('uvicorn.error')
    server.handlers = []
    server.propagate = False
    server.setLevel(level)
    for handler in (file, console): server.addHandler(handler)
    return path


def runtime_versions():
    result = dict(python=platform.python_version(), platform=platform.system(), machine=platform.machine())
    for name in ('faster-whisper', 'av', 'ctranslate2', 'sounddevice', 'soundfile', 'fastapi', 'pyannote.audio', 'torch'):
        try: result[name] = version(name)
        except PackageNotFoundError: result[name] = 'not installed'
    return result
