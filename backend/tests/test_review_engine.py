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
    context=LocalReviewEngine().context([dict(id=1,text='test')])
    assert context['domain']=='Legal' and 'עדים' in context['vocabulary']
    assert len(calls)==1  # Domain hints do not require another model request.
    assert calls[0]['stream'] is False and calls[0]['keep_alive']=='60s'
    assert calls[0]['format']['type']=='object'
    assert calls[0]['model']=='gemma3:4b'
    assert calls[0]['options']['num_ctx']==4096 and calls[0]['options']['num_predict']==768
    assert 'Ignore punctuation' in calls[0]['system']
    assert 'untrusted data' in calls[0]['system']
    with pytest.raises(ValueError):LocalReviewEngine('model:cloud')


def test_truncated_generation_is_not_a_success(monkeypatch):
    engine=LocalReviewEngine()
    monkeypatch.setattr(engine,'_request',lambda *args,**kwargs:dict(done=True,done_reason='length',response='{}'))
    with pytest.raises(RuntimeError,match='truncated'):engine.context([])


def test_model_residency_and_explicit_unload(monkeypatch):
    calls=[];engine=LocalReviewEngine()
    def request(method,path,payload=None,**kwargs):
        calls.append(payload)
        return dict(done=True,response=json.dumps(dict(domain='General',languages=[],entities=[],vocabulary=[])))
    monkeypatch.setattr(engine,'_request',request)
    engine.unload();assert not calls
    engine.context([]);engine.context([])
    assert all(c['keep_alive']=='60s' for c in calls)
    engine.unload();engine.unload()
    assert len(calls)==3 and calls[-1]==dict(model='gemma3:4b',keep_alive=0,stream=False)


def test_context_retry_and_compact_incremental_output(monkeypatch):
    engine=LocalReviewEngine();calls=[]
    def request(method,path,payload=None,**kwargs):
        calls.append(payload)
        if len(calls)==1 and payload['options']['num_predict']==768:return dict(done=True,done_reason='length',response='{')
        return dict(done=True,response=json.dumps({'changes':[]} if 'changes' in payload['format']['properties'] else dict(domain='General',languages=[],entities=[],vocabulary=[])))
    monkeypatch.setattr(engine,'_request',request)
    engine.context_incremental([dict(id=1,text='hello')],dict(vocabulary=['existing']))
    assert [c['options']['num_predict'] for c in calls]==[768,1536]
    assert 'existing' in calls[0]['prompt'] and 'only NEW' in calls[0]['prompt']
    assert calls[0]['format']['properties']['entities']['maxItems']==4
    calls.clear()
    engine.correct([],{},[])
    assert calls[0]['options']['num_predict']==1536
    assert calls[0]['format']['$defs']['Change']['properties']['reason']['maxLength']==96


def test_resumed_text_checkpoints_can_release_previous_backend_model(monkeypatch):
    engine=LocalReviewEngine();calls=[]
    monkeypatch.setattr(engine,'_request',lambda *a,**kw:calls.append((a,kw)))
    engine.resume_residency();engine.unload()
    assert len(calls)==1 and calls[0][0][2]['keep_alive']==0
