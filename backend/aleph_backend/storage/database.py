import sqlite3
from time import monotonic
from ..monitoring.audit import emit
from contextlib import contextmanager

class Database:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS meetings(
                id TEXT PRIMARY KEY, title TEXT NOT NULL,
                start_time TEXT NOT NULL, end_time TEXT);
            CREATE TABLE IF NOT EXISTS chunks(
                meeting_id TEXT NOT NULL REFERENCES meetings(id), chunk_number INTEGER NOT NULL,
                start_sec REAL NOT NULL, duration REAL NOT NULL, path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued', error TEXT,
                PRIMARY KEY(meeting_id, chunk_number));
            CREATE TABLE IF NOT EXISTS segments(
                id INTEGER PRIMARY KEY, meeting_id TEXT NOT NULL REFERENCES meetings(id),
                chunk_number INTEGER NOT NULL, start_sec REAL NOT NULL,
                end_sec REAL NOT NULL, transcript TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_meeting ON segments(meeting_id);
            """)
            # Additive migrations keep existing meetings readable without relabeling
            # historical recordings whose audio has already been discarded.
            additions = {
                'chunks': {'live_speaker_status': "TEXT NOT NULL DEFAULT 'disabled'", 'live_speaker_error': 'TEXT', 'accurate_done': 'INTEGER NOT NULL DEFAULT 0', 'language': 'TEXT'},
                'meetings': {'notes': "TEXT NOT NULL DEFAULT ''", 'ingestion_cleanup': 'INTEGER NOT NULL DEFAULT 0', 'live_speakers': 'INTEGER NOT NULL DEFAULT 0', 'only_speaker': 'TEXT', 'accurate_status': "TEXT NOT NULL DEFAULT 'disabled'", 'accurate_error': 'TEXT', 'transcription_model': "TEXT NOT NULL DEFAULT 'multilingual'", 'transcription_language': "TEXT NOT NULL DEFAULT 'auto'", 'transcription_prompt': "TEXT NOT NULL DEFAULT ''", 'sort_order': 'INTEGER', 'processing_paused': 'INTEGER NOT NULL DEFAULT 0', 'diarization_status': "TEXT NOT NULL DEFAULT 'disabled'", 'diarization_error': 'TEXT', 'retain_audio': 'INTEGER NOT NULL DEFAULT 0'},
                'segments': {'suppressed_fragment': 'INTEGER NOT NULL DEFAULT 0', 'speaker_uncertain': 'INTEGER NOT NULL DEFAULT 0', 'recognition_uncertain': 'INTEGER NOT NULL DEFAULT 0', 'speaker': 'TEXT', 'words': 'TEXT', 'original_transcript': 'TEXT'},
            }
            for table, columns in additions.items():
                existing = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
                for column, definition in columns.items():
                    if column not in existing:
                        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
            columns={r['name'] for r in db.execute('PRAGMA table_info(meetings)')}
            if 'manual_processing' not in columns:
                db.execute('ALTER TABLE meetings ADD COLUMN manual_processing INTEGER NOT NULL DEFAULT 0')
                # Existing work waits for explicit user action after upgrading.
                db.execute("UPDATE meetings SET manual_processing=1,processing_paused=1,live_speakers=0,accurate_status=CASE WHEN accurate_status='pending' THEN 'disabled' ELSE accurate_status END,diarization_status=CASE WHEN diarization_status='pending' THEN 'disabled' ELSE diarization_status END")
            if 'processing_requested' not in columns:
                db.execute('ALTER TABLE meetings ADD COLUMN processing_requested INTEGER NOT NULL DEFAULT 0')
            db.execute("CREATE TABLE IF NOT EXISTS processing_queue (id TEXT PRIMARY KEY,meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,stage TEXT NOT NULL,state TEXT NOT NULL,created_at TEXT NOT NULL,error TEXT)")
            if 'transcription_engine' not in columns:
                db.execute("ALTER TABLE meetings ADD COLUMN transcription_engine TEXT NOT NULL DEFAULT 'cpu'")
            queue_columns={r['name'] for r in db.execute('PRAGMA table_info(processing_queue)')}
            if 'engine' not in queue_columns:
                db.execute("ALTER TABLE processing_queue ADD COLUMN engine TEXT NOT NULL DEFAULT 'cpu'")
            if 'position' not in queue_columns:
                db.execute("ALTER TABLE processing_queue ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
                db.execute("UPDATE processing_queue SET position=rowid")
            if 'prerequisite_id' not in queue_columns:
                db.execute("ALTER TABLE processing_queue ADD COLUMN prerequisite_id TEXT")
            db.execute("CREATE TABLE IF NOT EXISTS processing_history (id INTEGER PRIMARY KEY,meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,created_at TEXT NOT NULL,snapshot_json TEXT NOT NULL)")
            unordered=db.execute('SELECT id FROM meetings WHERE sort_order IS NULL ORDER BY start_time DESC,id').fetchall()
            last=db.execute('SELECT COALESCE(MAX(sort_order),-1) AS value FROM meetings').fetchone()['value']
            for index,row in enumerate(unordered):db.execute('UPDATE meetings SET sort_order=? WHERE id=?',(last+1+index,row['id']))
            db.executescript("""
            CREATE TABLE IF NOT EXISTS meeting_materials(
                id TEXT PRIMARY KEY,meeting_id TEXT REFERENCES meetings(id) ON DELETE CASCADE,
                filename TEXT NOT NULL,path TEXT NOT NULL,sha256 TEXT NOT NULL,state TEXT NOT NULL,
                completed INTEGER NOT NULL DEFAULT 0,total INTEGER NOT NULL DEFAULT 0,
                error TEXT,warning TEXT,pages_json TEXT NOT NULL DEFAULT '[]');
            CREATE TABLE IF NOT EXISTS ingestion_sources(
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                chunk_number INTEGER NOT NULL,pass TEXT NOT NULL,segments_json TEXT NOT NULL,
                PRIMARY KEY(meeting_id,chunk_number,pass));
            CREATE TABLE IF NOT EXISTS session_speakers(
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                speaker TEXT NOT NULL,embedding_json TEXT NOT NULL,PRIMARY KEY(meeting_id,speaker));
            CREATE TABLE IF NOT EXISTS speaker_chunk_results(
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                chunk_number INTEGER NOT NULL,turns_json TEXT NOT NULL,PRIMARY KEY(meeting_id,chunk_number));
            CREATE TABLE IF NOT EXISTS live_transcript_chunks(
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                chunk_number INTEGER NOT NULL,segments_json TEXT NOT NULL,
                PRIMARY KEY(meeting_id,chunk_number));
            CREATE TABLE IF NOT EXISTS speaker_names(
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                speaker TEXT NOT NULL,name TEXT NOT NULL,PRIMARY KEY(meeting_id,speaker));
            CREATE TABLE IF NOT EXISTS review_jobs(
                id TEXT PRIMARY KEY,meeting_id TEXT NOT NULL UNIQUE REFERENCES meetings(id) ON DELETE CASCADE,
                state TEXT NOT NULL,phase TEXT NOT NULL,completed INTEGER NOT NULL DEFAULT 0,total INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL,error TEXT,analysis_json TEXT,audio_available INTEGER NOT NULL DEFAULT 0,
                cancel_requested INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS review_checkpoints(
                review_id TEXT NOT NULL REFERENCES review_jobs(id) ON DELETE CASCADE,
                phase TEXT NOT NULL,section INTEGER NOT NULL,result_json TEXT NOT NULL,
                PRIMARY KEY(review_id,phase,section));
            CREATE TABLE IF NOT EXISTS diarization_checkpoints(
                meeting_id TEXT PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE,
                fingerprint TEXT NOT NULL,turns_json TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS review_batches(
                id TEXT PRIMARY KEY,state TEXT NOT NULL,created_at TEXT NOT NULL,message TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS review_batch_items(
                id INTEGER PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES review_batches(id) ON DELETE CASCADE,
                meeting_id TEXT NOT NULL,title TEXT NOT NULL,state TEXT NOT NULL,review_id TEXT,message TEXT,
                UNIQUE(batch_id,meeting_id));
            CREATE TABLE IF NOT EXISTS review_proposals(
                id INTEGER PRIMARY KEY,review_id TEXT NOT NULL REFERENCES review_jobs(id) ON DELETE CASCADE,
                segment_id INTEGER NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
                original TEXT NOT NULL,proposed TEXT NOT NULL,reason TEXT NOT NULL,uncertain INTEGER NOT NULL,
                blocked INTEGER NOT NULL,audio_unresolved INTEGER NOT NULL DEFAULT 0,start_sec REAL NOT NULL,audio_evidence TEXT,
                decision TEXT NOT NULL DEFAULT 'pending',UNIQUE(review_id,segment_id));
            """)
            proposal_columns={r['name'] for r in db.execute('PRAGMA table_info(review_proposals)')}
            if 'audio_unresolved' not in proposal_columns:db.execute('ALTER TABLE review_proposals ADD COLUMN audio_unresolved INTEGER NOT NULL DEFAULT 0')
    @contextmanager
    def connect(self):
        started=monotonic()
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db: yield db
        finally:
            db.close()
            elapsed=monotonic()-started
            if elapsed>=0.1:emit('audit.database_slow', duration_seconds=round(elapsed,6))
    def all(self, sql, args=()):
        with self.connect() as db: return [dict(r) for r in db.execute(sql, args)]
