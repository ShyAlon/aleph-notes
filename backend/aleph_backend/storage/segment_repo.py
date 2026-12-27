from ..monitoring.audit import audited
import json

class SegmentRepository:
    def __init__(self, db): self.db = db
    def list(self, id):
        return self.db.all("""SELECT s.id,s.meeting_id,s.chunk_number,s.start_sec,s.end_sec,s.transcript,s.speaker,s.original_transcript,s.recognition_uncertain,s.speaker_uncertain,s.suppressed_fragment,n.name AS speaker_name
            FROM segments s LEFT JOIN speaker_names n ON s.meeting_id=n.meeting_id AND s.speaker=n.speaker
            WHERE s.meeting_id=? ORDER BY s.start_sec,s.id""", (id,))
    def search(self, query):
        # Group fragments before searching so results match the reading view,
        # including terms split across adjacent recognizer fragments.
        from ..transcription.fragments import reading_rows
        from ..diarization.live import visible_segments
        results=[]
        for meeting in self.db.all('SELECT id,title,ingestion_cleanup,only_speaker FROM meetings ORDER BY start_time DESC'):
            rows=self.list(meeting['id'])
            if meeting['ingestion_cleanup']:
                rows=[r for r in reading_rows(rows) if not r['suppressed_fragment']]
            for row in visible_segments(rows,meeting['only_speaker']):
                if query.casefold() in row['transcript'].casefold():results.append(dict(row,title=meeting['title']))
                if len(results)>=200:return results
        return results
    def reconcile_completed_transcriptions(self, connection):
        """Recover completion flags after an interrupted redundant transcription."""
        candidates = connection.execute("""
            SELECT m.id, h.snapshot_json
            FROM meetings m JOIN processing_history h ON h.id=(
                SELECT id FROM processing_history WHERE meeting_id=m.id ORDER BY id DESC LIMIT 1
            )
            WHERE m.end_time IS NOT NULL AND m.manual_processing=1
              AND m.processing_requested=0 AND m.processing_paused=1
              AND EXISTS (SELECT 1 FROM chunks WHERE meeting_id=m.id AND status='queued')
              AND NOT EXISTS (SELECT 1 FROM chunks WHERE meeting_id=m.id AND status='failed')
              AND EXISTS (
                  SELECT 1 FROM processing_queue WHERE meeting_id=m.id
                  AND stage='transcription' AND state='done' AND created_at<h.created_at
              )
              AND NOT EXISTS (
                  SELECT 1 FROM processing_queue WHERE meeting_id=m.id
                  AND stage='transcription' AND state IN ('queued','paused','running','stopping')
              )
        """).fetchall()
        for candidate in candidates:
            meeting_id = candidate['id']
            snapshot = json.loads(candidate['snapshot_json'])
            archived = {(row['chunk_number'], row['id']) for row in snapshot['segments']}
            chunks = {row['chunk_number'] for row in connection.execute(
                "SELECT chunk_number FROM chunks WHERE meeting_id=? AND status='queued'", (meeting_id,)
            )}
            preserved = {
                row['chunk_number'] for row in connection.execute(
                    'SELECT chunk_number,id FROM segments WHERE meeting_id=?', (meeting_id,)
                ) if (row['chunk_number'], row['id']) in archived
            }
            if chunks <= preserved:
                # Every queued chunk still has text from the earlier completed pass.
                connection.execute("UPDATE chunks SET status='done',error=NULL WHERE meeting_id=? AND status='queued'", (meeting_id,))
                connection.execute('UPDATE meetings SET processing_paused=0 WHERE id=?', (meeting_id,))

    @audited('transcription.commit')
    def complete(self, chunk, segments, accurate=False):
        with self.db.connect() as db:
            # Serialize this existence check with meeting deletion. In-flight inference
            # must never resurrect a deleted meeting or fail its foreign key constraint.
            db.execute("BEGIN IMMEDIATE")
            meeting=db.execute("SELECT ingestion_cleanup FROM meetings WHERE id=?", (chunk['meeting_id'],)).fetchone()
            if not meeting:
                return False
            if accurate:
                original=[dict(r) for r in db.execute('SELECT * FROM segments WHERE meeting_id=? AND chunk_number=?',(chunk['meeting_id'],chunk['chunk_number']))]
                db.execute('INSERT OR IGNORE INTO live_transcript_chunks VALUES(?,?,?)',(chunk['meeting_id'],chunk['chunk_number'],json.dumps(original,ensure_ascii=False)))
            db.execute("DELETE FROM segments WHERE meeting_id=? AND chunk_number=?", (chunk['meeting_id'], chunk['chunk_number']))
            from ..transcription.fragments import clean_segments
            db.execute('INSERT OR REPLACE INTO ingestion_sources VALUES(?,?,?,?)',(chunk['meeting_id'],chunk['chunk_number'],'accurate' if accurate else 'live',json.dumps(segments,ensure_ascii=False)))
            for segment in clean_segments(segments,enabled=bool(meeting['ingestion_cleanup'])):
                start, end, text = segment[:3]
                words = segment[3] if len(segment) > 3 else None
                db.execute("INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,words,recognition_uncertain,speaker,speaker_uncertain,suppressed_fragment) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (chunk['meeting_id'],chunk['chunk_number'],chunk['start_sec']+start,chunk['start_sec']+end,text,json.dumps(words) if words else None,int(segment[4]) if len(segment)>4 else 0,segment[5] if len(segment)>5 else None,int(segment[6]) if len(segment)>6 else 0,int(segment[7])))
            db.execute("UPDATE chunks SET status='done',error=NULL WHERE meeting_id=? AND chunk_number=?", (chunk['meeting_id'],chunk['chunk_number']))
            if accurate:db.execute('UPDATE chunks SET accurate_done=1 WHERE meeting_id=? AND chunk_number=?',(chunk['meeting_id'],chunk['chunk_number']))
        return True
