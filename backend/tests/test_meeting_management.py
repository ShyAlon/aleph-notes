from threading import Event
import numpy as np
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app

class Capture:
    def __init__(self,device,callback,error): self.callback=callback
    def start(self): self.callback(np.zeros(1600,dtype=np.float32))
    def stop(self): pass

class Transcriber:
    def transcribe(self,path): return [(0,.1,'שלום searchable')]


def test_rename_validation_persistence_and_active_meeting(tmp_path):
    config=Config(data_dir=tmp_path)
    with TestClient(create_app(config,Capture,Transcriber())) as client:
        id=client.post('/start',json={'title':'Original'}) .json()['id']
        result=client.patch('/meeting/'+id,json={'title':'  פגישת צוות  '})
        assert result.status_code==200
        assert result.json()['title']=='פגישת צוות'
        assert client.get('/health').json()['active_meeting_id']==id
        for title in ['', '  \n ', 'a'*201]:
            assert client.patch('/meeting/'+id,json={'title':title}).status_code==422
        assert client.patch('/meeting/missing',json={'title':'New'}).status_code==404
        client.post('/stop')
    with TestClient(create_app(config,Capture,Transcriber())) as client:
        assert client.get('/meeting/'+id).json()['title']=='פגישת צוות'


def test_delete_removes_rows_audio_and_search_and_protects_recording(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as client:
        service=client.app.state.service
        service.worker.monitor=lambda: {'memory_percent':100}
        id=client.post('/start',json={}).json()['id']
        assert client.delete('/meeting/'+id).status_code==409
        assert client.get('/health').json()['active_meeting_id']==id
        client.post('/stop')
        chunks=service.db.all('SELECT * FROM chunks WHERE meeting_id=?',(id,))
        assert chunks
        service.segments.complete(chunks[0],[(0,.1,'שלום searchable')])
        assert client.get('/search',params={'q':'searchable'}).json()
        folder=tmp_path/'audio'/id
        assert folder.exists()
        assert client.delete('/meeting/'+id).status_code==204
        assert not folder.exists()
        assert client.get('/meeting/'+id).status_code==404
        assert client.get('/search',params={'q':'searchable'}).json()==[]
        for table in ['meetings','segments','chunks']:
            assert service.db.all(f'SELECT * FROM {table}')==[]
        assert client.delete('/meeting/'+id).status_code==404
        # A worker holding a stale selected chunk cannot insert segments again.
        assert service.segments.complete(chunks[0],[(0,.1,'late result')]) is False
        assert service.db.all('SELECT * FROM segments')==[]


def test_delete_while_inference_is_running(tmp_path):
    entered,release,finished=Event(),Event(),Event()
    class Blocking:
        def transcribe(self,path):
            entered.set()
            assert release.wait(5)
            finished.set()
            return [(0,.1,'late transcription')]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Blocking())) as client:
        try:
            id=client.post('/start',json={}).json()['id']
            client.post('/stop')
            client.post('/meeting/'+id+'/process')
            assert entered.wait(5)
            assert client.delete('/meeting/'+id).status_code==204
        finally: release.set()
        assert finished.wait(5)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as client:
        assert client.get('/meetings').json()==[]
        assert client.get('/search',params={'q':'late'}).json()==[]
        assert client.app.state.service.db.all('SELECT * FROM chunks')==[]


def test_audio_delete_failure_keeps_meeting_and_reports_error(tmp_path,monkeypatch):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as client:
        id=client.post('/start',json={}).json()['id']
        client.post('/stop')
        def denied(path): raise PermissionError('test denied')
        monkeypatch.setattr('aleph_backend.main.shutil.rmtree',denied)
        assert client.delete('/meeting/'+id).status_code==503
        assert client.get('/meeting/'+id).status_code==200


def test_recording_notes_persist_and_update_analysis_context(tmp_path):
    config=Config(data_dir=tmp_path)
    with TestClient(create_app(config,Capture,Transcriber())) as client:
        id=client.post('/start',json={'title':'Notes'}).json()['id']
        service=client.app.state.service
        before=service.materials.context(id)
        notes='Speaker: Miriam\nDiscussing nucleation and CdSe.'
        response=client.patch(f'/meeting/{id}/notes',json={'notes':notes})
        assert response.status_code==200
        assert response.json()['notes']==notes
        context=service.materials.context(id)
        assert context['notes']==notes and context['has_custom_terms']
        assert context['fingerprint']!=before['fingerprint']
        assert 'nucleation' in context['terms']
        assert 'Miriam' in service.context_for_audio(tmp_path/id/'000.flac')['prompt']
        assert client.patch(f'/meeting/{id}/notes',json={'notes':'x'*20001}).status_code==422
        assert client.patch('/meeting/missing/notes',json={'notes':'test'}).status_code==404
        client.post('/stop')
    with TestClient(create_app(config,Capture,Transcriber())) as client:
        assert client.app.state.service.meetings.get(id)['notes']==notes
        assert client.patch(f'/meeting/{id}/notes',json={'notes':''}).json()['notes']==''
        assert not client.app.state.service.materials.context(id)['has_custom_terms']
