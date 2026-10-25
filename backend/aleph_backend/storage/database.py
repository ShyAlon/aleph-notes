import sqlite3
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
                'meetings': {'diarization_status': "TEXT NOT NULL DEFAULT 'disabled'", 'diarization_error': 'TEXT', 'retain_audio': 'INTEGER NOT NULL DEFAULT 0'},
                'segments': {'speaker': 'TEXT', 'words': 'TEXT', 'original_transcript': 'TEXT'},
            }
            for table, columns in additions.items():
                existing = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
                for column, definition in columns.items():
                    if column not in existing:
                        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
            db.executescript("""
            CREATE TABLE IF NOT EXISTS speaker_names(
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                speaker TEXT NOT NULL,name TEXT NOT NULL,PRIMARY KEY(meeting_id,speaker));
            CREATE TABLE IF NOT EXISTS review_jobs(
                id TEXT PRIMARY KEY,meeting_id TEXT NOT NULL UNIQUE REFERENCES meetings(id) ON DELETE CASCADE,
                state TEXT NOT NULL,phase TEXT NOT NULL,completed INTEGER NOT NULL DEFAULT 0,total INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL,error TEXT,analysis_json TEXT,audio_available INTEGER NOT NULL DEFAULT 0,
                cancel_requested INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS review_proposals(
                id INTEGER PRIMARY KEY,review_id TEXT NOT NULL REFERENCES review_jobs(id) ON DELETE CASCADE,
                segment_id INTEGER NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
                original TEXT NOT NULL,proposed TEXT NOT NULL,reason TEXT NOT NULL,uncertain INTEGER NOT NULL,
                blocked INTEGER NOT NULL,start_sec REAL NOT NULL,audio_evidence TEXT,
                decision TEXT NOT NULL DEFAULT 'pending',UNIQUE(review_id,segment_id));
            """)
    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db: yield db
        finally: db.close()
    def all(self, sql, args=()):
        with self.connect() as db: return [dict(r) for r in db.execute(sql, args)]
