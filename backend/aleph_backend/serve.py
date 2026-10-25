import fcntl
import os
import socket
import uvicorn
from .config.config import Config
from .config.logging import configure_logging
import logging

def main():
    os.umask(0o077)
    config = Config()
    configure_logging(config.data_dir)
    config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (config.data_dir / 'backend.lock').open('w') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit('Aleph backend is already running')
        config.socket_path.unlink(missing_ok=True)
        logging.getLogger('aleph_backend.serve').info('socket.bind', extra={'context': {'socket_path': str(config.socket_path)}})
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(config.socket_path))
            os.chmod(config.socket_path, 0o600)
            listener.listen(128)
            try: uvicorn.run('aleph_backend.main:app', fd=listener.fileno(), workers=1, access_log=False, log_config=None)
            finally: config.socket_path.unlink(missing_ok=True)

if __name__ == '__main__':
    try: main()
    except Exception:
        logging.getLogger('aleph_backend.serve').exception('service.fatal_error')
        raise
