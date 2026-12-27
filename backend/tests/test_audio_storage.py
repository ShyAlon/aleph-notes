from pathlib import Path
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
        # Simulate the configured full chunk reaching the encoder without waiting.
        writer=client.app.state.service.active[2]
        writer.receive(np.zeros(writer.buffer.frames,dtype=np.float32))
        wait(lambda: client.get('/health').json()['active_meeting_id'] is None)
        assert 'audio writer failed' in client.get('/health').json()['recording_error']
        assert client.get('/meeting/'+id).json()['end_time']
        assert not list((tmp_path/'audio').rglob('*.part'))
        assert not client.app.state.service.db.all('SELECT * FROM chunks')


def test_audio_export_preserves_samples_and_existing_destination_on_failure(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path/'app'),Capture,Transcriber())) as client:
        service=client.app.state.service
        id=service.meetings.create('Export',retain_audio=True)['id']
        writer=RecordingWorker(service.db,tmp_path/'app'/'audio',id,1,compressed=True)
        first=(np.sin(np.arange(16000)*.03)*20000).astype(np.int16)
        second=np.arange(8000,dtype=np.int16)
        writer.write(first.astype(np.float32)/32768)
        writer.compressed=False
        writer.write(second.astype(np.float32)/32768)
        destination=tmp_path/'merged.flac'
        destination.write_bytes(b'previous export')
        route='/meeting/'+id+'/audio/export'
        response=client.post(route,json={'destination':str(destination)})
        assert response.status_code==200,response.text
        samples,rate=sf.read(destination,dtype='int16')
        assert rate==16000 and np.array_equal(samples,np.concatenate([first,second]))
        assert sf.info(destination).subtype=='PCM_16'
        assert sf.info(destination).format=='FLAC'
        assert destination.stat().st_size <= sum(Path(c['path']).stat().st_size for c in service.db.all('SELECT path FROM chunks WHERE meeting_id=?',(id,)))
        saved=destination.read_bytes()
        chunks=service.db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(id,))
        Path(chunks[1]['path']).unlink()
        response=client.post(route,json={'destination':str(destination)})
        assert response.status_code==409 and 'missing' in response.json()['detail']
        assert destination.read_bytes()==saved
        assert not list(tmp_path.glob('.aleph-audio-*'))
        assert client.post(route,json={'destination':str(tmp_path/'app'/'protected.flac')}).status_code==422
        assert client.post(route,json={'destination':'relative.wav'}).status_code==422
        assert client.post(route,json={'destination':str(tmp_path/'bad.mp3')}).status_code==422
        assert client.post('/meeting/missing/audio/export',json={'destination':str(destination)}).status_code==404
        active_id=client.post('/start',json={}).json()['id']
        response=client.post('/meeting/'+active_id+'/audio/export',json={'destination':str(destination)})
        assert response.status_code==409 and 'Stop recording' in response.json()['detail']


def test_audio_export_rejects_gaps_bad_format_and_missing_audio(tmp_path):
    from aleph_backend.storage.audio_export import write_session_audio
    first=tmp_path/'first.flac'
    second=tmp_path/'second.wav'
    sf.write(first,np.zeros(16000),16000,subtype='PCM_16')
    sf.write(second,np.zeros(8000),16000,subtype='PCM_16')
    chunks=[dict(chunk_number=0,start_sec=0,duration=1,path=str(first)),
            dict(chunk_number=1,start_sec=1,duration=.5,path=str(second))]
    destination=tmp_path/'export.wav'
    destination.write_bytes(b'preserve me')
    for bad in ([],[chunks[1]],[chunks[0],dict(chunks[1],start_sec=2)],
                [dict(chunks[0],duration=2)],[dict(chunks[0],path=str(tmp_path/'absent.flac'))]):
        with pytest.raises(ValueError):write_session_audio(bad,destination)
        assert destination.read_bytes()==b'preserve me'
        assert not list(tmp_path.glob('.aleph-audio-*'))
    with pytest.raises(ValueError):write_session_audio(chunks,second)
    sf.write(second,np.zeros(8000),8000,subtype='PCM_16')
    with pytest.raises(ValueError,match='format'):write_session_audio(chunks,destination)
    assert destination.read_bytes()==b'preserve me'


def test_audio_export_compresses_boundary_growth_without_changing_samples(tmp_path):
    from aleph_backend.storage.audio_export import write_session_audio
    # Long chunks end between FLAC blocks. At default compression, merging this
    # signal grows slightly despite removing the extra container header.
    frames = 16000 * 120
    time = np.arange(frames * 2)
    samples = (10000 * np.sin(time * .03) + 1000 * np.sin(time * .073)
               + np.random.default_rng(0).normal(size=len(time))).astype('int16')
    chunks = []
    for index in range(2):
        path = tmp_path / f'{index}.flac'
        sf.write(path, samples[index * frames:(index + 1) * frames], 16000, subtype='PCM_16')
        chunks.append(dict(chunk_number=index, start_sec=index * 120, duration=120, path=str(path)))
    source_bytes = sum(Path(chunk['path']).stat().st_size for chunk in chunks)
    destination = tmp_path / 'merged.flac'
    sf.write(destination, samples, 16000, subtype='PCM_16')
    assert destination.stat().st_size > source_bytes  # Reproduce the old failure.
    write_session_audio(chunks, destination)
    assert destination.stat().st_size <= source_bytes
    actual, rate = sf.read(destination, dtype='int16')
    assert rate == 16000 and np.array_equal(actual, samples)


def test_single_flac_export_preserves_original_encoding(tmp_path):
    from aleph_backend.storage.audio_export import write_session_audio
    source = tmp_path / 'original.flac'
    sf.write(source, np.zeros(16000), 16000, subtype='PCM_16')
    destination = tmp_path / 'export.flac'
    write_session_audio([dict(chunk_number=0, start_sec=0, duration=1, path=str(source))], destination)
    assert destination.read_bytes() == source.read_bytes()
