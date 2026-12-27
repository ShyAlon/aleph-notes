import json
import stat

import pytest
from fastapi.testclient import TestClient

from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.review.cloud import CloudReviewEngine
from aleph_backend.review.engine import Context
from aleph_backend.workers.transcription_worker import TranscriptionWorker
from test_pipeline import Capture, Transcriber


@pytest.mark.parametrize('provider,host,path', [
    ('openai', 'api.openai.com', '/v1/chat/completions'),
    ('deepseek', 'api.deepseek.com', '/chat/completions'),
])
def test_provider_settings_hello_world_and_review(tmp_path, monkeypatch, provider, host, path):
    monkeypatch.setattr(TranscriptionWorker, 'start', lambda self: None)
    monkeypatch.setattr(TranscriptionWorker, 'stop', lambda self: None)
    key = 'secret-test-credential'
    calls = []
    responses = [
        (200, {'choices': [{'message': {'content': 'Hello world'}}]}),
        (429, {'error': {'code': 'insufficient_quota', 'message': key}}),
        (200, {'choices': [{'message': {'content': json.dumps({
            'domain': 'General', 'languages': [], 'entities': [], 'vocabulary': [],
        })}}]}),
    ]

    class Connection:
        def __init__(self, target, timeout):
            assert target == host

        def request(self, method, endpoint, body, headers):
            assert (method, endpoint) == ('POST', path)
            assert headers['Authorization'] == f'Bearer {key}'
            calls.append(json.loads(body))

        def getresponse(self):
            status, body = responses.pop(0)

            class Response:
                def read(self, limit):
                    return json.dumps(body).encode()

            response = Response()
            response.status = status
            return response

        def close(self):
            pass

    monkeypatch.setattr('aleph_backend.review.cloud.http.client.HTTPSConnection', Connection)
    config = Config(data_dir=tmp_path)
    draft = {'review_provider': provider, f'{provider}_model': 'example-model'}
    credentials = {f'{provider}_api_key': key}
    with TestClient(create_app(config, Capture, Transcriber())) as client:
        result = client.post('/settings/review/test', json={**draft, **credentials})
        assert result.status_code == 200
        assert len(calls) == 1
        assert calls[0]['messages'] == [{'role': 'user', 'content': 'Reply with Hello world.'}]
        assert client.get('/settings').json()['review_provider'] == 'ollama'
        saved = client.put('/settings', json={**draft, **credentials})
        assert saved.status_code == 200
        assert key not in saved.text
        invalid = client.post('/settings/review/test', json={**draft, f'{provider}_api_key': [key]})
        assert invalid.status_code == 422 and key not in invalid.text
        assert stat.S_IMODE((tmp_path / 'settings.json').stat().st_mode) == 0o600

    with TestClient(create_app(config, Capture, Transcriber())) as client:
        public = client.get('/settings')
        assert public.json()[f'{provider}_key_saved'] is True
        assert key not in public.text
        error = client.post('/settings/review/test', json=draft)
        assert 'Check billing' in error.text and key not in error.text
        engine = client.app.state.service.reviewer.engine
        assert isinstance(engine, CloudReviewEngine)
        assert engine.generate(Context, 'Find context', {'rows': ['example text']})['domain'] == 'General'
        assert calls[-1]['response_format'] == {'type': 'json_object'}
        assert 'example text' in calls[-1]['messages'][1]['content']
        assert client.put('/settings', json={f'{provider}_api_key': ''}).status_code == 200
        assert client.get('/settings').json()[f'{provider}_key_saved'] is False
        assert key not in (tmp_path / 'settings.json').read_text()
        assert key not in (tmp_path / 'logs' / 'app.log').read_text()


def test_ollama_lists_installed_models_and_tests_selected_model(tmp_path, monkeypatch):
    monkeypatch.setattr(TranscriptionWorker, 'start', lambda self: None)
    monkeypatch.setattr(TranscriptionWorker, 'stop', lambda self: None)
    requests = []

    def request(self, method, path, payload=None, **kwargs):
        requests.append((method, path, payload))
        if method == 'GET':
            return {'models': [{'name': 'gemma3:4b'}, {'name': 'remote:cloud'}]}
        return {'response': 'Hello world'}

    monkeypatch.setattr('aleph_backend.review.engine.LocalReviewEngine._request', request)
    with TestClient(create_app(Config(data_dir=tmp_path), Capture, Transcriber())) as client:
        assert client.get('/settings/review/models').json() == ['gemma3:4b']
        assert client.post('/settings/review/test', json={'review_model': 'gemma3:4b'}).status_code == 200
        assert [call[:2] for call in requests] == [('GET', '/api/tags'), ('POST', '/api/generate')]
        assert requests[-1][2]['model'] == 'gemma3:4b'
