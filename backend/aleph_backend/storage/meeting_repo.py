from datetime import datetime, timezone
from uuid import uuid4

def now(): return datetime.now(timezone.utc).isoformat()
class MeetingRepository:
    def __init__(self, db): self.db = db
    def create(self, title, speaker_labels=False, retain_audio=False):
        meeting = dict(id=str(uuid4()), title=title, start_time=now(), end_time=None, diarization_status='pending' if speaker_labels else 'disabled', diarization_error=None, retain_audio=int(retain_audio))
        with self.db.connect() as db:
            db.execute("INSERT INTO meetings(id,title,start_time,end_time,diarization_status,diarization_error,retain_audio) VALUES(:id,:title,:start_time,:end_time,:diarization_status,:diarization_error,:retain_audio)", meeting)
        return meeting
    def end(self, id):
        with self.db.connect() as db: db.execute("UPDATE meetings SET end_time=? WHERE id=?", (now(), id))
    def list(self): return self.db.all("SELECT * FROM meetings ORDER BY start_time DESC")
    def get(self, id):
        rows = self.db.all("SELECT * FROM meetings WHERE id=?", (id,))
        return rows[0] if rows else None
    def rename(self, id, title):
        with self.db.connect() as db:
            db.execute("UPDATE meetings SET title=? WHERE id=?", (title, id))
        return self.get(id)
    def delete(self, id):
        with self.db.connect() as db:
            db.execute("DELETE FROM segments WHERE meeting_id=?", (id,))
            db.execute("DELETE FROM chunks WHERE meeting_id=?", (id,))
            db.execute("DELETE FROM meetings WHERE id=?", (id,))
