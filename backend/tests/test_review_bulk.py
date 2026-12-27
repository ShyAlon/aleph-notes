import pytest
from fastapi.testclient import TestClient
from aleph_backend.config.config import Config
from aleph_backend.main import create_app
from aleph_backend.review.text import wording,cosmetic
from test_pipeline import Capture,Transcriber,wait
from test_manual_review import Engine,ready


def add_review(service,id,proposals):
    with service.db.connect() as db:
        db.execute("INSERT INTO review_jobs(id,meeting_id,state,phase,message) VALUES('job',?,'ready','ready','Ready')",(id,))
        for original,proposed,blocked,uncertain,decision in proposals:
            cursor=db.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,?,?,?,?)',(id,0,10,11,original))
            db.execute('''INSERT INTO review_proposals(review_id,segment_id,original,proposed,reason,uncertain,blocked,start_sec,decision)
                VALUES('job',?,?,?,?,?,?,10,?)''',(cursor.lastrowid,original,proposed,'test',uncertain,blocked,decision))


@pytest.mark.parametrize('before,after',[
    ('שלום עולם','שלום, עולם.'),('הוא אמר "שלום"','הוא אמר ״שלום״.'),
    ('hello,world','Hello, world!'),("don't stop",'dont stop.'),('foo—bar','foo bar'),('hello   world','hello world')])
def test_cosmetic_punctuation_and_spacing(before,after):
    assert cosmetic(dict(original=before,proposed=after,blocked=0))


def test_word_errors_word_boundaries_and_numeric_guards_are_preserved():
    assert wording('הידים')!=wording('העדים')
    assert wording('therapist')!=wording('the rapist')
    assert not cosmetic(dict(original='1.5',proposed='15',blocked=1))
    assert not cosmetic(dict(original='unclear',proposed='unclear',blocked=0))


def test_accept_all_skips_blocked_cosmetic_resolved_and_unchanged_flags_and_can_undo(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path))) as c:
        s=c.app.state.service;id=s.meetings.create('test')['id'];s.meetings.end(id)
        add_review(s,id,[('הידים','העדים',0,0,'pending'),('לאיות','ראיות',0,1,'pending'),
            ('16','17',1,1,'pending'),('hello','hello.',0,0,'pending'),('unclear','unclear',0,1,'pending'),
            ('wrong','right',0,0,'rejected')])
        response=c.post('/meeting/'+id+'/review/accept-all',json={})
        assert response.status_code==200 and response.json()['accepted_count']==2
        rows=c.get('/meeting/'+id).json()['segments']
        assert rows[0]['transcript']=='העדים' and rows[0]['original_transcript']=='הידים'
        assert rows[1]['transcript']=='ראיות' and rows[1]['original_transcript']=='לאיות'
        assert [r['transcript'] for r in rows[2:]]==['16','hello','unclear','wrong']
        job=c.get('/meeting/'+id+'/review').json()
        assert not any(p['proposed']=='hello.' for p in job['proposals'])
        accepted=next(p for p in job['proposals'] if p['original']=='הידים')
        assert c.patch(f"/meeting/{id}/review/{accepted['id']}",json={'decision':'pending'}).status_code==200
        assert c.get('/meeting/'+id).json()['segments'][0]['transcript']=='הידים'


def test_accept_all_conflict_is_atomic(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path))) as c:
        s=c.app.state.service;id=s.meetings.create('test')['id'];s.meetings.end(id)
        add_review(s,id,[('wrong one','right one',0,0,'pending'),('wrong two','right two',0,0,'pending')])
        with s.db.connect() as db:db.execute("UPDATE segments SET transcript='other edit' WHERE transcript='wrong two'")
        assert c.post('/meeting/'+id+'/review/accept-all',json={}).status_code==409
        assert c.get('/meeting/'+id).json()['segments'][0]['transcript']=='wrong one'
        assert all(p['decision']=='pending' for p in c.get('/meeting/'+id+'/review').json()['proposals'])


def test_generated_punctuation_is_dropped_but_genuine_uncertainty_stays(tmp_path):
    class Punctuation(Engine):
        def correct(self,rows,context,neighbors):return [dict(segment_id=rows[0]['id'],proposed=rows[0]['text']+'.',reason='Punctuation',uncertain=True)]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Punctuation())) as c:
        id=ready(c);c.post('/meeting/'+id+'/review',json={})
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='ready')
        assert c.get('/meeting/'+id+'/review').json()['proposals']==[]
        assert c.post('/meeting/'+id+'/review/accept-all',json={}).json()['accepted_count']==0
        assert c.post('/meeting/'+id+'/review',json={}).status_code==202


def test_legacy_pending_cosmetic_does_not_block_new_review(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path),review_engine=Engine())) as c:
        s=c.app.state.service;id=s.meetings.create('test')['id'];s.meetings.end(id)
        add_review(s,id,[('hello','hello.',0,0,'pending')])
        assert c.get('/meeting/'+id+'/review').json()['proposals']==[]
        assert c.post('/meeting/'+id+'/review',json={}).status_code==202


def test_review_pieces_bound_input_and_merge_to_original_passage():
    from aleph_backend.review.service import pieces,batches,assemble,compact_context
    text=('ישמעו כל הידים והמומחים  '*90)+'סוף'
    row=dict(id=42,transcript=text,start_sec=1,end_sec=30)
    units=pieces([row]);parts=batches(units)
    assert len(units)>1 and all(len(u['transcript'])<=700 for u in units)
    assert all(len(p)<=4 and sum(len(u['transcript']) for u in p)<=1000 for p in parts)
    assert len({u['id'] for u in units})==len(units)
    assert all(u['id']<0 and u['_source_id']==42 for u in units)
    edits={42:[dict(left=u['_left'],right=u['_right'],text=u['transcript'].replace('הידים','העדים'),reason='word error',uncertain=False) for u in units]}
    result=assemble([row],edits)
    assert len(result)==1 and result[0]['segment_id']==42
    assert result[0]['original']==text
    assert result[0]['proposed']==text.replace('הידים','העדים')
    context=compact_context(dict(domains=['Legal'],languages=['Hebrew'],entities=[dict(value='א'*80,kind='term')]*100,vocabulary=['ב'*80]*100))
    import json
    assert len(json.dumps(context,ensure_ascii=False))<=900


def test_long_passage_review_does_not_drop_or_duplicate_text(tmp_path):
    class SmallSections(Engine):
        def correct(self,rows,context,neighbors):
            return [dict(segment_id=r['id'],proposed=r['text'].replace('הידים','העדים'),reason='word error',uncertain=False) for r in rows]
    text='ישמעו כל הידים והמומחים  '*100
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=SmallSections())) as c:
        id=ready(c,text)
        assert c.post('/meeting/'+id+'/review',json={}).status_code==202
        wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='ready')
        job=c.get('/meeting/'+id+'/review').json()
        assert len(job['proposals'])==1
        assert job['proposals'][0]['proposed']==text.replace('הידים','העדים')
        assert c.post('/meeting/'+id+'/review/accept-all',json={}).status_code==200
        segment=c.get('/meeting/'+id).json()['segments'][0]
        assert segment['transcript']==text.replace('הידים','העדים') and segment['original_transcript']==text
