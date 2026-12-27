"""Bounded, recoverable local document extraction. No model or network calls."""
from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
import logging
import os
import posixpath
import unicodedata
from pathlib import Path,PurePosixPath
import re
import subprocess
from threading import Event,Lock,Thread
import time
from uuid import uuid4
import xml.etree.ElementTree as ET
import zipfile
import psutil
from fastapi import HTTPException
from .context import keywords,retrieve
from ..monitoring.audit import audited

logger=logging.getLogger(__name__)
MAX_FILE=40*1024**2


class MaterialInterrupted(Exception):pass


def merge_text(native,recognized):
    def words(text):
        text=''.join(c for c in unicodedata.normalize('NFKD',text.casefold()) if not unicodedata.combining(c))
        return re.findall(r'[^\W_]+',text)
    lines=[line for line in native.splitlines() if line.strip()];seen={' '.join(words(line)) for line in lines};original=set(words(native))
    for line in recognized.splitlines():
        tokens=words(line);key=' '.join(tokens)
        if not key or key in seen or set(tokens)<=original:continue
        seen.add(key);lines.append(line)
    return '\n'.join(lines)[:30000]


def current_extraction(pages_json):
    pages=json.loads(pages_json)
    return bool(pages) and all(p.get('extractor_version')==2 for p in pages)


def pptx_pages(path,image_reader=None,start_page=1):
    with zipfile.ZipFile(path) as archive:
        infos=archive.infolist()
        if len(infos)>5000 or sum(i.file_size for i in infos)>80*1024**2:raise ValueError('Presentation is too large after decompression; export a PDF without videos')
        def xml(name):
            info=archive.getinfo(name)
            if info.file_size>2*1024**2:raise ValueError('Slide XML exceeds size limit')
            with archive.open(name) as source:data=source.read(2*1024**2+1)
            if len(data)>2*1024**2 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError('Unsupported XML in presentation')
            return ET.fromstring(data)
        names=[i.filename for i in infos if re.fullmatch(r'ppt/slides/slide\d+\.xml',i.filename)]
        names.sort(key=lambda name:int(re.search(r'(\d+)\.xml',name).group(1)))
        if 'ppt/presentation.xml' in archive.namelist() and 'ppt/_rels/presentation.xml.rels' in archive.namelist():
            rels={r.attrib['Id']:'ppt/'+r.attrib['Target'].lstrip('/') for r in xml('ppt/_rels/presentation.xml.rels') if r.attrib.get('Type','').endswith('/slide')}
            ordered=[rels.get(r.attrib.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')) for r in xml('ppt/presentation.xml').iter() if r.tag.endswith('}sldId')]
            if ordered and all(name in names for name in ordered):names=ordered
        if not names or len(names)>500:raise ValueError('Expected 1–500 presentation slides')
        for index,name in enumerate(names,1):
            if index<start_page:continue
            text='\n'.join(node.text or '' for node in xml(name).iter() if node.tag.endswith('}t'))
            warnings=[];engines=[]
            # Read notes and images only through internal relationships.
            relationship=str(PurePosixPath(name).parent/'_rels'/(PurePosixPath(name).name+'.rels'))
            if relationship in archive.namelist():
                for relation in xml(relationship):
                    if relation.attrib.get('Type','').endswith('/notesSlide') and relation.attrib.get('TargetMode')!='External':
                        target=relation.attrib.get('Target','')
                        match=re.fullmatch(r'\.\./notesSlides/(notesSlide\d+\.xml)',target)
                        if match:
                            note='ppt/notesSlides/'+match.group(1)
                            if note in archive.namelist():text+='\n'+'\n'.join(n.text or '' for n in xml(note).iter() if n.tag.endswith('}t'))
                embedded={node.attrib.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed') for node in xml(name).iter() if node.tag.endswith('}blip')}
                images=[r for r in xml(relationship) if r.attrib.get('Id') in embedded and r.attrib.get('Type','').endswith('/image') and r.attrib.get('TargetMode')!='External']
                if len(images)>20:warnings.append('Only the first 20 embedded images on this slide were read')
                for relation in images[:20]:
                    target=relation.attrib.get('Target','')
                    picture=target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join(posixpath.dirname(name),target))
                    if not picture.startswith('ppt/media/') or picture not in archive.namelist():continue
                    if Path(picture).suffix.lower() not in ('.png','.jpg','.jpeg','.tif','.tiff','.bmp'):
                        warnings.append('An embedded image format cannot be read; export the slides to PDF');continue
                    if not image_reader:
                        warnings.append('Embedded image OCR was unavailable; native Hebrew/English text was preserved');continue
                    info=archive.getinfo(picture)
                    if info.file_size>10*1024**2:
                        warnings.append('An embedded image exceeds the 10 MiB OCR limit');continue
                    recognized,warning,engine=image_reader(archive.read(picture),Path(picture).suffix)
                    text=merge_text(text,recognized);engines.append(engine)
                    if warning:warnings.append(warning)
            yield dict(page=index,text=text[:30000],total=len(names),ocr=bool(engines),warning='; '.join(dict.fromkeys(warnings)),ocr_engine=','.join(dict.fromkeys(engines)),extractor_version=2)


class MaterialService:
    def __init__(self,db,data_dir,helper=None):
        self.db,self.root=db,Path(data_dir)/'materials'
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        default=Path(__file__).resolve().parents[3]/'frontend/.build/material-extractor'
        self.helper=Path(helper or os.getenv('ALEPH_DOCUMENT_EXTRACTOR',str(default)))
        with self.db.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS material_term_edits (target TEXT PRIMARY KEY, added TEXT NOT NULL, removed TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS material_cache (sha256 TEXT PRIMARY KEY, filename TEXT NOT NULL, pages_json TEXT NOT NULL, completed INTEGER NOT NULL, total INTEGER NOT NULL, warning TEXT)")
            db.execute("INSERT OR IGNORE INTO material_cache SELECT sha256,filename,pages_json,completed,total,warning FROM meeting_materials WHERE state='ready'")
        self.stopping=Event();self.thread=Thread(target=self.run,daemon=True,name='aleph-materials');self.child=None
        self.work_lock=Lock();self.retry_at=0.
        self.context_lock=Lock();self.context_cache=OrderedDict()
    def start(self):
        with self.db.connect() as db:db.execute("UPDATE meeting_materials SET state='queued' WHERE state='extracting'")
        self.thread.start()
    def stop(self):
        self.stopping.set()
        child=self.child
        if child and child.poll() is None:self.terminate_child(child)
        if self.thread.is_alive():self.thread.join(timeout=5)
    def add(self,meeting_id,filename,path):
        suffix=Path(filename).suffix.lower()
        if suffix not in ('.pdf','.pptx'):raise HTTPException(422,'Choose a PDF or PPTX file')
        if path.stat().st_size>MAX_FILE:raise HTTPException(413,'Lecture files must be at most 40 MB')
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        with self.db.connect() as db:
            existing=db.execute('SELECT id,state,pages_json,path FROM meeting_materials WHERE meeting_id IS ? AND sha256=?',(meeting_id,digest)).fetchone()
            if existing:
                if not Path(existing['path']).is_file():
                    target=self.root/(existing['id']+suffix)
                    path.replace(target)
                    db.execute('UPDATE meeting_materials SET path=? WHERE id=?',(str(target),existing['id']))
                    db.commit()
                path.unlink(missing_ok=True)
                if existing['state']=='ready' and not current_extraction(existing['pages_json']):
                    db.execute("UPDATE meeting_materials SET state='queued',pages_json='[]',completed=0,total=0,error=NULL,warning=NULL WHERE id=?",(existing['id'],))
                else:return self.overview(meeting_id)
                # Commit before reading overview through a separate connection.
                db.commit();return self.overview(meeting_id)
            id=uuid4().hex;target=self.root/(id+suffix)
            path.replace(target)
            cached=next((r for r in db.execute("SELECT pages_json,completed,total,warning FROM material_cache WHERE sha256=?",(digest,)) if current_extraction(r['pages_json'])),None)
            try:db.execute("INSERT INTO meeting_materials(id,meeting_id,filename,path,sha256,state,pages_json,completed,total,warning) VALUES(?,?,?,?,?,?,?,?,?,?)",(id,meeting_id,Path(filename).name[:180],str(target),digest,'ready' if cached else 'queued',cached['pages_json'] if cached else '[]',cached['completed'] if cached else 0,cached['total'] if cached else 0,cached['warning'] if cached else None))
            except Exception:target.unlink(missing_ok=True);raise
        logger.info('materials.queued',extra={'context':{'meeting_id':meeting_id,'document_id':id,'bytes':target.stat().st_size}})
        return self.overview(meeting_id)
    def history(self):
        return [dict(id=r['sha256'],filename=r['filename'],state='ready',completed=r['completed'],total=r['total'],warning=r['warning'],error=None)
                for r in self.db.all('SELECT * FROM material_cache ORDER BY rowid DESC') if current_extraction(r['pages_json'])]
    def reuse(self,meeting_id,digest):
        with self.db.connect() as db:
            row=db.execute('SELECT * FROM material_cache WHERE sha256=?',(digest,)).fetchone()
            if not row or not current_extraction(row['pages_json']):raise HTTPException(404,'Cached context not found; import the file again')
            existing=db.execute('SELECT id FROM meeting_materials WHERE meeting_id IS ? AND sha256=?',(meeting_id,digest)).fetchone()
            if not existing:
                # History attachments contain extracted context; no source copy is needed.
                db.execute("INSERT INTO meeting_materials(id,meeting_id,filename,path,sha256,state,pages_json,completed,total,warning) VALUES(?,?,?,?,?,'ready',?,?,?,?)",
                    (uuid4().hex,meeting_id,row['filename'],'',digest,row['pages_json'],row['completed'],row['total'],row['warning']))
        return self.overview(meeting_id)
    def set_terms(self,meeting_id,terms):
        if len(terms)>80 or any(not isinstance(t,str) or len(t)>100 or '\n' in t or '\r' in t for t in terms):
            raise HTTPException(422,'Use at most 80 terms, each at most 100 characters on one line')
        terms=list(dict.fromkeys(t.strip() for t in terms if t.strip()))
        current=self.context(meeting_id)['terms']
        target=meeting_id or 'draft'
        rows=self.db.all('SELECT added,removed FROM material_term_edits WHERE target=?',(target,))
        added=json.loads(rows[0]['added']) if rows else []
        removed=json.loads(rows[0]['removed']) if rows else []
        removed=list(dict.fromkeys([t for t in removed if t not in terms]+[t for t in current if t not in terms]))
        added=list(dict.fromkeys([t for t in added if t in terms]+[t for t in terms if t not in current]))
        with self.db.connect() as db:
            db.execute('INSERT OR REPLACE INTO material_term_edits VALUES(?,?,?)',(target,json.dumps(added,ensure_ascii=False),json.dumps(removed,ensure_ascii=False)))
        return self.overview(meeting_id)
    def overview(self,meeting_id):
        rows=self.db.all('SELECT id,filename,state,completed,total,error,warning FROM meeting_materials WHERE meeting_id IS ? ORDER BY rowid',(meeting_id,))
        context=self.context(meeting_id)
        return dict(documents=rows,terms=context['terms'],sources=context['sources'],fingerprint=context['fingerprint'])
    def context(self,meeting_id,query=''):
        rows=self.db.all("SELECT id,sha256,pages_json FROM meeting_materials WHERE meeting_id IS ? AND state='ready' ORDER BY rowid",(meeting_id,))
        edits=self.db.all('SELECT added,removed FROM material_term_edits WHERE target=?',(meeting_id or 'draft',))
        added=json.loads(edits[0]['added']) if edits else []
        removed=json.loads(edits[0]['removed']) if edits else []
        meeting=self.db.all('SELECT notes FROM meetings WHERE id=?',(meeting_id,)) if meeting_id else []
        notes=meeting[0]['notes'] if meeting else ''
        query=query[:2000]
        documents=tuple((r['id'],r['sha256'],hashlib.sha256(r['pages_json'].encode()).hexdigest()) for r in rows)
        key=(notes,bool(edits),tuple(added),tuple(removed),documents,query)
        with self.context_lock:
            if key in self.context_cache:
                self.context_cache.move_to_end(key)
                return deepcopy(self.context_cache[key])
        pages=[]
        for row in rows:
            pages.extend({**p,'document_id':row['id']} for p in json.loads(row['pages_json']))
        result=retrieve(pages,query)
        result['terms']=list(dict.fromkeys(added+keywords(notes,limit=30)+[t for t in result['terms'] if t not in removed]))[:80]
        result['fingerprint']=hashlib.sha256(('materials-v3:'+':'.join(sha+':'+page_hash for _,sha,page_hash in documents)).encode()).hexdigest() if rows else ''
        if edits:
            result['fingerprint']=hashlib.sha256((result['fingerprint']+json.dumps([added,removed],ensure_ascii=False)).encode()).hexdigest()
        if notes:
            result['fingerprint']=hashlib.sha256((result['fingerprint']+notes).encode()).hexdigest()
        result['notes']=notes
        result['has_custom_terms']=bool(added or notes)
        result['document_count']=len(rows);result['page_count']=len(pages)
        with self.context_lock:
            self.context_cache[key]=deepcopy(result)
            while len(self.context_cache)>32:self.context_cache.popitem(last=False)
        return result
    def retry(self,id):
        with self.db.connect() as db:
            row=db.execute('SELECT state,path FROM meeting_materials WHERE id=?',(id,)).fetchone()
            if not row:raise HTTPException(404,'Material not found')
            if row['state']!='failed':raise HTTPException(409,'Only a failed import can be retried')
            if not Path(row['path']).is_file():raise HTTPException(409,'Source file is missing; import the file again')
            db.execute("UPDATE meeting_materials SET state='queued',error=NULL WHERE id=?",(id,))
        logger.info('materials.retry_requested',extra={'context':{'document_id':id}})
    def reextract(self,id):
        with self.db.connect() as db:
            row=db.execute('SELECT state,path FROM meeting_materials WHERE id=?',(id,)).fetchone()
            if not row:raise HTTPException(404,'Material not found')
            if row['state'] not in ('ready','failed'):raise HTTPException(409,'Wait for the current extraction to finish')
            if not Path(row['path']).is_file():raise HTTPException(409,'Source file is missing; import it again')
            db.execute('DELETE FROM material_cache WHERE sha256=(SELECT sha256 FROM meeting_materials WHERE id=?)',(id,))
            db.execute("UPDATE meeting_materials SET state='queued',pages_json='[]',completed=0,total=0,error=NULL,warning=NULL WHERE id=?",(id,))
        logger.info('materials.reextract_requested',extra={'context':{'document_id':id}})
    def read_image(self,data,suffix):
        import tempfile
        if self.stopping.is_set():raise MaterialInterrupted()
        with tempfile.NamedTemporaryFile(dir=self.root,suffix=suffix,delete=False) as file:
            path=Path(file.name);file.write(data)
        try:
            rows=list(self.pdf_pages(path,1))
            row=rows[0] if rows else {}
            return row.get('text',''),row.get('warning',''),row.get('ocr_engine','none')
        except MaterialInterrupted:raise
        except Exception:
            logger.warning('materials.image_ocr_failed')
            return '', 'Embedded image OCR failed; native Hebrew/English text was preserved','failed'
        finally:path.unlink(missing_ok=True)
    def terminate_child(self,child):
        # Stop OCR descendants before their helper so no orphan retains images/models.
        try:children=psutil.Process(child.pid).children(recursive=True)
        except psutil.NoSuchProcess:children=[]
        for process in children:
            try:process.kill()
            except psutil.NoSuchProcess:pass
        if child.poll() is None:
            try:child.terminate()
            except ProcessLookupError:pass
    def remove(self,id):
        rows=self.db.all('SELECT path FROM meeting_materials WHERE id=?',(id,))
        if not rows:raise HTTPException(404,'Material not found')
        with self.db.connect() as db:db.execute('DELETE FROM meeting_materials WHERE id=?',(id,))
        path=Path(rows[0]['path'])
        if path.parent.resolve()==self.root.resolve():path.unlink(missing_ok=True)
        logger.info('materials.removed',extra={'context':{'document_id':id}})
    def remove_meeting(self,id):
        with self.db.connect() as db:db.execute('DELETE FROM material_term_edits WHERE target=?',(id,))
        for row in self.db.all('SELECT id FROM meeting_materials WHERE meeting_id=?',(id,)):self.remove(row['id'])
    def run(self):
        from ..monitoring.priority import lower_processing_priority
        lower_processing_priority()
        while not self.stopping.is_set():
            try:
                if self.step():continue
            except Exception:logger.exception('materials.worker_failed')
            self.stopping.wait(.5)
    def step(self):
        if not self.work_lock.acquire(blocking=False):return False
        try:return self._step()
        finally:self.work_lock.release()
    def _step(self):
        if time.monotonic()<self.retry_at:return False
        jobs=self.db.all("SELECT * FROM meeting_materials WHERE state='queued' ORDER BY rowid LIMIT 1")
        if not jobs:return False
        # Another attachment of these bytes may have finished while this job waited.
        cached=next((r for r in self.db.all('SELECT * FROM material_cache WHERE sha256=?',(jobs[0]['sha256'],)) if current_extraction(r['pages_json'])),None)
        if cached and not jobs[0]['completed']:
            with self.db.connect() as db:
                db.execute("UPDATE meeting_materials SET state='ready',pages_json=?,completed=?,total=?,warning=?,error=NULL WHERE id=?",(cached['pages_json'],cached['completed'],cached['total'],cached['warning'],jobs[0]['id']))
            return True
        if psutil.virtual_memory().available<768*1024**2:return False
        return self.extract(jobs[0])
    @audited('materials.extraction',lambda self,job:{'document_id':job['id'],'meeting_id':job['meeting_id'],'saved_pages':job['completed']})
    def extract(self,job):
        pages=json.loads(job['pages_json'])
        if pages and not current_extraction(job['pages_json']):pages=[]
        with self.db.connect() as db:db.execute("UPDATE meeting_materials SET state='extracting',error=NULL WHERE id=?",(job['id'],))
        try:
            iterator=self.pdf_pages(job['path'],len(pages)+1) if Path(job['path']).suffix=='.pdf' else pptx_pages(job['path'],self.read_image,start_page=len(pages)+1)
            for page in iterator:
                if page['page']<=len(pages):continue
                if self.stopping.is_set() or not self.db.all('SELECT 1 FROM meeting_materials WHERE id=?',(job['id'],)):raise MaterialInterrupted()
                if sum(len(p['text']) for p in pages)+len(page['text'])>2_000_000:raise ValueError('Lecture text exceeds the 2 million character limit; split the document')
                page['extractor_version']=2;page['terms']=keywords(page['text']);pages.append(page)
                logger.info('materials.page_read',extra={'context':{'document_id':job['id'],'page':page['page'],'total':page.get('total'),'ocr_engine':page.get('ocr_engine','none'),'text_chars':len(page['text']),'has_hebrew':bool(re.search('[א-ת]',page['text'])),'has_english':bool(re.search('[A-Za-z]',page['text']))}})
                with self.db.connect() as db:db.execute('UPDATE meeting_materials SET pages_json=?,completed=?,total=?,warning=? WHERE id=?',(json.dumps(pages,ensure_ascii=False),len(pages),page.get('total',len(pages)),'; '.join(dict.fromkeys(p.get('warning','') for p in pages if p.get('warning')))[:500] or None,job['id']))
            if not any(p['text'].strip() for p in pages):raise ValueError('No readable text found. Use a text PDF/PPTX or an OCR-capable PDF extractor')
            with self.db.connect() as db:
                db.execute("UPDATE meeting_materials SET state='ready',error=NULL WHERE id=?",(job['id'],))
                db.execute("INSERT OR REPLACE INTO material_cache SELECT sha256,filename,pages_json,completed,total,warning FROM meeting_materials WHERE id=?",(job['id'],))
            logger.info('materials.ready',extra={'context':{'meeting_id':job['meeting_id'],'document_id':job['id'],'pages':len(pages)}})
        except MaterialInterrupted:
            with self.db.connect() as db:db.execute("UPDATE meeting_materials SET state='queued',error='Paused; extracted pages are saved' WHERE id=?",(job['id'],))
            self.retry_at=time.monotonic()+5
        except Exception as exc:
            logger.warning('materials.extraction_failed',extra={'context':{'document_id':job['id'],'error_type':type(exc).__name__}})
            message=str(exc) if isinstance(exc,ValueError) else 'Document extraction failed. Try exporting the slides as PDF or check app.log.'
            with self.db.connect() as db:db.execute("UPDATE meeting_materials SET state='failed',error=? WHERE id=?",(message[:240],job['id']))
        return True
    def pdf_pages(self,path,start):
        if not self.helper.is_file():raise ValueError('PDF extractor is missing; rebuild the app with scripts/build-material-extractor.sh')
        child=subprocess.Popen([str(self.helper),str(path),str(start),str(os.getpid())],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        self.child=child;abort=Event();monitor_done=Event();last_output=[time.monotonic()];timed_out=Event()
        def monitor():
            process=psutil.Process(child.pid)
            while not monitor_done.wait(.25):
                try:
                    if time.monotonic()-last_output[0]>180:
                        timed_out.set();self.terminate_child(child);return
                    rss=process.memory_info().rss
                    for descendant in process.children(recursive=True):
                        try:rss+=descendant.memory_info().rss
                        except psutil.NoSuchProcess:pass
                    if self.stopping.is_set() or rss>768*1024**2 or psutil.virtual_memory().available<384*1024**2:
                        abort.set();self.terminate_child(child);return
                except psutil.NoSuchProcess:return
        watcher=Thread(target=monitor,daemon=True);watcher.start()
        try:
            total=0
            for line in child.stdout:
                if abort.is_set() or self.stopping.is_set():raise MaterialInterrupted()
                last_output[0]=time.monotonic()
                if len(line)>250_000:raise ValueError('PDF page output exceeds safety limit')
                row=json.loads(line)
                if row['type']=='plan':total=row['total'];continue
                if row['type']=='page':yield {k:v for k,v in row.items() if k!='type'}|{'total':total}
            code=child.wait(timeout=5)
            if timed_out.is_set():raise ValueError('PDF page extraction timed out; try exporting the document again')
            if abort.is_set() or self.stopping.is_set():raise MaterialInterrupted()
            if code:raise ValueError('PDF could not be read. Check that it is unlocked and valid, or export it again')
        finally:
            monitor_done.set();watcher.join(timeout=1)
            if child.poll() is None:self.terminate_child(child)
            try:child.wait(timeout=2)
            except subprocess.TimeoutExpired:child.kill();child.wait(timeout=2)
            child.stdout.close();self.child=None
