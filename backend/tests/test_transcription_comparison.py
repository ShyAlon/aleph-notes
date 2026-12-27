import json
from pathlib import Path
import pytest
from aleph_backend.transcription.comparison import normalize,word_error_rate,prepare,score,worker
from aleph_backend.transcription.transcriber import Transcriber,transcription_hints
from aleph_backend.config.config import Config
from aleph_backend.models.settings import Settings
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository


def test_hebrew_scoring_ignores_punctuation_and_niqqud():
    assert normalize('שָׁלוֹם, World!')==['שלום','world']
    assert word_error_rate('ישמעו העדים','ישמעו הידים')['wer']==.5
    assert word_error_rate('שלום','שלום!')['wer']==0
    with pytest.raises(ValueError):word_error_rate('...','text')


def test_hints_reach_live_transcription_without_changing_fast_defaults():
    current=['כימיה; ligand, ליגנד'];calls=[]
    class Model:
        def transcribe(self,*args,**kwargs):calls.append(kwargs);return [],None
    t=Transcriber(Config(),hints_provider=lambda path:current[0])
    t.loader.load=lambda:Model()
    t.transcribe('fake.flac');current[0]='משפט; העדים';t.transcribe('fake.flac')
    assert calls[0]['initial_prompt']=='כימיה; ligand, ליגנד'
    assert calls[1]['initial_prompt']=='משפט; העדים'
    assert calls[0]['beam_size']==1 and calls[0]['condition_on_previous_text'] is False
    assert transcription_hints(' כימיה ', ' ליגנד ')== 'כימיה; ליגנד'
    assert Settings.model_validate({}).transcription_vocabulary==''
    with pytest.raises(ValueError):Settings(transcription_topic='x'*161)


def test_prepare_is_read_only_and_rejects_missing_audio(tmp_path):
    import numpy as np
    import soundfile as sf
    db=Database(tmp_path/'notes.sqlite3');repo=MeetingRepository(db)
    m=repo.create('sample');repo.end(m['id'])
    audio=tmp_path/'chunk.flac';sf.write(audio,np.zeros(30*16000),16000)
    with db.connect() as c:c.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,status) VALUES(?,0,0,30,?,'done')",(m['id'],str(audio)))
    before=repo.get(m['id'])
    prepare(tmp_path/'notes.sqlite3',m['id'],tmp_path/'comparison',0,30)
    assert (tmp_path/'comparison/reference.txt').read_text()==''
    assert repo.get(m['id'])==before
    audio.unlink()
    with pytest.raises(ValueError,match='removed'):prepare(tmp_path/'notes.sqlite3',m['id'],tmp_path/'missing',0,30)
    assert not (tmp_path/'missing').exists()


def test_score_requires_ground_truth_and_can_repeat(tmp_path):
    (tmp_path/'reference.txt').write_text('ישמעו העדים')
    result=dict(segments=[dict(text='ישמעו הידים')],completed_chunks=1,audio_seconds=30,inference_seconds=2,load_seconds=1,peak_rss_bytes=1024**2)
    (tmp_path/'baseline.json').write_text(json.dumps(result))
    with pytest.raises(ValueError,match='manually'):score(tmp_path,False)
    score(tmp_path,True);score(tmp_path,True)
    assert json.loads((tmp_path/'report.json').read_text())[0]['wer']==.5


def test_candidate_resume_skips_completed_chunks_and_rejects_changed_hints(tmp_path,monkeypatch):
    import numpy as np
    import soundfile as sf
    from types import SimpleNamespace
    from aleph_backend.transcription.model_loader import ModelLoader
    sf.write(tmp_path/'sample.flac',np.zeros(31*16000),16000)
    calls=[]
    class Model:
        def transcribe(self,audio,**kwargs):
            calls.append(len(audio))
            if len(calls)==2:raise RuntimeError('interrupted')
            return [SimpleNamespace(start=0,end=1,text='שלום')],None
    monkeypatch.setattr(ModelLoader,'load',lambda self:Model())
    with pytest.raises(RuntimeError):worker(tmp_path,'baseline','large-v3-turbo',1,'',False)
    assert json.loads((tmp_path/'baseline.json').read_text())['completed_chunks']==1
    worker(tmp_path,'baseline','large-v3-turbo',1,'',False)
    assert calls==[480000,16000,16000]
    with pytest.raises(ValueError,match='changed'):worker(tmp_path,'baseline','large-v3-turbo',1,'new glossary',False)


def test_comparison_refuses_to_compete_with_running_backend(tmp_path,monkeypatch,capsys):
    import fcntl
    import sys
    from aleph_backend.transcription.comparison import main
    lock=tmp_path/'backend.lock';lock.touch()
    with lock.open('r') as owned:
        fcntl.flock(owned,fcntl.LOCK_EX|fcntl.LOCK_NB)
        monkeypatch.setattr(sys,'argv',['compare','run','--folder',str(tmp_path/'out'),'--data-dir',str(tmp_path)])
        assert main()==1
    assert 'Quit Aleph Notes' in capsys.readouterr().err


def test_hints_save_and_survive_backend_restart(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from aleph_backend.workers.transcription_worker import TranscriptionWorker
    from test_pipeline import Capture,Transcriber as Fake
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    config=Config(data_dir=tmp_path)
    with TestClient(create_app(config,Capture,Fake())) as client:
        assert client.put('/settings',json=dict(transcription_topic='כימיה',transcription_vocabulary='ליגנד, ligand')).status_code==200
        assert client.get('/settings').json()['transcription_topic']=='כימיה'
        started=client.post('/start',json={}).json()
        session=started['id']
        client.post('/stop')
        assert client.put('/settings',json=dict(transcription_topic='משפט')).status_code==200
        assert client.app.state.service.hints_for_audio(tmp_path/'audio'/session/'chunk.flac')=='כימיה; ליגנד, ligand'
        client.put('/settings',json=dict(transcription_topic='כימיה',transcription_vocabulary='ליגנד, ligand'))
    with TestClient(create_app(config,Capture,Fake())) as client:
        assert client.get('/settings').json()['transcription_vocabulary']=='ליגנד, ligand'
        assert client.put('/settings',json=dict(transcription_vocabulary='x'*1201)).status_code==422
