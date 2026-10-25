import json
import logging
import re
import traceback
from difflib import SequenceMatcher
from threading import RLock, Event
from uuid import uuid4
from fastapi import HTTPException
from .text import cosmetic, bulk_eligible

logger=logging.getLogger(__name__)
PHASES=['queued','context','correction','audio','validation','ready']


def batches(rows):
    result=[];current=[];size=0
    for row in rows:
        length=len(row['transcript'])
        if length>3500: raise HTTPException(422,'A transcript passage is too long for review (3500 character limit)')
        if current and (size+length>2500 or len(current)>=8): result.append(current);current=[];size=0
        current.append(row);size+=length
    if current: result.append(current)
    return result

class ReviewCancelled(Exception): pass

class ReviewService:
    def __init__(self,db,segments,engine,verifier=None,release=None):
        self.db,self.segments,self.engine=db,segments,engine
        self.verifier,self.release=verifier,release
        self.lock=RLock()
        self.shutdown=Event()
    def status(self,id):
        rows=self.db.all('SELECT * FROM review_jobs WHERE meeting_id=?',(id,))
        if not rows:return None
        job=rows[0];job['analysis']=json.loads(job.pop('analysis_json') or '{}')
        job['proposals']=self.db.all('SELECT * FROM review_proposals WHERE review_id=? ORDER BY start_sec,id',(job['id'],))
        # Existing reviews also hide old pending punctuation/style suggestions.
        # Accepted/rejected decisions remain visible as historical decisions.
        job['proposals']=[p for p in job['proposals'] if p['decision']!='pending' or not cosmetic(p)]
        if job['state']=='ready':job['message']=f"{len(job['proposals'])} suggestions ready for your decisions"
        return job
    def start(self,id):
        with self.lock,self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            meeting=db.execute('SELECT * FROM meetings WHERE id=?',(id,)).fetchone()
            if not meeting:raise HTTPException(404,'Meeting not found')
            if not meeting['end_time']:raise HTTPException(409,'Stop recording before reviewing')
            if meeting['diarization_status'] in ('pending','failed') or db.execute("SELECT 1 FROM chunks WHERE meeting_id=? AND status!='done'",(id,)).fetchone():
                raise HTTPException(409,'Finish transcription and speaker labeling before reviewing')
            rows=[dict(r) for r in db.execute('SELECT * FROM segments WHERE meeting_id=? ORDER BY start_sec,id',(id,))]
            if not rows:raise HTTPException(409,'There is no transcript to review')
            batches(rows)
            old=db.execute('SELECT * FROM review_jobs WHERE meeting_id=?',(id,)).fetchone()
            if old and (old['state'] in ('queued','running') or (old['state']=='ready' and any(not cosmetic(p) for p in db.execute("SELECT * FROM review_proposals WHERE review_id=? AND decision='pending'",(old['id'],))))):
                raise HTTPException(409,'Resolve existing suggestions or cancel the running review first')
            if not self.engine.available():raise HTTPException(503,'Review model unavailable. Run scripts/setup-review.sh first.')
            db.execute('DELETE FROM review_jobs WHERE meeting_id=?',(id,))
            db.execute("INSERT INTO review_jobs(id,meeting_id,state,phase,message) VALUES(?,?,'queued','queued','Waiting for the processing worker')",(uuid4().hex,id))
        logger.info('review.queued',extra={'context':{'meeting_id':id}})
        return self.status(id)
    def check(self,job):
        if self.shutdown.is_set():raise ReviewCancelled()
        rows=self.db.all('SELECT cancel_requested FROM review_jobs WHERE id=?',(job['id'],))
        if not rows or rows[0]['cancel_requested']:raise ReviewCancelled()
    def progress(self,job,phase,completed,total,message):
        self.check(job)
        with self.db.connect() as db:
            db.execute("UPDATE review_jobs SET state='running',phase=?,completed=?,total=?,message=? WHERE id=?",(phase,completed,total,message,job['id']))
        logger.info('review.progress',extra={'context':{'review_id':job['id'],'phase':phase,'completed':completed,'total':total}})
    def run_next(self):
        jobs=self.db.all("SELECT * FROM review_jobs WHERE state='queued' ORDER BY rowid LIMIT 1")
        if not jobs:return False
        job=jobs[0]
        try:self.run(job)
        except ReviewCancelled:
            with self.db.connect() as db:db.execute("UPDATE review_jobs SET state='cancelled',message='Review cancelled; original transcript preserved' WHERE id=?",(job['id'],))
        except Exception as exc:
            # Do not log generated text, prompts, entities, or exception response bodies.
            logger.error('review.failed',extra={'context':{'review_id':job['id'],'error_type':type(exc).__name__,'frames':[{'file':f.filename,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(exc.__traceback__)]}})
            with self.db.connect() as db:db.execute("UPDATE review_jobs SET state='failed',message='Review failed; transcript unchanged',error='Local model or audio check failed. Check Ollama, available memory and retained audio, then retry.' WHERE id=?",(job['id'],))
        finally:
            if self.release:self.release()
        return True
    def run(self,job):
        if self.release:self.release()
        rows=self.segments.list(job['meeting_id']);parts=batches(rows)
        analysis={'domains':[],'languages':[],'entities':[],'vocabulary':[]}
        for index,part in enumerate(parts):
            self.progress(job,'context',index,len(parts),f'Analyzing context and entities: section {index+1} of {len(parts)}')
            found=self.engine.context([{'id':r['id'],'text':r['transcript']} for r in part]);self.check(job)
            if found['domain'] not in analysis['domains']:analysis['domains'].append(found['domain'])
            analysis['vocabulary']=list(dict.fromkeys(analysis['vocabulary']+found.get('vocabulary',[])))[:60]
            analysis['languages']=list(dict.fromkeys(analysis['languages']+found['languages']))[:8]
            for entity in found['entities']:
                ids=[r['id'] for r in part if r['id'] in entity['evidence_ids'] and entity['value'] in r['transcript']]
                if ids and len(analysis['entities'])<100 and not any(e['value']==entity['value'] for e in analysis['entities']):
                    analysis['entities'].append({**entity,'evidence_ids':ids})
            with self.db.connect() as db:db.execute('UPDATE review_jobs SET analysis_json=?,completed=? WHERE id=?',(json.dumps(analysis,ensure_ascii=False),index+1,job['id']))
        proposals=[]
        for index,part in enumerate(parts):
            self.progress(job,'correction',index,len(parts),f'Checking wording: section {index+1} of {len(parts)}')
            first=rows.index(part[0]);last=first+len(part)
            neighbors=[r['transcript'][:500] for r in rows[max(0,first-1):first]+rows[last:last+1]]
            compact={**analysis,'entities':analysis['entities'][:30]}
            changes=self.engine.correct([{'id':r['id'],'text':r['transcript']} for r in part],compact,neighbors);self.check(job)
            allowed={r['id']:r for r in part};seen=set()
            for change in changes:
                id=change['segment_id']
                if id not in allowed or id in seen:raise ValueError('Invalid/duplicate segment id in review output')
                seen.add(id);row=allowed[id];text=change['proposed'].strip()
                if not text or len(text)>6000:raise ValueError('Invalid review text')
                blocked=re.findall(r'\d+(?:[.,:/-]\d+)*',text)!=re.findall(r'\d+(?:[.,:/-]\d+)*',row['transcript'])
                if cosmetic(dict(original=row['transcript'],proposed=text,blocked=blocked)):continue
                uncertain=change['uncertain'] or blocked or SequenceMatcher(None,text,row['transcript']).ratio()<.5
                if text==row['transcript'] and not uncertain:continue
                proposals.append(dict(segment_id=id,original=row['transcript'],proposed=text,reason=change['reason'],uncertain=uncertain,blocked=blocked,start_sec=row['start_sec'],end_sec=row['end_sec']))
            with self.db.connect() as db:db.execute('UPDATE review_jobs SET completed=? WHERE id=?',(index+1,job['id']))
        chunks=self.db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(job['meeting_id'],))
        from pathlib import Path
        audio=bool(chunks) and all(Path(c['path']).is_file() for c in chunks)
        uncertain=[p for p in proposals if p['uncertain']]
        self.progress(job,'audio',0,len(uncertain) if audio and self.verifier else 0,
                      'Audio unavailable; continuing with text-only review' if not audio else 'Rechecking uncertain passages against retained audio')
        for index,proposal in enumerate(uncertain if audio and self.verifier else []):
            self.progress(job,'audio',index,len(uncertain),f'Audio recheck: passage {index+1} of {len(uncertain)}')
            proposal['audio_evidence']=self.verifier(chunks,proposal['start_sec'],proposal['end_sec'],analysis)
            self.check(job)
        self.progress(job,'validation',0,1,'Preparing comparison; no changes have been applied')
        with self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current=db.execute('SELECT cancel_requested FROM review_jobs WHERE id=?',(job['id'],)).fetchone()
            if not current or current['cancel_requested']:raise ReviewCancelled()
            for p in proposals:
                stored=db.execute('SELECT transcript FROM segments WHERE id=? AND meeting_id=?',(p['segment_id'],job['meeting_id'])).fetchone()
                if not stored or stored['transcript']!=p['original']:raise ValueError('Transcript changed during review')
                db.execute('''INSERT INTO review_proposals(review_id,segment_id,original,proposed,reason,uncertain,blocked,start_sec,audio_evidence)
                    VALUES(?,?,?,?,?,?,?,?,?)''',(job['id'],p['segment_id'],p['original'],p['proposed'],p['reason'],int(p['uncertain']),int(p['blocked']),p['start_sec'],p.get('audio_evidence')))
            db.execute("UPDATE review_jobs SET state='ready',phase='ready',completed=1,total=1,message=?,audio_available=? WHERE id=?",(f'{len(proposals)} suggestions ready for your decisions',int(audio),job['id']))
    def decide(self,id,proposal_id,decision):
        if decision not in ('accepted','rejected','pending'):raise HTTPException(422,'Invalid decision')
        with self.lock,self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            p=db.execute('''SELECT p.* FROM review_proposals p JOIN review_jobs j ON p.review_id=j.id
                WHERE p.id=? AND j.meeting_id=? AND j.state='ready' ''',(proposal_id,id)).fetchone()
            if not p:raise HTTPException(404,'Review suggestion not found')
            if decision=='accepted' and cosmetic(p):raise HTTPException(422,'Punctuation-only suggestions are ignored')
            if decision=='accepted' and p['blocked']:raise HTTPException(422,'A numeric fact changed; this suggestion cannot be applied')
            segment=db.execute('SELECT * FROM segments WHERE id=?',(p['segment_id'],)).fetchone()
            expected=p['proposed'] if p['decision']=='accepted' else p['original']
            if not segment or segment['transcript']!=expected:raise HTTPException(409,'Transcript changed; review this passage again')
            if decision=='accepted':
                db.execute('UPDATE segments SET original_transcript=COALESCE(original_transcript,transcript),transcript=? WHERE id=?',(p['proposed'],p['segment_id']))
            elif p['decision']=='accepted':db.execute('UPDATE segments SET transcript=? WHERE id=?',(p['original'],p['segment_id']))
            db.execute('UPDATE review_proposals SET decision=? WHERE id=?',(decision,proposal_id))
        return self.status(id)

    def accept_all(self,id):
        with self.lock,self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            job=db.execute("SELECT id FROM review_jobs WHERE meeting_id=? AND state='ready'",(id,)).fetchone()
            if not job:raise HTTPException(409,'No completed review is ready to accept')
            proposals=[p for p in db.execute('SELECT * FROM review_proposals WHERE review_id=?',(job['id'],)) if bulk_eligible(p)]
            # Validate the entire batch before changing any passage.
            for p in proposals:
                segment=db.execute('SELECT transcript FROM segments WHERE id=? AND meeting_id=?',(p['segment_id'],id)).fetchone()
                if not segment or segment['transcript']!=p['original']:
                    raise HTTPException(409,'Transcript changed; reload the review before accepting suggestions')
            for p in proposals:
                db.execute('UPDATE segments SET original_transcript=COALESCE(original_transcript,transcript),transcript=? WHERE id=?',(p['proposed'],p['segment_id']))
                db.execute("UPDATE review_proposals SET decision='accepted' WHERE id=?",(p['id'],))
        logger.info('review.accepted_all',extra={'context':{'meeting_id':id,'accepted_count':len(proposals)}})
        return {'accepted_count':len(proposals),'review':self.status(id)}
