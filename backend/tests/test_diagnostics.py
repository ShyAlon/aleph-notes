import json
import logging
import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from faster_whisper.audio import decode_audio
from aleph_backend.config.config import Config
from aleph_backend.config.logging import configure_logging
from aleph_backend.main import create_app
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.workers.transcription_worker import TranscriptionWorker


def events(folder):
    return [json.loads(line) for line in (folder/'logs'/'app.log').read_text().splitlines()]


def test_real_whisper_audio_decoder(tmp_path):
    # Exercise the actual Faster-Whisper/PyAV boundary without loading model weights.
    path=tmp_path/'chunk.wav'
    sf.write(path,np.zeros(16000,dtype=np.float32),16000,subtype='PCM_16')
    samples=decode_audio(str(path))
    assert samples.dtype==np.float32
    assert samples.shape==(16000,)


def test_request_correlation_and_private_search(tmp_path,monkeypatch):
    monkeypatch.setenv('ALEPH_LOG_LEVEL','DEBUG')
    app=create_app(Config(data_dir=tmp_path))
    @app.get('/test-crash')
    def crash(): raise RuntimeError('diagnostic regression')
    with TestClient(app) as client:
        response=client.get('/test-crash')
        assert response.status_code==500
        id=response.headers['x-request-id']
        assert response.json()['request_id']==id
        client.get('/search',params={'q':'private-secret-query'})
        client.post('/start',json={'title':''})
    rows=events(tmp_path)
    failure=next(r for r in rows if r['event']=='api.unhandled_error')
    assert failure['request_id']==id
    assert 'RuntimeError' in failure['traceback'] and 'crash' in failure['traceback']
    assert 'private-secret-query' not in (tmp_path/'logs'/'app.log').read_text()
    assert any(r.get('status')==422 and r['level']=='WARNING' for r in rows)
    assert (tmp_path/'logs'/'app.log').stat().st_mode & 0o077==0


def test_failed_chunk_logs_traceback_and_context(tmp_path):
    configure_logging(tmp_path)
    db=Database(tmp_path/'notes.sqlite3')
    id=MeetingRepository(db).create('secret meeting title')['id']
    path=tmp_path/'pending.wav';path.write_bytes(b'retained')
    with db.connect() as conn:
        conn.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path) VALUES(?,?,?,?,?)',(id,3,90,30,str(path)))
    class Broken:
        def transcribe(self,path): raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
    worker=TranscriptionWorker(db,SegmentRepository(db),Broken())
    worker.process(db.all('SELECT * FROM chunks')[0])
    row=next(r for r in events(tmp_path) if r['event']=='transcription.chunk_failed')
    assert row['meeting_id']==id and row['chunk_number']==3
    assert 'TypeError' in row['traceback'] and 'metadata_errors' in row['error_hint']
    assert path.exists() and db.all('SELECT status FROM chunks')[0]['status']=='failed'
    assert 'secret meeting title' not in (tmp_path/'logs'/'app.log').read_text()


def test_rotating_logs_keep_bounded_history(tmp_path):
    configure_logging(tmp_path)
    logger=logging.getLogger('aleph_backend.test')
    handler=logging.getLogger('aleph_backend').handlers[0]
    handler.maxBytes=512
    for i in range(80): logger.warning('rotation event %s',i)
    files=[p for p in (tmp_path/'logs').glob('app.log*') if p.name!='app.log.lock']
    assert len(files)==16
    assert all(file.stat().st_mode & 0o077==0 for file in files)


def test_required_policy_actions_warnings_and_privacy_even_with_error_console(tmp_path,monkeypatch):
    import warnings
    monkeypatch.setenv('ALEPH_LOG_LEVEL','ERROR')
    configure_logging(tmp_path)
    handler=logging.getLogger('aleph_backend').handlers[0]
    assert handler.maxBytes==2*1024*1024 and handler.backupCount==15
    logger=logging.getLogger('aleph_backend.test')
    logger.info('user.test_action',extra={'context':{'transcript':'secret-content','nested':{'prompt':'secret-prompt','count':2}}})
    logging.getLogger('third_party').warning('private external warning body')
    logger.error('test.failure')
    content=(tmp_path/'logs/app.log').read_text()
    assert 'user.test_action' in content and 'runtime.warning' in content and 'test.failure' in content
    assert 'secret-content' not in content and 'secret-prompt' not in content and 'private external warning body' not in content


def test_concurrent_processes_share_rotation_without_corrupt_json(tmp_path):
    import os,subprocess,sys
    code='''
import logging,sys
from pathlib import Path
from aleph_backend.config.logging import PrivateRotatingFileHandler,DiagnosticFormatter
handler=PrivateRotatingFileHandler(Path(sys.argv[1])/'app.log',maxBytes=1024,backupCount=15)
handler.setFormatter(DiagnosticFormatter())
logger=logging.getLogger('aleph_backend.concurrent');logger.setLevel(logging.INFO);logger.addHandler(handler)
for i in range(100):logger.info('test.concurrent',extra={'context':{'index':i,'worker':sys.argv[2]}})
'''
    folder=tmp_path/'logs';folder.mkdir()
    env=dict(os.environ,PYTHONPATH=str(__import__('pathlib').Path(__file__).resolve().parents[1]))
    processes=[subprocess.Popen([sys.executable,'-c',code,str(folder),str(i)],env=env) for i in range(3)]
    assert all(p.wait(timeout=10)==0 for p in processes)
    files=[p for p in folder.glob('app.log*') if p.name!='app.log.lock']
    assert len(files)==16 and all(p.stat().st_size<=1024 for p in files)
    assert all(json.loads(line)['event']=='test.concurrent' for p in files for line in p.read_text().splitlines())


def test_file_write_failure_is_reported_without_crashing_processing(tmp_path,capsys):
    from aleph_backend.config.logging import PrivateRotatingFileHandler
    handler=PrivateRotatingFileHandler(tmp_path/'does-not-exist'/'app.log')
    handler.emit(logging.LogRecord('test',logging.ERROR,__file__,1,'event',(),None))
    assert handler.last_error=='FileNotFoundError'
    assert 'log.write_failed' in capsys.readouterr().err
