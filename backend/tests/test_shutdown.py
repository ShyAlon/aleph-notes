"""Real signal shutdown must run Python's named-semaphore finalizers."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import httpx
import pytest


@pytest.fixture
def shutdown_dir():
    with TemporaryDirectory(prefix='aleph-exit-',dir='/tmp') as folder:
        yield Path(folder)


@pytest.mark.parametrize('stop_signals',[(signal.SIGINT,),(signal.SIGTERM,),(signal.SIGINT,signal.SIGTERM),(signal.SIGTERM,signal.SIGINT)])
def test_signal_shutdown_runs_finalizers_without_semaphore_warning(shutdown_dir,stop_signals):
    tmp_path=shutdown_dir
    marker=tmp_path/'python-exit'
    code='''
import atexit,multiprocessing,os
from pathlib import Path
# Model/progress libraries can retain a named semaphore until Python exits.
lock=multiprocessing.get_context('spawn').RLock()
atexit.register(lambda:Path(os.environ['EXIT_MARKER']).write_text('finalized'))
from aleph_backend.serve import main
main()
'''
    process=subprocess.Popen([sys.executable,'-c',code],env=dict(os.environ,ALEPH_DATA_DIR=str(tmp_path),EXIT_MARKER=str(marker),PYTHONPATH=str(Path(__file__).resolve().parents[1])),
                             stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,start_new_session=True)
    try:
        socket=tmp_path/'backend.sock'
        ready=False
        for _ in range(150):
            if process.poll() is not None:break
            if socket.exists():
                try:
                    with httpx.Client(transport=httpx.HTTPTransport(uds=str(socket)),base_url='http://localhost',timeout=.2) as client:
                        ready=client.get('/health').status_code==200
                except (httpx.HTTPError,OSError):pass
            if ready:break
            time.sleep(.02)
        if not ready:
            process.terminate() if process.poll() is None else None
            _,stderr=process.communicate(timeout=5)
            pytest.fail('Isolated test backend did not start: '+stderr.decode())
        # SIGINT mimics Ctrl+C to the isolated terminal process group. The
        # launcher's cleanup sends SIGTERM to the backend itself.
        for stop_signal in stop_signals:
            if stop_signal==signal.SIGINT:os.killpg(process.pid,stop_signal)
            else:process.send_signal(stop_signal)
        _,stderr=process.communicate(timeout=15)
        text=stderr.decode()
        assert 'Application shutdown complete' in text
        assert marker.exists(),text
        assert 'leaked semaphore' not in text,text
        assert process.returncode in (0,130,143),text
        assert not socket.exists()
    finally:
        if process.poll() is None:
            process.kill();process.communicate(timeout=5)


def test_shutdown_closes_listener_before_waiting_for_worker(shutdown_dir):
    import socket
    import errno
    marker=shutdown_dir/'saving';release=shutdown_dir/'release'
    code='''
import os,time
from pathlib import Path
from aleph_backend.workers.transcription_worker import TranscriptionWorker
original=TranscriptionWorker.stop
def delayed_stop(self):
    Path(os.environ['SAVING_MARKER']).touch()
    while not Path(os.environ['RELEASE_MARKER']).exists():time.sleep(.01)
    original(self)
TranscriptionWorker.stop=delayed_stop
from aleph_backend.serve import main
main()
'''
    process=subprocess.Popen([sys.executable,'-c',code],env=dict(os.environ,ALEPH_DATA_DIR=str(shutdown_dir),SAVING_MARKER=str(marker),RELEASE_MARKER=str(release),PYTHONPATH=str(Path(__file__).resolve().parents[1])),stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        path=shutdown_dir/'backend.sock'
        for _ in range(150):
            try:
                with httpx.Client(transport=httpx.HTTPTransport(uds=str(path)),base_url='http://localhost',timeout=.2) as client:
                    if client.get('/health').status_code==200:break
            except httpx.HTTPError:pass
            time.sleep(.02)
        else:pytest.fail('Backend not ready')
        process.terminate()
        for _ in range(150):
            if marker.exists():break
            time.sleep(.02)
        assert marker.exists()
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(.2)
            assert connection.connect_ex(str(path)) in (errno.ECONNREFUSED,errno.ENOENT)
        release.touch();_,stderr=process.communicate(timeout=10)
        assert b'Application shutdown complete' in stderr
    finally:
        release.touch()
        if process.poll() is None:
            process.terminate()
            try:process.communicate(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.communicate(timeout=5)


def test_app_quit_can_close_pipes_while_backend_saves_recording(shutdown_dir):
    import sqlite3
    marker=shutdown_dir/'saving';release=shutdown_dir/'release';final=shutdown_dir/'exited'
    code='''
import atexit,os,time
from pathlib import Path
import numpy as np
from aleph_backend.config.config import Config
from aleph_backend.workers.transcription_worker import TranscriptionWorker
import aleph_backend.main as module
import aleph_backend.workers.transcription_worker as workers
class NoSleepGuard:
    def set_processing(self,active):pass
    def sync_power(self):pass
    def close(self):pass
    def status(self):return dict(supported=False,processing=False,on_ac=False,active=False,error=None)
workers.ProcessingSleepGuard=NoSleepGuard
class Capture:
    def __init__(self,device,callback,error):self.callback=callback
    def start(self):self.callback(np.zeros(1600,dtype=np.float32))
    def stop(self):pass
class ASR:
    def transcribe(self,path):return [(0,.1,'saved')]
module.app=module.create_app(Config(),Capture,ASR())
original=TranscriptionWorker.stop
def saving(self):
    Path(os.environ['SAVING_MARKER']).touch()
    while not Path(os.environ['RELEASE_MARKER']).exists():time.sleep(.01)
    original(self)
TranscriptionWorker.stop=saving
atexit.register(lambda:Path(os.environ['FINAL_MARKER']).touch())
from aleph_backend.serve import main
main()
'''
    process=subprocess.Popen([sys.executable,'-c',code],env=dict(os.environ,ALEPH_DATA_DIR=str(shutdown_dir),ALEPH_APP_LAUNCHED='1',SAVING_MARKER=str(marker),RELEASE_MARKER=str(release),FINAL_MARKER=str(final),PYTHONPATH=str(Path(__file__).resolve().parents[1])),stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,start_new_session=True)
    try:
        ready=False
        for _ in range(150):
            if process.poll() is not None:break
            try:
                with httpx.Client(transport=httpx.HTTPTransport(uds=str(shutdown_dir/'backend.sock')),base_url='http://localhost',timeout=.2) as client:
                    if client.get('/health').status_code==200:
                        assert client.post('/start',json={}).status_code==201
                        ready=True;break
            except (httpx.HTTPError,OSError):pass
            time.sleep(.02)
        assert ready,'Isolated backend did not start'
        process.terminate()
        for _ in range(250):
            if marker.exists():break
            time.sleep(.02)
        assert marker.exists(),'Recording was not flushed before shutdown'
        process.stderr.close() # frontend is gone while the backend is still saving
        release.touch();process.wait(timeout=15)
        assert final.exists() and process.returncode in (0,143)
        with sqlite3.connect(shutdown_dir/'notes.sqlite3') as db:
            assert db.execute('SELECT end_time FROM meetings').fetchone()[0]
            assert db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]==1
        log=(shutdown_dir/'logs/app.log').read_text()
        assert 'service.stopped' in log and 'Application shutdown complete' in log
        assert not (shutdown_dir/'backend.sock').exists()
    finally:
        if process.poll() is None:process.kill();process.wait(timeout=5)
        if not process.stderr.closed:process.stderr.close()


@pytest.mark.parametrize('route,expected', [
    ('/backend/restart', 'restarting'),
    ('/app/shutdown', 'shutting_down'),
])
def test_app_backend_exit_acknowledges_and_releases_lock(shutdown_dir, route, expected):
    import fcntl
    process=subprocess.Popen([sys.executable,'-m','aleph_backend.serve'],env=dict(os.environ,ALEPH_DATA_DIR=str(shutdown_dir),ALEPH_APP_LAUNCHED='1',PYTHONPATH=str(Path(__file__).resolve().parents[1])),stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=str(shutdown_dir/'backend.sock')),base_url='http://localhost',timeout=1) as client:
            for _ in range(150):
                try:
                    health=client.get('/health')
                    if health.status_code==200:break
                except httpx.HTTPError:pass
                time.sleep(.02)
            else:pytest.fail('Isolated backend did not start')
            assert health.json()['restart_supported']
            assert health.json()['app_managed']
            assert health.json()['app_shutdown_supported']
            assert client.post(route, json={}).json()['status'] == expected
        _,stderr=process.communicate(timeout=15)
        assert process.returncode==0,stderr.decode()
        assert not (shutdown_dir/'backend.sock').exists()
        with (shutdown_dir/'backend.lock').open('r') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    finally:
        if process.poll() is None:process.kill();process.communicate(timeout=5)
