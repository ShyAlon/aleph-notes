import fcntl
import os
import socket
import signal
from contextlib import contextmanager
import uvicorn
from .config.config import Config
from .config.logging import configure_logging
import logging

class GracefulServer(uvicorn.Server):
    def handle_exit(self, sig, frame):
        if sig==signal.SIGTERM and os.getenv('ALEPH_APP_LAUNCHED')=='1':
            # The GUI may exit before a long inference finishes. Keep rotating file
            # logs, but detach console pipes before their reader disappears.
            detach_console()
        previous_interrupt=getattr(self,'_interrupt_seen',False)
        super().handle_exit(sig,frame)
        if sig==signal.SIGINT:
            # The launcher's SIGTERM can arrive before the terminal's SIGINT.
            # Only a second Ctrl+C should force cancellation of the lifespan.
            if not previous_interrupt:self.force_exit=False
            self._interrupt_seen=True


def detach_console():
    try:
        descriptor=os.open(os.devnull,os.O_WRONLY)
        try:
            os.dup2(descriptor,1)
            os.dup2(descriptor,2)
        finally:os.close(descriptor)
    except OSError:
        logging.getLogger('aleph_backend.serve').warning('service.console_detach_failed',exc_info=True)


def exit_on_sigterm(signum, frame):
    # Uvicorn restores and re-raises signals after its graceful shutdown.
    # SIG_DFL would terminate immediately and skip Python/ML finalizers.
    raise SystemExit(128 + signum)

@contextmanager
def finalize_on_termination():
    previous=signal.signal(signal.SIGTERM,exit_on_sigterm)
    try:yield
    finally:signal.signal(signal.SIGTERM,previous)

def main():
    os.umask(0o077)
    config = Config()
    configure_logging(config.data_dir)
    config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with finalize_on_termination(), (config.data_dir / 'backend.lock').open('w') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit('Aleph backend is already running')
        config.socket_path.unlink(missing_ok=True)
        logging.getLogger('aleph_backend.serve').info('socket.bind', extra={'context': {'socket_path': str(config.socket_path)}})
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(config.socket_path))
            os.chmod(config.socket_path, 0o600)
            listener.listen(128)
            try:
                from .main import app
                server=GracefulServer(uvicorn.Config(app, workers=1, access_log=False, log_config=None))
                app.state.restart_callback=lambda:setattr(server,'should_exit',True)
                try:server.run(sockets=[listener])
                except KeyboardInterrupt:pass
                if not server.started:raise SystemExit(3)
            finally: config.socket_path.unlink(missing_ok=True)

if __name__ == '__main__':
    try: main()
    except Exception:
        logging.getLogger('aleph_backend.serve').exception('service.fatal_error')
        raise
