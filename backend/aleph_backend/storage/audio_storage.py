from pathlib import Path
import shutil
from fastapi import HTTPException

class AudioStorage:
    def __init__(self,db,root):self.db,self.root=db,root
    def summary(self):
        items=[]
        for meeting in self.db.all('SELECT id,title,end_time,diarization_status,accurate_status FROM meetings ORDER BY start_time DESC'):
            folder=self.root/meeting['id']
            size=0
            if folder.is_dir():
                for p in folder.rglob('*'):
                    try:
                        if p.is_file():size+=p.stat().st_size
                    except FileNotFoundError:pass
            protected=meeting['accurate_status'] in ('pending','failed') or not meeting['end_time'] or meeting['diarization_status'] in ('pending','failed') or bool(self.db.all("SELECT 1 FROM chunks WHERE meeting_id=? AND status!='done' LIMIT 1",(meeting['id'],))) or bool(self.db.all("SELECT 1 FROM review_jobs WHERE meeting_id=? AND state IN ('queued','running','paused')",(meeting['id'],)))
            items.append(dict(meeting_id=meeting['id'],title=meeting['title'],bytes=size,protected=bool(protected),can_clean=bool(size and not protected)))
        return dict(total_bytes=sum(i['bytes'] for i in items),reclaimable_bytes=sum(i['bytes'] for i in items if i['can_clean']),meetings=items)
    def clean(self,id=None):
        items=self.summary()['meetings']
        if id is not None:
            items=[m for m in items if m['meeting_id']==id]
            if not items:raise HTTPException(404,'Meeting not found')
            if items[0]['protected']:raise HTTPException(409,'Audio is still needed for recording, processing or review')
        deleted=0
        for item in items:
            if not item['can_clean']:continue
            try:shutil.rmtree(self.root/item['meeting_id'])
            except FileNotFoundError:pass
            except OSError as exc:raise HTTPException(503,'Could not remove retained audio; see filesystem permissions and retry') from exc
            deleted+=item['bytes']
            with self.db.connect() as db:db.execute('UPDATE meetings SET retain_audio=0 WHERE id=?',(item['meeting_id'],))
        return dict(deleted_bytes=deleted,**self.summary())
