from types import SimpleNamespace
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from faster_whisper.audio import decode_audio
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.workers.recording_worker import RecordingWorker
from test_pipeline import Capture, Transcriber, wait


def test_flac_preserves_pcm_samples_and_partial_chunk_and_decodes_in_whisper(tmp_path):
    db=Database(tmp_path/'notes.sqlite3')
    id=MeetingRepository(db).create('test',speaker_labels=True)['id']
    writer=RecordingWorker(db,tmp_path/'audio',id,30,compressed=True)
    # Exact PCM16 samples containing an easily compressed speech-like waveform.
    pcm=(np.sin(np.arange(160000)*.03)*8000).astype(np.int16)
    samples=pcm.astype(np.float32)/32768
    writer.start();writer.receive(samples);writer.stop()
    chunks=db.all('SELECT * FROM chunks')
    assert len(chunks)==1 and chunks[0]['duration']==10
    path=chunks[0]['path']
    assert path.endswith('.flac') and sf.info(path).subtype=='PCM_16'
    restored,rate=sf.read(path,dtype='int16')
    assert rate==16000 and np.array_equal(restored,pcm)
    assert len(decode_audio(path))==len(samples)
    assert not list((tmp_path/'audio').rglob('*.part'))


def test_low_disk_rejects_start_without_creating_meeting(tmp_path,monkeypatch):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as client:
        reserve=client.app.state.service.config.disk_reserve_bytes
        monkeypatch.setattr('aleph_backend.main.shutil.disk_usage',lambda path:SimpleNamespace(free=reserve-1))
        assert client.post('/start',json={}).status_code==507
        assert client.get('/meetings').json()==[]


def test_low_disk_stops_capture_and_flushes_partial_audio(tmp_path,monkeypatch):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as client:
        service=client.app.state.service
        service.worker.monitor=lambda:{'memory_percent':100}  # retain saved chunk for inspection
        id=client.post('/start',json={}).json()['id']
        monkeypatch.setattr('aleph_backend.main.shutil.disk_usage',lambda path:SimpleNamespace(free=service.config.disk_reserve_bytes-1))
        wait(lambda: client.get('/health').json()['active_meeting_id'] is None)
        health=client.get('/health').json()
        assert 'low disk space' in health['recording_error']
        assert health['storage']['reserve_bytes']==512*1024*1024
        chunks=service.db.all('SELECT * FROM chunks WHERE meeting_id=?',(id,))
        assert len(chunks)==1 and chunks[0]['duration']==.1
        assert client.get('/meeting/'+id).json()['end_time']
        assert sf.info(chunks[0]['path']).frames==1600


def test_encoder_failure_removes_partial_files_and_auto_stops(tmp_path,monkeypatch):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as client:
        def fail(path,*args,**kwargs):
            path.write_bytes(b'incomplete')
            raise OSError('no space')
        monkeypatch.setattr('aleph_backend.workers.recording_worker.sf.write',fail)
        id=client.post('/start',json={}).json()['id']
        # Simulate a full chunk reaching the encoder without waiting 30 seconds.
        writer=client.app.state.service.active[2]
        writer.receive(np.zeros(30*16000,dtype=np.float32))
        wait(lambda: client.get('/health').json()['active_meeting_id'] is None)
        assert 'audio writer failed' in client.get('/health').json()['recording_error']
        assert client.get('/meeting/'+id).json()['end_time']
        assert not list((tmp_path/'audio').rglob('*.part'))
        assert not client.app.state.service.db.all('SELECT * FROM chunks')
