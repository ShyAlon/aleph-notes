import sys
from types import SimpleNamespace,ModuleType
from pathlib import Path
import numpy as np
import pytest
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.transcription.transcriber import Transcriber
from aleph_backend.transcription.mlx_loader import MLXModelLoader,MLXWhisperAdapter,cached_model,model_for,MLX_MODELS
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from aleph_backend.main import create_app
from test_pipeline import Capture,Transcriber as Fake


@pytest.fixture
def fake_mlx(monkeypatch):
    calls=[]
    mx=SimpleNamespace(get_active_memory=lambda:1,get_peak_memory=lambda:2,synchronize=lambda:None,clear_cache=lambda:calls.append('cleared'),metal=SimpleNamespace(is_available=lambda:True))
    parent=ModuleType('mlx');parent.__path__=[];parent.core=mx
    monkeypatch.setitem(sys.modules,'mlx',parent);monkeypatch.setitem(sys.modules,'mlx.core',mx)
    return calls


def test_mlx_routing_keeps_language_specific_models_and_cpu_option():
    assert model_for({'transcription_model':'hebrew_large'},'he')==MLX_MODELS['hebrew_large']
    assert model_for({'transcription_model':'hebrew'},'he')==MLX_MODELS['hebrew']
    assert model_for({'transcription_model':'hebrew_large'},None)==MLX_MODELS['multilingual']
    profile={'transcription_engine':'mlx','transcription_model':'hebrew_large'}
    t=Transcriber(Config(),profile_provider=lambda path:profile)
    assert isinstance(t.loader_for('fake','he'),MLXModelLoader)
    profile['transcription_engine']='cpu'
    assert t.loader_for('fake','he').engine=='cpu'


def test_cached_model_is_offline_and_requires_complete_weights(tmp_path,monkeypatch):
    import huggingface_hub
    calls=[]
    monkeypatch.setattr(huggingface_hub,'snapshot_download',lambda repo,**kw:calls.append(kw) or str(tmp_path))
    with pytest.raises(RuntimeError,match='setup-mlx.py'):cached_model(MLX_MODELS['hebrew_large'])
    (tmp_path/'config.json').write_text('{}');(tmp_path/'weights.safetensors').write_bytes(b'weights')
    assert cached_model(MLX_MODELS['hebrew_large'])==str(tmp_path)
    assert all(c['local_files_only'] for c in calls)


def test_gpu_adapter_restores_vad_offsets_and_context_without_console_text(monkeypatch,fake_mlx):
    import faster_whisper.vad
    calls=[]
    def transcribe(audio,**kw):
        calls.append(kw)
        assert len(audio)==32000
        return {'language':'he','segments':[dict(start=0,end=2,text='hello world',avg_logprob=-.2,no_speech_prob=.1,words=[dict(start=.1,end=.2,word='hello',probability=.9),dict(start=1.1,end=1.2,word=' world',probability=.8)])]}
    monkeypatch.setitem(sys.modules,'mlx_whisper',SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(faster_whisper.vad,'get_speech_timestamps',lambda audio:[dict(start=16000,end=32000),dict(start=48000,end=64000)])
    rows,info=MLXWhisperAdapter('/cached/model').transcribe(np.zeros(80000,dtype=np.float32),language='he',initial_prompt='topic',hotwords='terms',word_timestamps=True)
    row=list(rows)[0]
    assert [w.start for w in row.words]==[1.1,3.1]
    assert row.start==1.1 and row.end==3.2 and info.language=='he'
    assert calls[0]['verbose'] is None and calls[0]['initial_prompt']=='terms; topic'
    assert 'beam_size' not in calls[0] and calls[0]['temperature']==0
    with pytest.raises(ValueError,match='beam search'):MLXWhisperAdapter('model').transcribe(np.zeros(10),beam_size=5)


def test_silence_skips_gpu_inference(monkeypatch,fake_mlx):
    import faster_whisper.vad
    monkeypatch.setattr(faster_whisper.vad,'get_speech_timestamps',lambda audio:[])
    monkeypatch.setitem(sys.modules,'mlx_whisper',SimpleNamespace(transcribe=lambda *a,**k:pytest.fail('Silence must not reach the GPU')))
    rows,_=MLXWhisperAdapter('model').transcribe(np.zeros(16000))
    assert list(rows)==[]


def test_gpu_release_clears_shared_model_and_allocator(fake_mlx,monkeypatch):
    holder=SimpleNamespace(model=object(),model_path='old')
    monkeypatch.setitem(sys.modules,'mlx_whisper.transcribe',SimpleNamespace(ModelHolder=holder))
    loader=MLXModelLoader(Config());loader.model=object();loader.release()
    assert holder.model is None and holder.model_path is None and loader.model is None
    assert fake_mlx==['cleared']


def test_refinement_selects_cpu_beam_search_even_for_mlx_session(monkeypatch):
    from aleph_backend.transcription import accurate
    calls=[]
    t=Transcriber(Config(),profile_provider=lambda path:dict(transcription_engine='mlx',transcription_language='he'))
    monkeypatch.setattr(accurate,'audio_window',lambda *args:np.zeros(16000,dtype=np.float32))
    class Model:
        def transcribe(self,audio,**kw):
            assert kw['beam_size']==5
            return [SimpleNamespace(start=0,end=1,text='refined',words=[],avg_logprob=0,no_speech_prob=0)],None
    monkeypatch.setattr(t,'loader_for',lambda *args:calls.append(args) or SimpleNamespace(load=lambda:Model()))
    chunk=dict(path='fake',language='he',start_sec=0,duration=1)
    assert t.transcribe_accurate(chunk,[chunk])
    assert calls[0][-1]=='cpu'


def test_queue_captures_engine_and_can_compare_both_on_existing_audio(tmp_path,monkeypatch):
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Fake())) as c:
        assert c.get('/settings').json()['transcription_engine']=='cpu'
        id=c.post('/start',json={}).json()['id'];c.post('/stop')
        c.post('/meeting/'+id+'/process')
        assert c.put('/settings',json={'transcription_engine':'mlx'}).status_code==200
        c.post('/meeting/'+id+'/process')
        assert [j['engine'] for j in c.get('/processing/queue').json()]==['cpu','mlx']
        c.put('/settings',json={'transcription_engine':'cpu'})
        s=c.app.state.service
        s.worker.step();assert s.meetings.get(id)['transcription_engine']=='cpu'
        s.worker.step();assert s.meetings.get(id)['transcription_engine']=='mlx'
        assert c.put('/settings',json={'transcription_engine':'cuda'}).status_code==422


def test_model_loader_preloads_gpu_weights_and_reuses_cache(tmp_path,monkeypatch,fake_mlx):
    import aleph_backend.transcription.mlx_loader as module
    import mlx.core as mx
    calls=[]
    monkeypatch.setattr(module.platform,'machine',lambda:'arm64')
    monkeypatch.setattr(module.sys,'platform','darwin')
    monkeypatch.setattr(module,'cached_model',lambda repo:str(tmp_path))
    monkeypatch.setattr(mx,'float16','float16',raising=False)
    monkeypatch.setattr(module.importlib,'import_module',lambda name:SimpleNamespace(ModelHolder=SimpleNamespace(get_model=lambda path,dtype:calls.append((path,dtype)))))
    loader=MLXModelLoader(Config())
    assert loader.load() is loader.load()
    assert calls==[(str(tmp_path),'float16')]


def test_gpu_memory_admission_requires_headroom_before_loading(tmp_path):
    from aleph_backend.storage.database import Database
    from aleph_backend.storage.meeting_repo import MeetingRepository
    from aleph_backend.storage.segment_repo import SegmentRepository
    db=Database(tmp_path/'notes.sqlite3');id=MeetingRepository(db).create('GPU')['id']
    with db.connect() as sql:sql.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path) VALUES(?,0,0,20,?)',(id,str(tmp_path/'audio.flac')))
    class GPU:
        loader=SimpleNamespace(engine='mlx',model=None)
        profile_provider=staticmethod(lambda path:dict(transcription_engine='mlx',transcription_model='hebrew_large',transcription_language='he'))
        def transcribe(self,path):pytest.fail('Must not load with insufficient GPU headroom')
    worker=TranscriptionWorker(db,SegmentRepository(db),GPU(),monitor=lambda:dict(available_bytes=5*1024**3))
    assert not worker.step()
    assert worker.memory_status['required_bytes']==6*1024**3
