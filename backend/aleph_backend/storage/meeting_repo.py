from datetime import datetime, timezone
from uuid import uuid4
from fastapi import HTTPException

def now(): return datetime.now(timezone.utc).isoformat()
class MeetingRepository:
    def __init__(self, db): self.db = db
    def create(self, title, speaker_labels=False, retain_audio=False, transcription_prompt=""):
        meeting = dict(id=str(uuid4()), title=title, start_time=now(), end_time=None, diarization_status='pending' if speaker_labels else 'disabled', diarization_error=None, retain_audio=int(retain_audio), transcription_prompt=transcription_prompt)
        with self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            meeting['sort_order']=db.execute('SELECT COALESCE(MIN(sort_order),0)-1 AS position FROM meetings').fetchone()['position']
            db.execute("INSERT INTO meetings(id,title,start_time,end_time,diarization_status,diarization_error,retain_audio,sort_order,transcription_prompt) VALUES(:id,:title,:start_time,:end_time,:diarization_status,:diarization_error,:retain_audio,:sort_order,:transcription_prompt)", meeting)
        return meeting
    def end(self, id):
        with self.db.connect() as db: db.execute("UPDATE meetings SET end_time=? WHERE id=?", (now(), id))
    def list(self): return self.db.all("SELECT * FROM meetings ORDER BY sort_order,start_time DESC,id")
    def reorder(self,ids):
        if len(ids)!=len(set(ids)):raise HTTPException(422,'Duplicate session IDs')
        with self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing={r['id'] for r in db.execute('SELECT id FROM meetings')}
            if set(ids)!=existing:raise HTTPException(409,'Session list changed; refresh and reorder again')
            for position,id in enumerate(ids):db.execute('UPDATE meetings SET sort_order=? WHERE id=?',(position,id))
        return self.list()
    def get(self, id):
        rows = self.db.all("SELECT * FROM meetings WHERE id=?", (id,))
        return rows[0] if rows else None
    def rename(self, id, title):
        with self.db.connect() as db:
            db.execute("UPDATE meetings SET title=? WHERE id=?", (title, id))
        return self.get(id)
    def save_notes(self, id, notes):
        with self.db.connect() as db:
            updated = db.execute('UPDATE meetings SET notes=? WHERE id=?', (notes, id))
            if not updated.rowcount:
                raise HTTPException(404, 'Meeting not found')
            return dict(db.execute('SELECT * FROM meetings WHERE id=?', (id,)).fetchone())

    def delete(self, id):
        with self.db.connect() as db:
            db.execute("DELETE FROM review_batch_items WHERE meeting_id=?", (id,))
            db.execute("DELETE FROM segments WHERE meeting_id=?", (id,))
            db.execute("DELETE FROM chunks WHERE meeting_id=?", (id,))
            db.execute("DELETE FROM meetings WHERE id=?", (id,))
