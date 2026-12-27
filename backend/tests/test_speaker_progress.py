from aleph_backend.diarization.progress import SpeakerProgress


def test_speaker_progress_is_throttled_and_excludes_audio_artifacts(monkeypatch):
    now=[0.];events=[]
    monkeypatch.setattr('aleph_backend.diarization.progress.emit',lambda event,**fields:events.append((event,fields)))
    progress=SpeakerProgress(clock=lambda:now[0])
    progress('segmentation',{'private':'audio'},total=100,completed=0)
    now[0]=1;progress('segmentation',object(),total=100,completed=1)
    assert len(events)==2
    now[0]=6;progress('segmentation',object(),total=100,completed=10)
    assert events[-1][1]['step_elapsed_seconds']==6
    now[0]=7;progress('segmentation',object(),total=100,completed=100)
    assert events[-1][1]['completed']==100
    progress('embeddings',object(),total=50,completed=0)
    assert events[-1][1]['step_elapsed_seconds']==0
    assert 'private' not in str(events)
