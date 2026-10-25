import os, subprocess, tempfile, time, sys
from pathlib import Path
import httpx
with tempfile.TemporaryDirectory(prefix='aleph-',dir='/tmp') as folder:
    env=dict(os.environ,ALEPH_DATA_DIR=folder)
    process=subprocess.Popen([sys.executable,'-m','aleph_backend.serve'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        socket=Path(folder)/'backend.sock'
        for _ in range(100):
            if socket.exists() or process.poll() is not None: break
            time.sleep(.05)
        with httpx.Client(transport=httpx.HTTPTransport(uds=str(socket)),base_url='http://localhost') as c:
            assert c.get('/health').json()['status']=='ok'
            assert c.get('/meetings').json()==[]
            assert socket.stat().st_mode & 0o077 == 0
        subprocess.run([sys.executable,'scripts/setup_checks.py','backend-ready'],env=env,check=True)
        assert 'service.initialize' in (Path(folder)/'logs'/'backend.log').read_text()
        assert 'socket.bind' in (Path(folder)/'logs'/'backend.log').read_text()
        print('Unix socket HTTP smoke passed; private socket permissions and startup logging verified')
    finally:
        process.terminate()
        _,stderr=process.communicate(timeout=10)
        if process.returncode not in (0,-15): print(stderr.decode())
