"""Content-free progress from pyannote; never retain model artifacts."""
from time import monotonic
from ..monitoring.audit import emit


class SpeakerProgress:
    def __init__(self,clock=monotonic,check=None,callback=None):
        self.callback=callback
        self.clock=clock
        self.check=check
        self.step=None
        self.started=0.
        self.last_emitted=float('-inf')

    def __call__(self,step,artifact=None,total=None,completed=None,**unused):
        if self.check:self.check()
        now=self.clock()
        changed=step!=self.step
        if changed:
            self.step=step;self.started=now;self.last_emitted=float('-inf')
            emit('audit.model_stage',model_step=str(step)[:40])
            if self.callback:self.callback(str(step),None,None)
        if total is None or completed is None:return
        if total<=0:return
        completed=max(0,min(completed,total))
        if now-self.last_emitted<5 and completed<total:return
        self.last_emitted=now
        if self.callback:self.callback(str(step),completed,total)
        emit('audit.model_progress',model_step=str(step)[:40],completed=completed,total=total,
             step_elapsed_seconds=round(now-self.started,3))
