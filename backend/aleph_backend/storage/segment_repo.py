import json

class SegmentRepository:
    def __init__(self, db): self.db = db
    def list(self, id):
        return self.db.all("""SELECT s.id,s.meeting_id,s.chunk_number,s.start_sec,s.end_sec,s.transcript,s.speaker,s.original_transcript,n.name AS speaker_name
            FROM segments s LEFT JOIN speaker_names n ON s.meeting_id=n.meeting_id AND s.speaker=n.speaker
            WHERE s.meeting_id=? ORDER BY s.start_sec,s.id""", (id,))
    def search(self, query):
        # instr performs literal Unicode substring matching, including Hebrew.
        return self.db.all("""SELECT s.id,s.meeting_id,s.chunk_number,s.start_sec,s.end_sec,s.transcript,s.speaker,s.original_transcript,n.name AS speaker_name,m.title FROM segments s JOIN meetings m ON m.id=s.meeting_id
            LEFT JOIN speaker_names n ON s.meeting_id=n.meeting_id AND s.speaker=n.speaker
            WHERE instr(lower(s.transcript), lower(?))>0 ORDER BY m.start_time DESC,s.start_sec LIMIT 200""", (query,))
    def complete(self, chunk, segments):
        with self.db.connect() as db:
            # Serialize this existence check with meeting deletion. In-flight inference
            # must never resurrect a deleted meeting or fail its foreign key constraint.
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM meetings WHERE id=?", (chunk['meeting_id'],)).fetchone():
                return False
            db.execute("DELETE FROM segments WHERE meeting_id=? AND chunk_number=?", (chunk['meeting_id'], chunk['chunk_number']))
            for segment in segments:
                start, end, text = segment[:3]
                words = segment[3] if len(segment) > 3 else None
                db.execute("INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,words) VALUES(?,?,?,?,?,?)",
                    (chunk['meeting_id'],chunk['chunk_number'],chunk['start_sec']+start,chunk['start_sec']+end,text,json.dumps(words) if words else None))
            db.execute("UPDATE chunks SET status='done',error=NULL WHERE meeting_id=? AND chunk_number=?", (chunk['meeting_id'],chunk['chunk_number']))
        return True
