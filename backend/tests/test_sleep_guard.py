import os
from types import SimpleNamespace
import pytest
from aleph_backend.monitoring.sleep_guard import ProcessingSleepGuard,external_power


class Child:
    def __init__(self):self.returncode=None;self.terminated=0;self.killed=0
    def poll(self):return self.returncode
    def terminate(self):self.terminated+=1;self.returncode=0
    def kill(self):self.killed+=1;self.returncode=-9
    def wait(self,timeout):return self.returncode


def fake_guard():
    power=[True];now=[0.];calls=[];children=[]
    def launch(argv,**kwargs):
        calls.append((argv,kwargs));child=Child();children.append(child);return child
    guard=ProcessingSleepGuard(powered=lambda:power[0],launch=launch,platform='darwin',clock=lambda:now[0])
    return guard,power,now,calls,children


def test_ac_only_lease_does_not_prevent_display_sleep_and_is_parent_bound():
    g,p,now,calls,children=fake_guard()
    g.set_processing(True);g.set_processing(True);g.sync_power()
    assert len(calls)==1 and calls[0][0]==['/usr/bin/caffeinate','-s','-w',str(os.getpid())]
    assert calls[0][1]['start_new_session'] and calls[0][1]['close_fds']
    assert g.status()['active']
    g.set_processing(False)
    assert children[0].terminated==1 and not g.status()['active']
    g.close()


def test_unplug_during_long_work_releases_and_replug_resumes():
    g,p,now,calls,children=fake_guard()
    g.set_processing(True)
    p[0]=False;g.sync_power()
    assert g.status()['processing'] and not g.status()['active'] and not g.status()['on_ac']
    assert children[0].terminated==1
    p[0]=True;g.sync_power()
    assert len(calls)==2 and g.status()['active']
    g.close();g.close();g.set_processing(True)
    assert len(calls)==2 and children[1].terminated==1


def test_battery_work_never_launches_assertion():
    g,p,now,calls,children=fake_guard();p[0]=False
    g.set_processing(True)
    assert not calls and not g.status()['active']


def test_launch_failure_is_visible_and_throttled_then_recovers():
    now=[0.];calls=[]
    def failed(*args,**kwargs):calls.append(1);raise OSError('unavailable')
    g=ProcessingSleepGuard(powered=lambda:True,launch=failed,platform='darwin',clock=lambda:now[0])
    g.set_processing(True);g.sync_power()
    assert len(calls)==1 and g.status()['error'] and not g.status()['active']
    now[0]=31;g.sync_power();assert len(calls)==2
    g.launch=lambda *args,**kwargs:Child()
    now[0]=62;g.sync_power()
    assert g.status()['active'] and g.status()['error'] is None
    g.close()


def test_unexpected_exit_retries_without_spinning():
    g,p,now,calls,children=fake_guard();g.set_processing(True)
    children[0].returncode=1;g.sync_power();g.sync_power()
    assert len(calls)==1 and g.status()['error']
    now[0]=31;g.sync_power();assert len(calls)==2
    g.close()


def test_failed_power_query_does_not_block_processing_or_keep_assertion():
    g,p,now,calls,children=fake_guard();g.set_processing(True)
    def failed():raise OSError('unknown source')
    g.powered=failed;g.sync_power()
    assert g.status()['error'] and not g.status()['active']
    g.set_processing(False);assert g.status()['error'] is None


def test_other_platforms_do_not_launch_or_query_power():
    def never(*args,**kwargs):raise AssertionError('Must be macOS only')
    g=ProcessingSleepGuard(powered=never,launch=never,platform='linux')
    g.set_processing(True);g.close()
    assert not g.status()['supported']


def test_power_source_handles_desktops_and_battery(monkeypatch):
    import psutil
    monkeypatch.setattr(psutil,'sensors_battery',lambda:None)
    assert external_power()
    monkeypatch.setattr(psutil,'sensors_battery',lambda:SimpleNamespace(power_plugged=False))
    assert not external_power()


def test_worker_holds_across_chunks_and_releases_when_idle(tmp_path):
    from aleph_backend.storage.database import Database
    from aleph_backend.storage.meeting_repo import MeetingRepository
    from aleph_backend.storage.segment_repo import SegmentRepository
    from aleph_backend.workers.transcription_worker import TranscriptionWorker
    db=Database(tmp_path/'notes.sqlite3');meetings=MeetingRepository(db)
    m=meetings.create('processing');meetings.end(m['id'])
    with db.connect() as sql:
        for i in range(2):sql.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path) VALUES(?,?,?,1,?)",(m['id'],i,i,str(tmp_path/f'{i}.wav')))
    guard,p,now,calls,children=fake_guard()
    class ASR:
        def transcribe(self,path):assert guard.status()['active'];return [(0,1,'text')]
    worker=TranscriptionWorker(db,SegmentRepository(db),ASR(),sleep_guard=guard)
    assert worker.step() and worker.step()
    assert len(calls)==1 # no gap between queued operations
    assert not worker.step()
    assert not guard.status()['active']


def test_review_has_assertion_and_power_monitor_runs_inside_blocking_call(tmp_path,monkeypatch):
    from threading import Event,Thread
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from aleph_backend.config.config import Config
    from aleph_backend.workers.transcription_worker import TranscriptionWorker
    from test_pipeline import Capture,Transcriber,wait
    from test_manual_review import Engine,ready
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    entered,release=Event(),Event()
    guard,p,now,calls,children=fake_guard()
    class Gated(Engine):
        def context(self,rows):
            assert guard.status()['active'];entered.set();assert release.wait(5)
            return super().context(rows)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Gated())) as client:
        id=ready(client);s=client.app.state.service;s.worker.sleep_guard=guard
        s.reviewer.start(id)
        thread=Thread(target=s.worker.step);thread.start()
        try:
            assert entered.wait(2)
            p[0]=False;wait(lambda:not guard.status()['active'])
            p[0]=True;wait(lambda:guard.status()['active'])
        finally:release.set();thread.join(5)
        assert not thread.is_alive() and s.reviewer.status(id)['state']=='ready'
        s.worker.step();assert not guard.status()['active']
        assert client.get('/health').json()['sleep_prevention']['active'] is False
        guard.close()
