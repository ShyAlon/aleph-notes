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
    return [json.loads(line) for line in (folder/'logs'/'backend.log').read_text().splitlines()]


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
    assert 'RuntimeError: diagnostic regression' in failure['traceback']
    assert 'private-secret-query' not in (tmp_path/'logs'/'backend.log').read_text()
    assert any(r.get('status')==422 and r['level']=='WARNING' for r in rows)
    assert (tmp_path/'logs'/'backend.log').stat().st_mode & 0o077==0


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
    assert 'TypeError' in row['traceback'] and 'metadata_errors' in row['traceback']
    assert path.exists() and db.all('SELECT status FROM chunks')[0]['status']=='failed'
    assert 'secret meeting title' not in (tmp_path/'logs'/'backend.log').read_text()


def test_rotating_logs_keep_bounded_history(tmp_path):
    configure_logging(tmp_path)
    logger=logging.getLogger('aleph_backend.test')
    handler=logging.getLogger('aleph_backend').handlers[0]
    handler.maxBytes=150
    for i in range(10): logger.warning('rotation event %s',i)
    files=list((tmp_path/'logs').glob('backend.log*'))
    assert len(files)==4
    assert all(file.stat().st_mode & 0o077==0 for file in files)
