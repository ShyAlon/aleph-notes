from threading import Event, Thread
from types import SimpleNamespace
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.transcription.transcriber import Transcriber
from test_pipeline import Capture, Transcriber as Fake


def test_language_live_change_persistence_and_validation(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path,language='en'),Capture,Fake())) as client:
        assert client.get('/settings').json()['language']=='en'
        client.post('/start',json={})
        assert client.patch('/settings/language',json={'language':'he'}).status_code==200
        assert client.get('/settings').json()['language']=='he'
        assert client.patch('/settings/language',json={'language':'invalid'}).status_code==422
        assert client.put('/settings',json={'language':'auto'}).status_code==409
        client.post('/stop')
    with TestClient(create_app(Config(data_dir=tmp_path,language='en'),Capture,Fake())) as client:
        assert client.get('/settings').json()['language']=='he'
        assert client.patch('/settings/language',json={'language':'auto'}).status_code==200


def test_chunk_snapshots_language_before_model_load_and_keeps_it_during_iteration():
    current=['he'];entered=Event();release=Event();calls=[]
    class Model:
        def transcribe(self,path,**kwargs):
            calls.append(kwargs['language'])
            def generate():
                entered.set();assert release.wait(3)
                yield SimpleNamespace(start=0,end=1,text='text',words=[])
            return generate(),None
    transcriber=Transcriber(Config(),language_provider=lambda:current[0])
    transcriber.loader=SimpleNamespace(load=lambda:Model())
    thread=Thread(target=lambda:transcriber.transcribe('fake'))
    thread.start();assert entered.wait(3)
    current[0]='en';release.set();thread.join(3)
    transcriber.transcribe_for_speakers('fake')
    current[0]=None;transcriber.transcribe('fake')
    assert calls==['he','en',None]
