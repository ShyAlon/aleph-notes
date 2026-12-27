from types import SimpleNamespace
from aleph_backend.monitoring.session_status import session_status


def snapshot(**changes):
    meeting = dict(id='m', end_time='ended', processing_paused=0, diarization_status='done')
    meeting.update(changes)
    worker = SimpleNamespace(current_meeting=None, speaker_progress=None, memory_status={})
    return meeting, worker


def test_recording_has_no_bar_even_with_review():
    m,w = snapshot(end_time=None)
    result = session_status(m, {'done':2,'queued':1}, None,w)
    assert result['state']=='recording' and not result['shows_progress']
    assert '2 of 3' in result['detail']


def test_transcription_waiting_and_running():
    m,w = snapshot()
    result = session_status(m, {'done':2,'queued':2},None,w)
    assert result['progress']==.5 and result['label']=='Waiting to Transcribe'
    w.current_meeting='m'
    assert session_status(m,{'queued':2},None,w)['label']=='Transcribing'


def test_speakers_live_subphase():
    m,w = snapshot(diarization_status='pending')
    w.current_meeting='m'; w.speaker_progress=('embeddings',3,10)
    result=session_status(m, {'done':2},None,w)
    assert result['progress']==.3 and 'embeddings' in result['detail'] and '3 of 10' in result['detail']


def test_review_phases_and_pause():
    m,w=snapshot()
    job=dict(state='running',phase='context',completed=3,total=8,message='Scanning context',error=None)
    result=session_status(m,{'done':2},job,w)
    assert result['label']=='Entity Resolution' and result['progress']==3/8
    job['phase']='correction'
    assert session_status(m,{},job,w)['label']=='Reviewing'
    m['processing_paused']=1
    assert session_status(m,{},job,w)['state']=='paused'


def test_failures_ready_and_empty():
    m,w=snapshot()
    assert session_status(m,{'failed':1},None,w)['state']=='failed'
    job=dict(state='blocked',phase='context',completed=0,total=0,message='Waiting',error='Insufficient memory')
    assert session_status(m,{},job,w)['detail']=='Insufficient memory'
    job['state']='ready'
    assert session_status(m,{},job,w)['progress']==1
    assert session_status(m,{'done':1},None,w)['label']=='Transcribed'
    assert session_status(m,{},None,w)['label']=='No Audio'


def test_active_review_wins_over_pending_later_phases():
    m,w=snapshot(accurate_status='pending',diarization_status='pending')
    w.current_meeting='m';w.current_stage='review'
    job=dict(state='running',phase='context',completed=92,total=131,message='Analyzing section 93',error=None)
    result=session_status(m,{'done':20,'_accurate_done':2},job,w)
    assert result['is_active'] and result['label']=='Entity Resolution'
    assert result['progress_text']=='92 out of 131 sections completed'
    assert result['phase_text']=='Phase 1 out of 4' and result['progress']==92/131


def test_recording_shows_actual_background_operation_without_bar():
    m,w=snapshot(end_time=None,live_speakers=1)
    w.current_meeting='m';w.current_stage='live_speakers';w.speaker_progress=('embeddings',4,10)
    result=session_status(m,{'done':6,'queued':1,'_speakers_done':2},None,w)
    assert result['label']=='Recording' and result['is_active'] and not result['shows_progress']
    assert result['activity_label']=='Speaker Identification'
    assert result['progress_text']=='2 out of 7 chunks completed'
    assert result['step_text']=='Matching voices · 4 out of 10 batches'


def test_only_actual_worker_session_is_active():
    m,w=snapshot();w.current_meeting='another';w.current_stage='review'
    job=dict(state='queued',phase='correction',completed=3,total=10,message='Waiting',error=None)
    result=session_status(m,{'done':4},job,w)
    assert not result['is_active'] and result['activity_label'] is None
    assert result['progress_text']=='3 out of 10 sections completed'
    assert result['label']=='Waiting for Review'


def test_speaker_substep_counter_and_unknown_total_are_honest():
    m,w=snapshot(diarization_status='pending');w.current_meeting='m';w.current_stage='diarization'
    w.speaker_progress=('embeddings',353,502)
    result=session_status(m,{'done':179},None,w)
    assert result['progress_text']=='353 out of 502 batches completed'
    assert result['phase_text']=='Matching voices'
    w.speaker_progress=None
    result=session_status(m,{'done':179},None,w)
    assert result['is_active'] and result['progress'] is None and result['progress_text'] is None
    assert result['progress_pending']


def test_accurate_counter_and_completed_rows_have_no_fake_counter():
    m,w=snapshot(accurate_status='pending');w.current_meeting='m';w.current_stage='accurate'
    result=session_status(m,{'done':8,'_accurate_done':3},None,w)
    assert result['progress_text']=='3 out of 8 chunks completed' and result['progress']==3/8
    w.current_meeting=None;m['accurate_status']='done'
    result=session_status(m,{'done':8,'_accurate_done':8},None,w)
    assert result['progress_text'] is None and not result['shows_progress'] and not result['is_active']


def test_paused_counter_matches_bar_in_accurate_phase():
    m,w=snapshot(accurate_status='pending',processing_paused=1)
    result=session_status(m,{'done':8,'_accurate_done':3},None,w)
    assert not result['is_active'] and result['label']=='Paused'
    assert result['progress']==3/8 and result['progress_text']=='3 out of 8 chunks completed'


def test_sidebar_reads_one_consistent_worker_activity_snapshot(tmp_path):
    from aleph_backend.storage.database import Database
    from aleph_backend.storage.meeting_repo import MeetingRepository
    from aleph_backend.monitoring.session_status import sidebar_meetings
    db=Database(tmp_path/'notes.sqlite3');meetings=MeetingRepository(db)
    first=meetings.create('first');meetings.end(first['id'])
    second=meetings.create('second');meetings.end(second['id'])
    with db.connect() as sql:
        sql.execute("INSERT INTO review_jobs(id,meeting_id,state,phase,completed,total,message) VALUES('job',?,'running','correction',2,7,'Checking section 3')",(second['id'],))
    # Mutable compatibility fields can already describe a different boundary;
    # the sidebar must consistently use the one published activity dictionary.
    worker=SimpleNamespace(activity=dict(meeting_id=second['id'],stage='review',speaker_progress=None),
        current_meeting=first['id'],current_stage='transcription',speaker_progress=('embeddings',1,5),memory_status={})
    rows=sidebar_meetings(SimpleNamespace(db=db,meetings=meetings,worker=worker))
    active=[row for row in rows if row['processing']['is_active']]
    assert len(active)==1 and active[0]['id']==second['id']
    assert active[0]['processing']['progress_text']=='2 out of 7 sections completed'
    assert active[0]['processing']['phase_text']=='Phase 2 out of 4'


def test_selected_batch_review_is_the_job_actually_run(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from aleph_backend.config.config import Config
    from aleph_backend.workers.transcription_worker import TranscriptionWorker
    from test_pipeline import Capture,Transcriber
    from test_manual_review import Engine,ready
    monkeypatch.setattr(TranscriptionWorker,'start',lambda self:None)
    monkeypatch.setattr(TranscriptionWorker,'stop',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Engine())) as client:
        first=ready(client);second=ready(client);s=client.app.state.service
        s.reviewer.start(first);job=s.reviewer.start(second)
        with s.db.connect() as sql:
            sql.execute("INSERT INTO review_batches(id,state,created_at,message) VALUES('batch','running','now','Reviewing')")
            sql.execute("INSERT INTO review_batch_items(batch_id,meeting_id,title,state,review_id) VALUES('batch',?,'session','running',?)",(second,job['id']))
        seen=[]
        s.reviewer.run=lambda current:seen.append((current['meeting_id'],dict(s.worker.activity)))
        assert s.worker.step()
        assert seen[0][0]==second and seen[0][1]['meeting_id']==second
        assert s.worker.activity is None
