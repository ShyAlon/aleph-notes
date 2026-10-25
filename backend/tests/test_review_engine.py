import json
import pytest
from aleph_backend.review.engine import LocalReviewEngine,Context


def test_review_uses_loopback_no_stream_and_structured_validation(monkeypatch):
    calls=[]
    payload=dict(domain='Legal',languages=['Hebrew'],entities=[],vocabulary=['ראיות'])
    class Response:
        status=200
        def read(self,n):return json.dumps(dict(done=True,response=json.dumps(payload))).encode()
    class Connection:
        def __init__(self,host,port,timeout):assert host=='127.0.0.1' and port==11434
        def request(self,*args,**kwargs):calls.append(json.loads(kwargs['body']))
        def getresponse(self):return Response()
        def close(self):pass
    monkeypatch.setattr('aleph_backend.review.engine.http.client.HTTPConnection',Connection)
    assert LocalReviewEngine().context([dict(id=1,text='test')])['domain']=='Legal'
    assert calls[0]['stream'] is False and calls[0]['keep_alive']==0
    assert calls[0]['format']['type']=='object'
    assert 'untrusted data' in calls[0]['system']
    with pytest.raises(ValueError):LocalReviewEngine('model:cloud')


def test_truncated_generation_is_not_a_success(monkeypatch):
    engine=LocalReviewEngine()
    monkeypatch.setattr(engine,'_request',lambda *args,**kwargs:dict(done=True,done_reason='length',response='{}'))
    with pytest.raises(RuntimeError,match='truncated'):engine.context([])
