from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository

def test_restart_closes_interrupted_recording(tmp_path):
    db=Database(tmp_path/'notes.sqlite3')
    id=MeetingRepository(db).create('Interrupted')['id']
    with TestClient(create_app(Config(data_dir=tmp_path))) as c:
        assert c.get('/meeting/'+id).json()['end_time']
        assert c.get('/health').json()['active_meeting_id'] is None
