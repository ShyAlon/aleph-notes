import json
from pathlib import Path
import zipfile
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from aleph_backend.storage.database import Database
from aleph_backend.storage.meeting_repo import MeetingRepository
from aleph_backend.storage.segment_repo import SegmentRepository
from aleph_backend.materials.service import MaterialService,pptx_pages
from aleph_backend.materials.context import keywords,retrieve
from aleph_backend.transcription.fragments import clean_segments,reading_rows
from aleph_backend.review.text import protected_facts,unsupported_completion,grammar_only
from aleph_backend.main import create_app
from aleph_backend.config.config import Config
from test_pipeline import Capture,Transcriber,wait
from test_manual_review import Engine,ready


def deck(path,text='Ostwald ripening and thermodynamic free energy'):
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('ppt/slides/slide1.xml',f'<p:sld xmlns:p="p" xmlns:a="a"><a:t>{text}</a:t></p:sld>')
    return path


def material(tmp_path):
    db=Database(tmp_path/'notes.sqlite3');service=MaterialService(db,tmp_path)
    return db,service


def test_pptx_order_notes_and_unsafe_xml(tmp_path):
    path=tmp_path/'slides.pptx'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('ppt/presentation.xml','<p:presentation xmlns:p="p" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldId r:id="r2"/><p:sldId r:id="r1"/></p:presentation>')
        z.writestr('ppt/_rels/presentation.xml.rels','<Relationships><Relationship Id="r1" Type="x/slide" Target="slides/slide1.xml"/><Relationship Id="r2" Type="x/slide" Target="slides/slide2.xml"/></Relationships>')
        for n in (1,2):z.writestr(f'ppt/slides/slide{n}.xml',f'<s xmlns:a="a"><a:t>slide {n}</a:t></s>')
        z.writestr('ppt/slides/_rels/slide2.xml.rels','<Relationships><Relationship Type="x/notesSlide" Target="../notesSlides/notesSlide2.xml"/></Relationships>')
        z.writestr('ppt/notesSlides/notesSlide2.xml','<s xmlns:a="a"><a:t>lecturer note</a:t></s>')
    pages=list(pptx_pages(path))
    assert pages[0]['text']=='slide 2\nlecturer note' and pages[1]['text']=='slide 1'
    with zipfile.ZipFile(path,'w') as z:z.writestr('ppt/slides/slide1.xml','<!DOCTYPE s [<!ENTITY x "bad">]><s/>')
    with pytest.raises(ValueError,match='XML'):list(pptx_pages(path))


def test_upload_extraction_dedup_cache_and_removal(tmp_path):
    db,svc=material(tmp_path)
    first=svc.add(None,'slides.pptx',deck(tmp_path/'a.pptx'))
    assert first['documents'][0]['state']=='queued'
    assert svc.step()
    context=svc.context(None,'אוסט וריבלינג')
    assert 'Ostwald ripening' in context['terms'] and context['page_count']==1
    before=svc.overview(None)
    svc.add(None,'same.pptx',deck(tmp_path/'b.pptx'))
    assert len(svc.overview(None)['documents'])==1
    id=MeetingRepository(db).create('class')['id']
    copied=svc.add(id,'slides.pptx',deck(tmp_path/'c.pptx'))
    assert copied['documents'][0]['state']=='ready'
    assert svc.context(id)['fingerprint']==context['fingerprint']
    svc.remove_meeting(id)
    assert svc.overview(id)['documents']==[] and svc.context(id)['fingerprint']==''
    svc.remove(before['documents'][0]['id']);assert not list(svc.root.iterdir())


def test_partial_pdf_resumes_and_failure_visible(tmp_path,monkeypatch):
    db,svc=material(tmp_path);source=tmp_path/'a.pdf';source.write_bytes(b'%PDF')
    id=svc.add(None,'a.pdf',source)['documents'][0]['id']
    saved=[dict(page=1,text='DLVO electrostatic stabilization',terms=['DLVO'],extractor_version=2)]
    with db.connect() as conn:conn.execute("UPDATE meeting_materials SET state='extracting',pages_json=?,completed=1 WHERE id=?",(json.dumps(saved),id))
    starts=[]
    def extract(path,start):
        starts.append(start);yield dict(page=2,total=2,text='Stern and Debye double layer',ocr=True,warning='OCR may miss equations')
    monkeypatch.setattr(svc,'pdf_pages',extract)
    # Simulate restart recovery without launching a worker thread.
    with db.connect() as conn:conn.execute("UPDATE meeting_materials SET state='queued' WHERE state='extracting'")
    assert svc.step() and starts==[2]
    row=svc.overview(None)['documents'][0]
    assert row['state']=='ready' and row['completed']==row['total']==2 and row['warning']
    broken=tmp_path/'broken.pptx';broken.write_bytes(b'not a zip');svc.add(None,'broken.pptx',broken)
    svc.step();assert svc.overview(None)['documents'][-1]['state']=='failed'
    with pytest.raises(HTTPException):svc.add(None,'a.exe',tmp_path/'missing')


def test_sparse_context_is_short_bilingual_and_source_bound():
    pages=[dict(page=1,text='Introduction',terms=keywords('Introduction')),dict(page=22,text='Oswald Ripening: large particles grow',terms=keywords('Oswald Ripening: large particles grow')),dict(page=28,text='DLVO electrostatic double layer',terms=keywords('DLVO electrostatic double layer'))]
    ripening=retrieve(pages,'אוסט וריבלינג')
    assert 'Ostwald ripening' in ripening['terms'] and any(r['page']==22 for r in ripening['sources'])
    assert 'CdSe' not in ripening['terms'] and len(ripening['terms'])<=18
    assert 'DLVO' in retrieve(pages,'די אל וי או')['terms']
    assert retrieve([], 'chemistry')['terms']==[]
    assert retrieve(pages,'completely unmatched')['terms']


def test_fragments_join_same_speaker_preserve_uncertainty_and_raw(tmp_path):
    db,_=material(tmp_path);id=MeetingRepository(db).create('class')['id']
    with db.connect() as conn:
        conn.execute('UPDATE meetings SET ingestion_cleanup=1 WHERE id=?',(id,))
        conn.execute('INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path) VALUES(?,0,0,30,?)',(id,str(tmp_path/'audio.flac')))
    rows=[(0,1,'שלום',None,False,'Speaker #1',False),(1.2,3,'זה ניסוי',None,True,'Speaker #1',False),(10,11,'טוב',None,False,'Speaker #1',False),(12,14,'משפט אחר',None,False,'Speaker #2',False)]
    assert clean_segments(rows)[0][2]=='שלום זה ניסוי'
    repo=SegmentRepository(db);repo.complete(dict(meeting_id=id,chunk_number=0,start_sec=0),rows)
    saved=repo.list(id)
    assert len(saved)==3 and saved[0]['recognition_uncertain']==1 and saved[1]['suppressed_fragment']==1
    assert json.loads(db.all('SELECT segments_json FROM ingestion_sources')[0]['segments_json'])[0][2]=='שלום'
    assert repo.search('טוב')==[] and repo.search('זה ניסוי')
    assert not clean_segments(rows,False)[0][-1]


def test_post_speaker_grouping_preserves_edit_provenance():
    base=dict(meeting_id='m',chunk_number=0,speaker='Speaker #1',speaker_uncertain=0,recognition_uncertain=0)
    rows=[dict(base,id=1,start_sec=0,end_sec=1,transcript='תנאים',original_transcript=None),dict(base,id=2,start_sec=1.1,end_sec=3,transcript='תרמודינמיים טובים',original_transcript='דמוגרפיים טובים')]
    grouped=reading_rows(rows)
    assert grouped[0]['transcript']=='תנאים תרמודינמיים טובים'
    assert grouped[0]['original_transcript']=='תנאים דמוגרפיים טובים' and grouped[0]['_source_ids']==[1,2]
    assert rows[0]['transcript']=='תנאים'
    rows[1]['speaker']='Speaker #2';assert len(reading_rows(rows))==2
    rows[1]['speaker']='Speaker #1';rows[1]['start_sec']=8;assert len(reading_rows(rows))==2


def test_science_facts_and_completion_guards():
    assert protected_facts('CdSe 5 nm ΔG Na+ Fe3+')!=protected_facts('CdS 6 nm ΔH Na- Fe2+')
    assert protected_facts('DLVO FCC HCP')==([],[])
    assert unsupported_completion('אנרגיה של','אנרגיה של המערכת')
    assert not unsupported_completion('תנאים דמוגרפיים','תנאים תרמודינמיים')
    assert grammar_only('הם גדולים','הן גדולות') is False  # Pronoun replacement is not guessed as morphology.
    assert grammar_only('חלקיקים גדולים','חלקיקים גדולות')


def test_material_api_draft_transfer_and_reading_search(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        payload=deck(tmp_path/'slides.pptx').read_bytes()
        assert c.post('/materials/draft?filename=slides.pptx',content=payload).status_code==200
        wait(lambda:c.get('/materials/draft').json()['documents'][0]['state']=='ready')
        id=c.post('/start',json={'title':'chemistry'}).json()['id']
        assert c.get('/materials/draft').json()['documents']==[]
        assert c.get('/materials/'+id).json()['documents'][0]['state']=='ready'
        c.post('/stop')
        c.post('/meeting/'+id+'/process')
        wait(lambda:len(c.get('/meeting/'+id).json()['segments'])>0)
        s=c.app.state.service
        with s.db.connect() as conn:
            conn.execute('DELETE FROM segments WHERE meeting_id=?',(id,))
            for a,b,text in [(0,1,'תנאים'),(1.1,3,'תרמודינמיים טובים'),(10,11,'בסדר')]:conn.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,?,?,?)',(id,a,b,text))
        assert [r['transcript'] for r in c.get('/meeting/'+id).json()['segments']]==['תנאים תרמודינמיים טובים']
        assert len(c.get('/meeting/'+id+'?include_fragments=true').json()['segments'])==3
        assert c.get('/search',params={'q':'בסדר'}).json()==[]
        assert c.get('/search',params={'q':'תנאים תרמודינמיים'}).json()
        assert c.post('/materials/missing?filename=a.pdf',content=b'x').status_code==404
        assert c.post('/materials/draft?filename=a.exe',content=b'x').status_code==422
        doc=c.get('/materials/'+id).json()['documents'][0]['id']
        assert c.delete('/material/'+doc).status_code==200


def test_strict_review_skips_llm_context_and_requires_audio(tmp_path):
    class StrictEngine(Engine):
        def context(self,rows):raise AssertionError('Slides replace LLM context scan')
        def correct(self,rows,context,neighbors):
            assert 'Ostwald ripening' in context['vocabulary']
            return [dict(segment_id=r['id'],proposed=r['text'].replace('הידים','העדים'),reason='term',uncertain=False) for r in rows]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=StrictEngine())) as c:
        id=ready(c)
        c.post('/materials/'+id+'?filename=slides.pptx',content=deck(tmp_path/'slides.pptx').read_bytes())
        wait(lambda:c.get('/materials/'+id).json()['documents'][0]['state']=='ready')
        c.post('/meeting/'+id+'/review',json={});wait(lambda:c.get('/meeting/'+id+'/review').json()['state'] in ('ready','failed'))
        job=c.get('/meeting/'+id+'/review').json();assert job['state']=='ready'
        assert job['proposals'][0]['audio_unresolved']==1
        assert c.post('/meeting/'+id+'/review/accept-all',json={}).json()['accepted_count']==0
        assert 'הידים' in c.get('/meeting/'+id).json()['segments'][0]['transcript']


def test_invalid_cached_correction_is_recomputed_and_not_reused(tmp_path):
    from aleph_backend.review.service import ReviewService
    db,_=material(tmp_path);repo=SegmentRepository(db)
    id=MeetingRepository(db).create('class')['id'];MeetingRepository(db).end(id)
    with db.connect() as conn:conn.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,0,3,?)',(id,'ישמעו כל הידים והמומחים'))
    svc=ReviewService(db,repo,Engine());job=svc.start(id)
    invalid=[dict(segment_id=9999,proposed='not evidence',reason='bad',uncertain=False)]
    with db.connect() as conn:conn.execute('INSERT INTO review_checkpoints VALUES(?,?,?,?)',(job['id'],'correction',0,json.dumps(invalid)))
    svc.run_next(job['id']);assert svc.status(id)['state']=='ready'
    cached=json.loads(db.all("SELECT result_json FROM review_checkpoints WHERE phase='correction'")[0]['result_json'])
    assert cached[0]['segment_id']==repo.list(id)[0]['id']
    assert repo.list(id)[0]['transcript']=='ישמעו כל הידים והמומחים'


def test_strict_review_rejects_completions_and_grammar(tmp_path):
    class Completing(Engine):
        def correct(self,rows,context,neighbors):
            return [dict(segment_id=r['id'],proposed={'אנרגיה של':'אנרגיה של המערכת','חלקיקים גדולים':'חלקיקים גדולות'}[r['text']],reason='grammar',uncertain=False) for r in rows]
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber(),review_engine=Completing())) as c:
        id=ready(c,'אנרגיה של');s=c.app.state.service
        with s.db.connect() as conn:
            conn.execute('UPDATE meetings SET ingestion_cleanup=1 WHERE id=?',(id,))
            conn.execute('INSERT INTO segments(meeting_id,chunk_number,start_sec,end_sec,transcript) VALUES(?,0,4,6,?)',(id,'חלקיקים גדולים'))
        c.post('/meeting/'+id+'/review',json={});wait(lambda:c.get('/meeting/'+id+'/review').json()['state']=='ready')
        ps=c.get('/meeting/'+id+'/review').json()['proposals']
        assert len(ps)==1 and ps[0]['original']==ps[0]['proposed']=='אנרגיה של' and ps[0]['audio_unresolved']==1
        assert 'המערכת' not in ' '.join(r['transcript'] for r in s.segments.list(id))


def test_correction_schema_constrains_real_ids(monkeypatch):
    from aleph_backend.review.engine import LocalReviewEngine
    captured={}
    def generate(schema,instruction,data):
        captured.update(schema.model_json_schema());return dict(changes=[])
    engine=LocalReviewEngine();monkeypatch.setattr(engine,'generate',generate)
    assert engine.correct([dict(id=28,text='first'),dict(id=49,text='second')],{},[])==[]
    assert captured['$defs']['Change']['properties']['segment_id']['enum']==[28,49]


def test_independent_audio_recognizer_releases_primary_first(tmp_path,monkeypatch):
    from aleph_backend.transcription.transcriber import Transcriber as Real
    from aleph_backend.transcription.accurate import HEBREW_MODEL
    from types import SimpleNamespace
    import numpy as np
    import soundfile as sf
    path=tmp_path/'0.flac';sf.write(path,np.zeros(16000),16000)
    events=[]
    class Loader:
        def __init__(self,config):self.config=config;self.model=None
        def release(self):events.append(('release',self.config.model));self.model=None
        def load(self):events.append(('load',self.config.model));return self
        def transcribe(self,*a,**kw):
            assert kw['hotwords']=='CdSe' and self.config.local_model_only
            return [SimpleNamespace(text='evidence')],None
    monkeypatch.setattr('aleph_backend.transcription.transcriber.ModelLoader',Loader)
    transcriber=Real(Config(data_dir=tmp_path),profile_provider=lambda path:dict(transcription_model='hebrew',transcription_language='he'),context_provider=lambda *a:dict(prompt='CdSe',hotwords='CdSe',document_count=1))
    transcriber.loader_for(path,'he')
    assert transcriber.loader.config.model==HEBREW_MODEL
    events.clear()
    assert transcriber.verify_audio([dict(path=str(path),start_sec=0,duration=1,language='he')],0,1,{})=='evidence'
    assert events==[('release',HEBREW_MODEL),('load','large-v3-turbo')]


def test_context_cache_invalidates_and_callers_cannot_mutate_it(tmp_path):
    db,svc=material(tmp_path)
    svc.add(None,'slides.pptx',deck(tmp_path/'one.pptx'));svc.step()
    first=svc.context(None);first['terms'].clear()
    assert svc.context(None)['terms']
    id=svc.overview(None)['documents'][0]['id'];svc.remove(id)
    assert svc.context(None)['terms']==[]


def test_recording_cannot_delete_its_context_sources(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        payload=deck(tmp_path/'slides.pptx').read_bytes()
        c.post('/materials/draft?filename=slides.pptx',content=payload)
        wait(lambda:c.get('/materials/draft').json()['documents'][0]['state']=='ready')
        id=c.post('/start',json={}).json()['id']
        assert c.delete('/meeting/'+id).status_code==409
        assert c.get('/materials/'+id).json()['documents']
        c.post('/stop')
        assert c.delete('/meeting/'+id).status_code==204
        assert c.get('/materials/'+id).status_code==404
        assert not list(c.app.state.service.materials.root.iterdir())


def test_bilingual_merge_preserves_native_text_and_missing_image_language():
    from aleph_backend.materials.service import merge_text
    native='Surface energy and nucleation\nשיווי משקל'
    merged=merge_text(native,'Surface energy\nאנרגיה חופשית\nשיווי משקל')
    assert merged==native+'\nאנרגיה חופשית'


def test_pptx_bilingual_image_ocr_merges_instead_of_replacing_native(tmp_path):
    path=tmp_path/'mixed.pptx';read=[]
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('ppt/slides/slide1.xml','<s xmlns:a="a" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><a:t>Long selectable English scientific text: surface energy and chemical reactions</a:t><a:blip r:embed="image"/><a:blip r:link="remote"/></s>')
        z.writestr('ppt/slides/_rels/slide1.xml.rels','<Relationships><Relationship Id="image" Type="x/image" Target="../media/image.png"/><Relationship Id="remote" Type="x/image" TargetMode="External" Target="https://example.com/remote.png"/></Relationships>')
        z.writestr('ppt/media/image.png',b'image bytes')
    def reader(data,suffix):read.append((data,suffix));return 'אנרגיה חופשית\nchemical reactions','','tesseract:heb+eng'
    row=list(pptx_pages(path,reader))[0]
    assert read==[(b'image bytes','.png')]
    assert 'Long selectable English' in row['text'] and 'אנרגיה חופשית' in row['text']
    assert row['text'].count('chemical reactions')==1 and row['extractor_version']==2


def test_reread_clears_legacy_warning_and_invalidates_context_checkpoint(tmp_path):
    db,svc=material(tmp_path);result=svc.add(None,'a.pptx',deck(tmp_path/'a.pptx'))
    id=result['documents'][0]['id'];svc.step();before=svc.context(None)['fingerprint']
    with db.connect() as conn:
        conn.execute("UPDATE meeting_materials SET warning='Scanned Hebrew OCR is unavailable',pages_json=? WHERE id=?",(json.dumps([dict(page=1,text='English only',terms=['English'])]),id))
    svc.reextract(id)
    assert svc.overview(None)['documents'][0]['warning'] is None
    assert svc.context(None)['terms']==[]
    svc.step();assert svc.context(None)['fingerprint']==before
    # Different OCR results for identical source bytes must invalidate saved review.
    pages=json.loads(db.all('SELECT pages_json FROM meeting_materials WHERE id=?',(id,))[0]['pages_json'])
    pages[0]['text']+=' אנרגיה חופשית'
    with db.connect() as conn:conn.execute('UPDATE meeting_materials SET pages_json=? WHERE id=?',(json.dumps(pages),id))
    assert svc.context(None)['fingerprint']!=before


def test_legacy_duplicate_import_requeues_for_bilingual_extraction(tmp_path):
    db,svc=material(tmp_path);id=svc.add(None,'a.pptx',deck(tmp_path/'a.pptx'))['documents'][0]['id'];svc.step()
    with db.connect() as conn:conn.execute('UPDATE meeting_materials SET pages_json=? WHERE id=?',(json.dumps([dict(page=1,text='old OCR')]),id))
    result=svc.add(None,'a.pptx',deck(tmp_path/'same.pptx'))
    assert result['documents'][0]['state']=='queued' and len(result['documents'])==1
    svc.step();assert svc.overview(None)['documents'][0]['state']=='ready'


def test_reread_api_queues_a_ready_document_and_rejects_inflight(tmp_path,monkeypatch):
    monkeypatch.setattr(MaterialService,'start',lambda self:None)
    with TestClient(create_app(Config(data_dir=tmp_path),Capture,Transcriber())) as c:
        c.post('/materials/draft?filename=slides.pptx',content=deck(tmp_path/'slides.pptx').read_bytes())
        id=c.get('/materials/draft').json()['documents'][0]['id']
        assert c.post('/material/'+id+'/reextract').status_code==409
        c.app.state.service.materials.step()
        assert c.post('/material/'+id+'/reextract').status_code==200
        assert c.get('/materials/draft').json()['documents'][0]['state']=='queued'
        assert c.post('/material/missing/reextract').status_code==404


def test_pptx_resume_does_not_reprocess_saved_page_images(tmp_path):
    path=tmp_path/'slides.pptx'
    with zipfile.ZipFile(path,'w') as z:
        for i in (1,2):
            z.writestr(f'ppt/slides/slide{i}.xml','<s xmlns:a="a" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><a:blip r:embed="image"/></s>')
            z.writestr(f'ppt/slides/_rels/slide{i}.xml.rels','<Relationships><Relationship Id="image" Type="x/image" Target="../media/image.png"/></Relationships>')
        z.writestr('ppt/media/image.png',b'image bytes')
    calls=[]
    def reader(*args):calls.append(args);return 'Hebrew and English','','test'
    assert [r['page'] for r in pptx_pages(path,reader,start_page=2)]==[2]
    assert len(calls)==1


def test_history_survives_removal_and_reuses_without_source(tmp_path):
    db,service=material(tmp_path)
    source=deck(tmp_path/'upload.pptx');payload=source.read_bytes()
    item=service.add(None,'lecture.pptx',source)['documents'][0]
    service.step()
    history=service.history()
    assert len(history)==1
    service.remove(item['id'])
    assert service.overview(None)['documents']==[]
    restarted=MaterialService(db,tmp_path)
    reused=restarted.reuse(None,history[0]['id'])
    assert reused['documents'][0]['state']=='ready'
    assert reused['terms']
    assert not restarted.step()
    restarted.reuse(None,history[0]['id'])
    assert len(restarted.overview(None)['documents'])==1
    restarted.remove(reused['documents'][0]['id'])
    again=tmp_path/'again.pptx';again.write_bytes(payload)
    uploaded=restarted.add(None,'renamed.pptx',again)
    assert uploaded['documents'][0]['state']=='ready'
    assert uploaded['terms']==reused['terms']


def test_context_terms_persist_and_do_not_change_cached_source(tmp_path):
    db,service=material(tmp_path)
    item=service.add(None,'lecture.pptx',deck(tmp_path/'terms.pptx'))['documents'][0]
    service.step()
    original=service.overview(None)
    removed=original['terms'][0]
    chosen=original['terms'][1:]+['My custom term']
    edited=service.set_terms(None,chosen)
    assert set(edited['terms'])==set(chosen)
    assert edited['fingerprint']!=original['fingerprint']
    restarted=MaterialService(db,tmp_path)
    assert removed not in restarted.context(None,'Ostwald free energy')['terms']
    assert 'My custom term' in restarted.context(None,'unrelated query')['terms']
    meeting=MeetingRepository(db).create('New lecture',False,False)
    with db.connect() as connection:
        connection.execute("UPDATE material_term_edits SET target=? WHERE target='draft'",(meeting['id'],))
    assert 'My custom term' in restarted.context(meeting['id'])['terms']
    assert 'My custom term' not in restarted.context(None)['terms']
    restarted.remove(item['id'])
    restarted.reuse(None,restarted.history()[0]['id'])
    assert set(restarted.overview(None)['terms'])==set(original['terms'])
    restarted.remove_meeting(meeting['id'])
    assert not db.all('SELECT * FROM material_term_edits WHERE target=?',(meeting['id'],))


def test_manual_terms_without_files_and_validation(tmp_path):
    db,service=material(tmp_path)
    assert service.set_terms(None,['  Custom term  ','Custom term',''])['terms']==['Custom term']
    assert service.context(None)['fingerprint']
    assert service.set_terms(None,[])['terms']==[]
    for terms in [['a']*81,['x'*101],['two\nlines']]:
        with pytest.raises(HTTPException):service.set_terms(None,terms)
