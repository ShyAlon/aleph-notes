import importlib.util
from pathlib import Path
from types import SimpleNamespace
import pytest
import huggingface_hub
from huggingface_hub.errors import GatedRepoError, HfHubHTTPError


def module():
    path=Path(__file__).resolve().parents[2]/'scripts/setup-speakers.py'
    spec=importlib.util.spec_from_file_location('speaker_setup',path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result


def test_denied_access_prevents_download_and_gives_instructions(tmp_path,monkeypatch):
    calls=[]
    class API:
        def auth_check(self,*args,**kwargs): raise GatedRepoError('denied',response=SimpleNamespace(status_code=403,headers={},request=None))
    monkeypatch.setattr(huggingface_hub,'HfApi',API)
    monkeypatch.setattr(huggingface_hub,'snapshot_download',lambda *args,**kwargs:calls.append('download'))
    with pytest.raises(SystemExit) as error: module().download_speaker_model(tmp_path/'model','private-token')
    assert 'SAME account' in str(error.value)
    assert '--no-speakers' in str(error.value)
    assert 'private-token' not in str(error.value)
    assert not calls and not (tmp_path/'model').exists()


def test_success_checks_permissions_before_download(tmp_path,monkeypatch):
    calls=[]
    class API:
        def auth_check(self,*args,**kwargs): calls.append(('access',kwargs['token']))
    monkeypatch.setattr(huggingface_hub,'HfApi',API)
    monkeypatch.setattr(huggingface_hub,'snapshot_download',lambda *args,**kwargs:calls.append(('download',kwargs['token'])))
    module().download_speaker_model(tmp_path/'model','token')
    assert calls==[('access','token'),('download','token')]


def test_invalid_token_message_has_no_raw_exception_or_secret(tmp_path,monkeypatch):
    class API:
        def auth_check(self,*args,**kwargs):
            raise HfHubHTTPError('secret-token',response=SimpleNamespace(status_code=401,headers={},request=None))
    monkeypatch.setattr(huggingface_hub,'HfApi',API)
    with pytest.raises(SystemExit) as error: module().download_speaker_model(tmp_path/'model','secret-token')
    assert '401' in str(error.value) and 'valid read token' in str(error.value)
    assert 'secret-token' not in str(error.value)
