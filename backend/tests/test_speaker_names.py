from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app


def seed(service,title):
    meeting=service.meetings.create(title)
    service.meetings.end(meeting['id'])
    with service.db.connect() as db:
        for number,speaker in enumerate(['Speaker #1','Speaker #2','Speaker #1']):
            db.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript,speaker) VALUES(?,?,?,?,?,?)',
                       (meeting['id'],0,number,number+1,'שלום '+str(number),speaker))
    return meeting['id']


def test_speaker_name_applies_meeting_wide_without_changing_identity_and_persists(tmp_path):
    config=Config(data_dir=tmp_path)
    with TestClient(create_app(config)) as c:
        id=seed(c.app.state.service,'First');other=seed(c.app.state.service,'Second')
        route='/meeting/'+id+'/speaker'
        assert c.patch(route,json={'speaker':'Speaker #1','name':'  דנה  '}).status_code==200
        rows=c.get('/meeting/'+id).json()['segments']
        assert [r['speaker_name'] for r in rows]==['דנה',None,'דנה']
        assert [r['speaker'] for r in rows]==['Speaker #1','Speaker #2','Speaker #1']
        assert all(r['speaker_name'] is None for r in c.get('/meeting/'+other).json()['segments'])
        assert next(r for r in c.get('/search',params={'q':'שלום 0'}).json() if r['meeting_id']==id)['speaker_name']=='דנה'
        assert c.patch(route,json={'speaker':'Speaker #1','name':'Dana'}).status_code==200
    with TestClient(create_app(config)) as c:
        assert c.get('/meeting/'+id).json()['segments'][0]['speaker_name']=='Dana'
        assert c.patch(route,json={'speaker':'Speaker #1','name':'Speaker #1'}).status_code==200
        assert c.get('/meeting/'+id).json()['segments'][0]['speaker_name'] is None


def test_duplicate_display_names_do_not_merge_speakers_and_deletion_cleans_aliases(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path))) as c:
        id=seed(c.app.state.service,'First')
        for speaker in ['Speaker #1','Speaker #2']:
            assert c.patch('/meeting/'+id+'/speaker',json={'speaker':speaker,'name':'Dana'}).status_code==200
        rows=c.get('/meeting/'+id).json()['segments']
        assert len({r['speaker'] for r in rows})==2
        assert c.delete('/meeting/'+id).status_code==204
        assert c.app.state.service.db.all('SELECT * FROM speaker_names')==[]


def test_speaker_rename_validation(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path))) as c:
        id=seed(c.app.state.service,'First');route='/meeting/'+id+'/speaker'
        for name in ['', '   ', 'a'*121, 'Dana\nOther', 'Dana\x00']:
            assert c.patch(route,json={'speaker':'Speaker #1','name':name}).status_code==422
        assert c.patch(route,json={'speaker':'missing','name':'Dana'}).status_code==404
        assert c.patch('/meeting/missing/speaker',json={'speaker':'Speaker #1','name':'Dana'}).status_code==404
