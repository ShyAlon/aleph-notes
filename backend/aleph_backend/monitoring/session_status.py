"""Cheap sidebar snapshots: persisted phase counters plus current worker activity."""

def _phase_status(meeting, counts, job, worker):
    total = sum(counts.get(key,0) for key in ('done','queued','failed'))
    done = counts.get('done', 0)
    active = worker.current_meeting == meeting['id']
    def status(state, label, detail, completed=None, maximum=None, bar=True):
        progress = min(1., max(0., completed / maximum)) if maximum and completed is not None else None
        return dict(state=state, label=label, detail=detail, progress=progress, shows_progress=bar)
    if meeting['end_time'] is None:
        return status('recording', 'Recording', f"Recording audio. {done} of {total} captured chunks transcribed." + (f" {counts.get('_speakers_done',0)} chunks have speaker labels; transcription takes priority." if meeting.get('live_speakers') else ''), bar=False)
    if counts.get('_queue_state') in ('queued','paused') and not active:
        state = counts['_queue_state']
        stage = {'transcription': 'Transcription', 'accurate': 'Refinement',
                 'speakers': 'Speaker Identification', 'review': 'Review'}.get(counts['_queue_stage'], 'Processing')
        detail = 'Resume this queued task to let it start.' if state == 'paused' else 'Waiting to start. Uses the meeting context when processing starts.'
        if total and done == total and counts['_queue_stage'] != 'transcription':
            detail = 'Transcription complete. ' + detail
        return status(state, f'{state.capitalize()} · {stage}', detail, bar=False)
    if meeting.get('manual_processing') and not meeting.get('processing_requested') and counts.get('queued',0):
        return status('saved', 'Ready to Transcribe', 'Audio saved. Edit lecture context, then choose Transcribe from meeting actions.', bar=False)
    unfinished = meeting.get('accurate_status')=='pending' or counts.get('queued', 0) or meeting['diarization_status'] == 'pending' or (job and job['state'] in ('queued','running','paused'))
    if unfinished and meeting.get('processing_paused'):
        return status('paused', 'Pausing' if active else 'Paused', 'Saving the current processing boundary.' if active else 'Processing paused. Resume processing to continue from saved work.', job['completed'] if job else done, job['total'] if job else total)
    if counts.get('queued', 0):
        detail = f'{done} of {total} audio chunks transcribed.'
        if not active: detail += ' Waiting for the processing worker.'
        if worker.memory_status.get('stage') == 'transcription' and worker.memory_status.get('paused'):
            detail += ' ' + (worker.memory_status.get('reason') or '')
        return status('transcription', 'Transcribing' if active else 'Waiting to Transcribe', detail, done, total)
    if counts.get('failed', 0):
        return status('failed', 'Transcription Failed', f"{counts['failed']} audio chunks failed. Open the session to retry.", done, total)
    if meeting.get('live_speakers') and counts.get('_speakers_done',0)<total and not counts.get('_speakers_failed',0):
        return status('speakers','Speaker Identification' if active else 'Waiting for Speaker Chunks',
            f"{counts.get('_speakers_done',0)} of {total} chunks labeled. Stable session voice matching; uncertain speech stays visible.",counts.get('_speakers_done',0),total)
    if meeting.get('accurate_status') in ('pending','failed'):
        if meeting['accurate_status']=='failed':
            return status('failed','Accurate Pass Failed',meeting.get('accurate_error') or 'Live transcript preserved. Retry the accurate pass.',counts.get('_accurate_done',0),total)
        return status('accurate','Accurate Transcription' if active else 'Waiting for Accurate Pass',
            f"{counts.get('_accurate_done',0)} of {total} chunks refined with beam size 5 and two-second audio overlap. Live transcript preserved.",counts.get('_accurate_done',0),total)
    if meeting['diarization_status'] == 'pending':
        snapshot = worker.speaker_progress if active else None
        detail = 'Identifying speakers.' if active else 'Waiting for speaker identification; live recording takes priority.'
        if not active and worker.memory_status.get('stage') == 'diarization' and worker.memory_status.get('paused'):
            detail += ' ' + (worker.memory_status.get('reason') or '')
        if snapshot:
            step, completed, maximum = snapshot
            detail += f' Current step: {step.replace("_", " ")}.'
            if maximum and completed is not None: detail += f' {completed} of {maximum} batches completed.'
            return status('speakers', 'Speaker Identification', detail, completed, maximum)
        return status('speakers', 'Speaker Identification' if active else 'Waiting for Speakers', detail)
    if meeting['diarization_status'] == 'failed':
        return status('failed', 'Speaker Identification Failed', meeting.get('diarization_error') or 'Open the session to retry speaker identification.', bar=False)
    if job:
        state = job['state']
        if state in ('running', 'queued'):
            labels = {'context':'Entity Resolution', 'correction':'Reviewing', 'audio':'Audio Recheck', 'validation':'Preparing Review', 'ready':'Preparing Review'}
            label = labels.get(job['phase'], 'Waiting for Review') if state == 'running' else 'Waiting for Review'
            detail = label + ': ' + (job.get('message') or 'Processing saved transcript sections.')
            if job['total']: detail += f" ({job['completed']} of {job['total']} in this phase)"
            return status('review', label, detail, job['completed'], job['total'])
        if state == 'ready':
            return status('ready', 'Suggestions Ready', 'Review completed. Open the session to inspect and accept suggestions.', 1, 1)
        if state in ('failed','blocked','cancelled','paused'):
            return status(state, {'failed':'Review Failed','blocked':'Review Blocked','cancelled':'Review Cancelled','paused':'Review Paused'}[state], job.get('error') or job.get('message') or 'Open the session to resume or retry.', job['completed'], job['total'])
    if not total:
        return status('empty', 'No Audio', 'No captured audio chunks are available for this session.', bar=False)
    return status('transcribed', 'Transcribed', 'Transcription complete. Ready for manual review.', 1, 1)


def session_status(meeting, counts, job, worker):
    result=_phase_status(meeting,counts,job,worker)
    active=worker.current_meeting==meeting['id']
    stage=getattr(worker,'current_stage',None) if active else None
    total=sum(counts.get(key,0) for key in ('done','queued','failed'))
    completed=None;maximum=None;unit=None;phase_text=None;step_text=None
    phase=job['phase'] if job else None
    review_labels={'context':'Entity Resolution','correction':'Reviewing','audio':'Audio Recheck','validation':'Preparing Review'}
    labels={'transcription':'Transcribing','accurate':'Accurate Transcription','live_speakers':'Speaker Identification','diarization':'Speaker Identification','review':review_labels.get(phase,'Preparing Review')}
    # The actual worker wins over pending later phases in the same session.
    kind=stage
    if not kind:
        if result['state']=='transcription':kind='transcription'
        elif result['state']=='accurate':kind='accurate'
        elif result['state']=='speakers':kind='live_speakers' if meeting.get('live_speakers') else 'diarization'
        elif result['state']=='review' or (result['state'] in ('paused','blocked','cancelled') and job):kind='review'
        elif result['state']=='paused':
            kind='live_speakers' if meeting.get('live_speakers') and counts.get('_speakers_done',0)<total else 'accurate' if meeting.get('accurate_status')=='pending' else 'transcription'
        elif result['state']=='recording' and not active:kind=None
    if kind=='review' and job:
        completed,maximum,unit=job['completed'],job['total'],'sections'
        if phase in review_labels:phase_text=f"Phase {list(review_labels).index(phase)+1} out of 4"
        if phase=='audio':unit='passages'
        if phase=='validation':unit='steps'
    elif kind in ('transcription','accurate','live_speakers'):
        completed=counts.get({'transcription':'done','accurate':'_accurate_done','live_speakers':'_speakers_done'}[kind],0)
        maximum=total;unit='chunks'
    snapshot=worker.speaker_progress if active and kind in ('diarization','live_speakers') else None
    if snapshot:
        name,done,number=snapshot
        step_label={'segmentation':'Finding speech turns','embeddings':'Matching voices','clustering':'Grouping speakers','discrete_diarization':'Assigning speaker labels'}.get(name,name.replace('_',' ').capitalize())
        if kind=='diarization':
            completed,maximum,unit=done,number,'batches'
            phase_text=step_label
        else:
            step_text=step_label+(f" · {done} out of {number} batches" if number and done is not None else '')
    if completed is not None:completed=max(0,min(completed,maximum)) if maximum else max(0,completed)
    counter=f"{completed} out of {maximum} {unit} completed" if maximum and completed is not None else None
    operation=labels.get(kind,result['label'])
    if active and kind:
        if result['state'] not in ('recording','paused'):
            result['label']=operation
            result['state']='review' if kind=='review' else 'speakers' if kind in ('diarization','live_speakers') else kind
        if kind=='review' and job:result['detail']=job.get('message') or operation
        result['shows_progress']=result['state']!='recording'
        result['progress']=completed/maximum if maximum and completed is not None else None
    if maximum and completed is not None:result['progress']=completed/maximum
    if result['state'] in ('ready','transcribed','empty'):result['shows_progress']=False
    result.update(is_active=active,activity_label=operation if active else None,completed=completed,total=maximum,
                  progress_text=counter,phase_text=phase_text,step_text=step_text,
                  progress_pending='Waiting for progress from the speaker model' if active and kind=='diarization' and counter is None else None)
    return result


def sidebar_meetings(service):
    from types import SimpleNamespace
    activity=getattr(service.worker,'activity',None)
    worker=SimpleNamespace(current_meeting=activity['meeting_id'] if activity else None,
        current_stage=activity['stage'] if activity else None,
        speaker_progress=activity.get('speaker_progress') if activity else None,
        memory_status=dict(service.worker.memory_status))
    counts = {}
    for row in service.db.all('SELECT meeting_id,status,COUNT(*) AS n FROM chunks GROUP BY meeting_id,status'):
        counts.setdefault(row['meeting_id'], {})[row['status']] = row['n']
    for row in service.db.all('SELECT meeting_id,SUM(accurate_done) AS n FROM chunks GROUP BY meeting_id'):
        counts.setdefault(row['meeting_id'],{})['_accurate_done']=row['n']
    for row in service.db.all("SELECT meeting_id,SUM(live_speaker_status='done') AS done,SUM(live_speaker_status='failed') AS failed FROM chunks GROUP BY meeting_id"):
        counts.setdefault(row['meeting_id'],{}).update(_speakers_done=row['done'],_speakers_failed=row['failed'])
    for row in service.db.all("SELECT meeting_id,stage,state FROM processing_queue WHERE state IN ('queued','running','paused') ORDER BY (state='running') DESC,position,rowid"):
        current=counts.setdefault(row['meeting_id'],{})
        if '_queue_state' not in current:current.update(_queue_state=row['state'],_queue_stage=row['stage'])
    jobs = {row['meeting_id']: row for row in service.db.all('SELECT meeting_id,state,phase,completed,total,message,error FROM review_jobs')}
    return [dict(m, processing=session_status(m, counts.get(m['id'], {}), jobs.get(m['id']), worker)) for m in service.meetings.list()]
