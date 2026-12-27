import importlib.util
import json
import logging
from threading import Event
import pytest
from aleph_backend.config.logging import configure_logging
from aleph_backend.monitoring.audit import span, emit
from aleph_backend.review.engine import LocalReviewEngine


def rows(folder):
    return [json.loads(line) for line in (folder/'logs/app.log').read_text().splitlines()]


def test_audit_nested_correlation_errors_and_heartbeat(tmp_path):
    configure_logging(tmp_path)
    with span('review.run', review_id='job', meeting_id='meeting'):
        with pytest.raises(ValueError):
            with span('test.inference',heartbeat_seconds=.01):
                Event().wait(.04)
                raise ValueError('secret exception contents')
    events=rows(tmp_path)
    starts=[r for r in events if r['event']=='audit.started']
    assert starts[1]['parent_span_id']==starts[0]['span_id']
    assert all(r.get('review_id')=='job' for r in events)
    assert any(r['event']=='audit.heartbeat' and r['elapsed_seconds']>0 for r in events)
    finished=[r for r in events if r['event']=='audit.finished']
    assert finished[0]['outcome']=='failed' and finished[0]['duration_seconds']>0
    assert finished[1]['outcome']=='completed'
    assert 'secret exception contents' not in (tmp_path/'logs/app.log').read_text()
    emit('audit.after')
    assert 'review_id' not in rows(tmp_path)[-1]


def test_ollama_timings_and_prompt_privacy(tmp_path,monkeypatch):
    configure_logging(tmp_path)
    engine=LocalReviewEngine()
    monkeypatch.setattr(engine,'_request',lambda *a,**kw:dict(done=True,done_reason='stop',response=json.dumps(dict(domain='secret domain',languages=[],entities=[],vocabulary=[])),
        total_duration=5_000_000_000,load_duration=2_000_000_000,prompt_eval_duration=1_000_000_000,eval_duration=2_000_000_000,prompt_eval_count=100,eval_count=40))
    with span('review.section',review_id='job',phase='context',section=3):
        engine.context([dict(id=1,text='private transcript')])
    metrics=next(r for r in rows(tmp_path) if r['event']=='audit.llm_metrics')
    assert metrics['load_duration_seconds']==2 and metrics['eval_tokens_per_second']==20
    assert metrics['review_id']=='job' and metrics['section']==3
    content=(tmp_path/'logs/app.log').read_text()
    assert 'private transcript' not in content and 'secret domain' not in content


def test_report_aggregates_inclusive_operations_and_unfinished_spans(tmp_path):
    from pathlib import Path
    path=Path(__file__).resolve().parents[2]/'scripts/audit-process.py'
    spec=importlib.util.spec_from_file_location('audit_report',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    report=module.summarize([
        dict(event='audit.started',session_id='s',span_id='unfinished',operation='waiting'),
        dict(event='audit.finished',operation='review.section',duration_seconds=2,outcome='completed'),
        dict(event='audit.finished',operation='review.section',duration_seconds=4,outcome='failed'),
        dict(event='audit.checkpoint',cache_hit=True),dict(event='audit.checkpoint',cache_hit=False)])
    assert report['operations'][0]['total_seconds']==6
    assert report['operations'][0]['median_seconds']==3 and report['operations'][0]['failed']==1
    assert report['checkpoint_hits']==report['checkpoint_misses']==1
    assert report['incomplete_spans'][0]['operation']=='waiting'


def test_separate_audit_is_private_rotated_and_excludes_api_polling(tmp_path):
    configure_logging(tmp_path)
    handler=next(h for h in logging.getLogger('aleph_backend').handlers if str(getattr(h,'baseFilename','')).endswith('app.log'))
    handler.maxBytes=512
    logging.getLogger('aleph_backend.main').info('api.request')
    for i in range(80):emit('audit.test',index=i)
    files=[p for p in (tmp_path/'logs').glob('app.log*') if p.name!='app.log.lock']
    assert len(files)==16 and all(p.stat().st_mode & 0o077==0 for p in files)
    assert all(p.stat().st_size<=512 for p in files)
