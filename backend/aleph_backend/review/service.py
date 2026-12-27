from ..monitoring.audit import audited, emit, span
from .engine import ReviewProviderError
from ..monitoring.control import ProcessingPaused
import json
import logging
import re
import traceback
from difflib import SequenceMatcher
from threading import RLock, Event
from uuid import uuid4
from fastapi import HTTPException
from .text import cosmetic, bulk_eligible, wording, protected_facts, unsupported_completion, grammar_only

logger=logging.getLogger(__name__)
PHASES=['queued','context','correction','audio','validation','ready']


MAX_PIECE_CHARS=700
MAX_BATCH_CHARS=1000
MAX_BATCH_ROWS=4
MAX_CONTEXT_ROWS=12


def pieces(rows):
    """Split long passages into bounded review units while preserving exact spans."""
    result=[]
    for row in rows:
        text=row['transcript'];left=0;number=0
        while left<len(text):
            right=min(len(text),left+MAX_PIECE_CHARS)
            if right<len(text):
                boundary=max(text.rfind(' ',left,right),text.rfind('\n',left,right))
                if boundary>left+MAX_PIECE_CHARS//2:right=boundary
            raw=text[left:right];trimmed=raw.strip()
            if trimmed:
                start=left+len(raw)-len(raw.lstrip())
                end=right-(len(raw)-len(raw.rstrip()))
                number+=1
                unit_id=row['id'] if len(text)<=MAX_PIECE_CHARS else -(row['id']*1_000_000+number)
                result.append({**row,'id':unit_id,'transcript':trimmed,'_source_id':row['id'],'_left':start,'_right':end})
            left=right
    return result


def batches(rows,max_rows=MAX_BATCH_ROWS,max_seconds=None):
    result=[];current=[];size=0
    for row in rows:
        length=len(row['transcript'])
        if current and (size+length>MAX_BATCH_CHARS or len(current)>=max_rows or (max_seconds and row['end_sec']-current[0]['start_sec']>max_seconds)):result.append(current);current=[];size=0
        current.append(row);size+=length
    if current:result.append(current)
    return result


def compact_context(analysis):
    result={'domains':analysis['domains'][:2],'languages':analysis['languages'][:4],
            'vocabulary':[str(v)[:80] for v in analysis['vocabulary'][:10]],
            'entities':[{'value':e['value'][:80],'kind':e['kind'][:24]} for e in analysis['entities'][:8]]}
    while len(json.dumps(result,ensure_ascii=False))>900:
        if result['entities']:result['entities'].pop()
        elif result['vocabulary']:result['vocabulary'].pop()
        else:break
    return result


def assemble(rows,edits):
    """Merge piece-level corrections into one proposal per original passage."""
    result=[]
    for row in rows:
        changes=edits.get(row['id'],[])
        if not changes:continue
        text=row['transcript']
        for change in sorted(changes,key=lambda c:c['left'],reverse=True):
            text=text[:change['left']]+change['text']+text[change['right']:]
        blocked=protected_facts(text)!=protected_facts(row['transcript'])
        if cosmetic(dict(original=row['transcript'],proposed=text,blocked=blocked)):continue
        uncertain=any(c['uncertain'] for c in changes) or blocked or SequenceMatcher(None,text,row['transcript']).ratio()<.5
        if text==row['transcript'] and not uncertain:continue
        result.append(dict(segment_id=row['id'],original=row['transcript'],proposed=text,
            reason='; '.join(dict.fromkeys(c['reason'] for c in changes))[:1000],uncertain=uncertain,
            blocked=blocked,start_sec=row['start_sec'],end_sec=row['end_sec']))
    return result

class ReviewCancelled(Exception): pass

class ReviewService:
    def __init__(self,db,segments,engine,verifier=None,release=None):
        self.db,self.segments,self.engine=db,segments,engine
        self.verifier,self.release=verifier,release
        self.lock=RLock()
        self.shutdown=Event()
        self.context_provider=None
    @audited('review.section', lambda self, job, phase, section, compute, **kwargs: {'review_id':job['id'],'meeting_id':job['meeting_id'],'phase':phase,'section':section})
    def checkpoint(self,job,phase,section,compute,validate=None):
        self.check(job)
        saved=self.db.all('SELECT result_json FROM review_checkpoints WHERE review_id=? AND phase=? AND section=?',(job['id'],phase,section))
        emit('audit.checkpoint', cache_hit=bool(saved))
        if saved:
            result=json.loads(saved[0]['result_json'])
            try:
                if validate:validate(result)
                return result
            except ValueError:
                emit('audit.checkpoint_invalid',phase=phase,section=section,reason='invalid_model_result')
                with self.db.connect() as db:db.execute('DELETE FROM review_checkpoints WHERE review_id=? AND phase=? AND section=?',(job['id'],phase,section))
        result=compute()
        if validate:validate(result)
        # Save a completed call even when shutdown was requested during inference.
        with span('review.checkpoint_write'), self.db.connect() as db:
            if not db.execute('SELECT 1 FROM review_jobs WHERE id=?',(job['id'],)).fetchone():raise ReviewCancelled()
            db.execute('INSERT INTO review_checkpoints VALUES(?,?,?,?)',(job['id'],phase,section,json.dumps(result,ensure_ascii=False)))
        self.check(job)
        return result

    def context_parts(self,job,units):
        def plan():
            # Older jobs indexed context checkpoints using four-row batches.
            # Preserve those exact completed sections, regroup only their tail.
            saved=self.db.all("SELECT section FROM review_checkpoints WHERE review_id=? AND phase='context' ORDER BY section",(job['id'],))
            legacy=batches(units)
            count=saved[-1]['section']+1 if saved else 0
            prefix=legacy[:count]
            consumed=sum(len(part) for part in prefix)
            return [[r['id'] for r in part] for part in prefix+batches(units[consumed:],MAX_CONTEXT_ROWS)]
        ids=self.checkpoint(job,'context_plan',0,plan)
        if [id for part in ids for id in part]!=[r['id'] for r in units]:raise ValueError('Invalid saved context plan')
        lookup={r['id']:r for r in units}
        return [[lookup[id] for id in part] for part in ids]

    def unload_review_model(self,strict=False):
        unload=getattr(self.engine,'unload',None)
        if unload:
            try:unload()
            except Exception as exc:
                logger.warning('review.model_unload_failed',extra={'context':{'error_type':type(exc).__name__}})
                if strict:raise RuntimeError('Could not unload review model before audio inference') from None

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
            queued=db.execute("SELECT 1 FROM processing_queue WHERE meeting_id=? AND state IN ('queued','running','stopping')",(id,)).fetchone()
            own_job=db.execute("SELECT 1 FROM processing_queue WHERE meeting_id=? AND stage='review' AND state='running'",(id,)).fetchone()
            if queued and not own_job:raise HTTPException(409,'This meeting has queued processing; enqueue review after it instead')
            if meeting['accurate_status'] in ('pending','failed') or meeting['diarization_status'] in ('pending','failed') or db.execute("SELECT 1 FROM chunks WHERE meeting_id=? AND status!='done'",(id,)).fetchone():
                raise HTTPException(409,'Finish transcription and speaker labeling before reviewing')
            rows=[dict(r) for r in db.execute('SELECT * FROM segments WHERE meeting_id=? ORDER BY start_sec,id',(id,))]
            if not rows:raise HTTPException(409,'There is no transcript to review')
            batches(pieces(rows))
            old=db.execute('SELECT * FROM review_jobs WHERE meeting_id=?',(id,)).fetchone()
            if old and (old['state'] in ('queued','running') or (old['state']=='ready' and any(not cosmetic(p) for p in db.execute("SELECT * FROM review_proposals WHERE review_id=? AND decision='pending'",(old['id'],))))):
                raise HTTPException(409,'Resolve existing suggestions or cancel the running review first')
            if not self.engine.available():raise HTTPException(503,'Review model unavailable. Check Settings → Review and run Test connection.')
            if old and old['state'] in ('failed','blocked','cancelled','paused'):
                db.execute('UPDATE meetings SET processing_paused=0,processing_requested=1 WHERE id=?',(id,))
                db.execute("UPDATE review_jobs SET state='queued',cancel_requested=0,error=NULL,message='Resuming saved sections' WHERE id=?",(old['id'],))
                return {**dict(old),'state':'queued','message':'Resuming saved sections','analysis':json.loads(old['analysis_json'] or '{}'),'proposals':[]}
            db.execute('UPDATE meetings SET processing_paused=0,processing_requested=1 WHERE id=?',(id,))
            db.execute('DELETE FROM review_jobs WHERE meeting_id=?',(id,))
            db.execute("INSERT INTO review_jobs(id,meeting_id,state,phase,message) VALUES(?,?,'queued','queued','Waiting for the processing worker')",(uuid4().hex,id))
        logger.info('review.queued',extra={'context':{'meeting_id':id}})
        return self.status(id)
    def check(self,job):
        if self.shutdown.is_set():raise ReviewCancelled()
        rows=self.db.all('SELECT cancel_requested FROM review_jobs WHERE id=?',(job['id'],))
        if not rows or rows[0]['cancel_requested']:raise ReviewCancelled()
        if self.db.all('SELECT 1 FROM meetings WHERE (id=? AND processing_paused=1) OR end_time IS NULL LIMIT 1',(job['meeting_id'],)):raise ProcessingPaused()
    def progress(self,job,phase,completed,total,message):
        self.check(job)
        with self.db.connect() as db:
            db.execute("UPDATE review_jobs SET state='running',phase=?,completed=?,total=?,message=? WHERE id=?",(phase,completed,total,message,job['id']))
        emit('audit.progress', review_id=job['id'], meeting_id=job['meeting_id'], phase=phase, completed=completed, total=total)
        logger.info('review.progress',extra={'context':{'review_id':job['id'],'phase':phase,'completed':completed,'total':total}})
    def run_next(self,job_id=None):
        jobs=self.db.all("SELECT j.* FROM review_jobs j JOIN meetings m ON m.id=j.meeting_id WHERE j.state='queued' AND m.processing_paused=0 AND (? IS NULL OR j.id=?) ORDER BY j.rowid LIMIT 1",(job_id,job_id))
        if not jobs:return False
        job=jobs[0]
        try:self.run(job)
        except ProcessingPaused:
            with self.db.connect() as db:
                row=db.execute('SELECT j.cancel_requested,m.processing_paused FROM review_jobs j JOIN meetings m ON m.id=j.meeting_id WHERE j.id=?',(job['id'],)).fetchone()
                if row:
                    state='cancelled' if row['cancel_requested'] else 'paused' if row['processing_paused'] else 'queued'
                    message='Review cancelled; saved sections retained' if state=='cancelled' else 'Review paused; completed sections saved' if state=='paused' else 'Waiting to resume saved sections after the current recording'
                    db.execute('UPDATE review_jobs SET state=?,message=? WHERE id=?',(state,message,job['id']))
        except ReviewCancelled:
            with self.db.connect() as db:db.execute("UPDATE review_jobs SET state=?,message=? WHERE id=?",('queued' if self.shutdown.is_set() else 'cancelled','Review interrupted; saved sections will resume' if self.shutdown.is_set() else 'Review cancelled; saved sections retained',job['id']))
        except Exception as exc:
            # Do not log generated text, prompts, entities, or exception response bodies.
            logger.error('review.failed',extra={'context':{'review_id':job['id'],'error_type':type(exc).__name__,'frames':[{'file':f.filename,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(exc.__traceback__)]}})
            error = str(exc) if isinstance(exc, ReviewProviderError) else 'Review or audio check failed. Test the review model in Settings and check retained audio before retrying.'
            with self.db.connect() as db:
                db.execute("UPDATE review_jobs SET state='failed',message='Review failed; transcript unchanged',error=? WHERE id=?", (error, job['id']))
        finally:
            self.unload_review_model()
            if self.release:self.release()
        return True
    @audited('review.run', lambda self, job: {'review_id':job['id'],'meeting_id':job['meeting_id']})
    def run(self,job):
        if self.release:self.release()
        rows=self.segments.list(job['meeting_id'])
        meeting=self.db.all('SELECT ingestion_cleanup FROM meetings WHERE id=?',(job['meeting_id'],))[0]
        if meeting['ingestion_cleanup']:
            from ..transcription.fragments import reading_rows
            allowed={id for row in reading_rows(rows) if not row['suppressed_fragment'] for id in row['_source_ids']}
            rows=[row for row in rows if row['id'] in allowed]
        units=pieces(rows);parts=batches(units,max_rows=24,max_seconds=35) if meeting['ingestion_cleanup'] else batches(units)
        material=self.context_provider(job['meeting_id']) if self.context_provider else {}
        strict=bool((material.get('document_count') or material.get('has_custom_terms')) or meeting['ingestion_cleanup'])
        snapshot={'version':2 if strict else 1,'materials':material.get('fingerprint',''),'model':getattr(self.engine,'model',None),'rows':[{k:r[k] for k in ('id','transcript','start_sec','end_sec')} for r in rows]}
        if getattr(self.engine, 'provider', 'ollama') != 'ollama':
            snapshot['provider'] = self.engine.provider
        if not strict:snapshot.pop('materials',None)
        saved=self.checkpoint(job,'source',0,lambda:snapshot)
        if saved!=snapshot:
            emit('audit.checkpoints_invalidated', reason='source_or_model_changed')
            # Invalidate incompatible saved results together, never mix sources/models.
            with self.db.connect() as db:
                db.execute('DELETE FROM review_checkpoints WHERE review_id=?',(job['id'],))
                db.execute('UPDATE review_jobs SET analysis_json=NULL WHERE id=?',(job['id'],))
            self.checkpoint(job,'source',0,lambda:snapshot)
        resume_residency=getattr(self.engine,'resume_residency',None)
        if resume_residency and self.db.all("SELECT 1 FROM review_checkpoints WHERE review_id=? AND phase IN ('context','correction') LIMIT 1",(job['id'],)):
            resume_residency()
        context_parts=[] if (material.get('document_count') or material.get('has_custom_terms')) else self.context_parts(job,units)
        emit('audit.review_plan', segment_count=len(rows), unit_count=len(units), section_count=len(parts), context_section_count=len(context_parts), context_max_rows=MAX_CONTEXT_ROWS, transcript_chars=sum(len(r['transcript']) for r in rows), model=getattr(self.engine,'model',None), max_piece_chars=MAX_PIECE_CHARS, max_batch_chars=MAX_BATCH_CHARS, max_batch_rows=MAX_BATCH_ROWS)
        analysis={'domains':[],'languages':[],'entities':[],'vocabulary':[]}
        if (material.get('document_count') or material.get('has_custom_terms')):
            self.progress(job,'context',material['page_count'],material['page_count'],'Context extracted from lecture materials locally; no LLM scan')
            analysis.update(domains=['Lecture materials'],languages=['he','en'],vocabulary=material['terms'],material_sources=material['sources'])
            with self.db.connect() as db:db.execute('UPDATE review_jobs SET analysis_json=? WHERE id=?',(json.dumps(analysis,ensure_ascii=False),job['id']))
        for index,part in enumerate(context_parts):
            self.progress(job,'context',index,len(context_parts),f'Analyzing context and entities: section {index+1} of {len(context_parts)}')
            data=[{'id':r['id'],'text':r['transcript']} for r in part]
            incremental=getattr(self.engine,'context_incremental',None)
            known=compact_context(analysis)
            found=self.checkpoint(job,'context',index,lambda:incremental(data,known) if incremental else self.engine.context(data))
            if found['domain'] not in analysis['domains']:analysis['domains'].append(found['domain'])
            analysis['domains']=analysis['domains'][:6]
            analysis['vocabulary']=list(dict.fromkeys(analysis['vocabulary']+found.get('vocabulary',[])))[:60]
            analysis['languages']=list(dict.fromkeys(analysis['languages']+found['languages']))[:8]
            for entity in found['entities']:
                ids=[r['_source_id'] for r in part if r['id'] in entity['evidence_ids'] and entity['value'] in r['transcript']]
                if ids and len(analysis['entities'])<100 and not any(e['value']==entity['value'] for e in analysis['entities']):
                    analysis['entities'].append({**entity,'evidence_ids':ids})
            with self.db.connect() as db:db.execute('UPDATE review_jobs SET analysis_json=?,completed=? WHERE id=?',(json.dumps(analysis,ensure_ascii=False),index+1,job['id']))
        edits={}
        for index,part in enumerate(parts):
            self.progress(job,'correction',index,len(parts),f'Checking wording: section {index+1} of {len(parts)}')
            first=units.index(part[0]);last=first+len(part)
            neighbors=[r['transcript'][:300] for r in units[max(0,first-3):first]+units[last:last+3]]
            local=self.context_provider(job['meeting_id'],' '.join(r['transcript'] for r in part)) if (material.get('document_count') or material.get('has_custom_terms')) else {}
            compact=compact_context({**analysis,'vocabulary':local.get('terms') or analysis['vocabulary']})
            if material.get('notes'):
                compact['recording_notes_context_only']=material['notes'][:6000]
            def validate_changes(changes):
                allowed={r['id'] for r in part};seen=set()
                for change in changes:
                    id=change['segment_id']
                    if id not in allowed or id in seen:raise ValueError('Invalid/duplicate segment id in review output')
                    seen.add(id)
                    if not change['proposed'].strip() or len(change['proposed'])>1400:raise ValueError('Invalid review text')
            changes=self.checkpoint(job,'correction',index,lambda:self.engine.correct([{'id':r['id'],'text':r['transcript']} for r in part],compact,neighbors),validate=validate_changes)
            allowed={r['id']:r for r in part};seen=set()
            for change in changes:
                id=change['segment_id']
                if id not in allowed or id in seen:raise ValueError('Invalid/duplicate segment id in review output')
                seen.add(id);row=allowed[id];text=change['proposed'].strip()
                if not text or len(text)>1400:raise ValueError('Invalid review text')
                if strict and grammar_only(row['transcript'],text):continue
                completion=strict and unsupported_completion(row['transcript'],text)
                if completion:
                    text=row['transcript'];change={**change,'uncertain':True,'reason':'Unsupported sentence completion; listen to original audio.'}
                blocked=protected_facts(text)!=protected_facts(row['transcript']) if strict else re.findall(r'\d+(?:[.,:/-]\d+)*',text)!=re.findall(r'\d+(?:[.,:/-]\d+)*',row['transcript'])
                if cosmetic(dict(original=row['transcript'],proposed=text,blocked=blocked)):continue
                uncertain=(strict and text!=row['transcript']) or change['uncertain'] or blocked or SequenceMatcher(None,text,row['transcript']).ratio()<.5
                if text==row['transcript'] and not uncertain:continue
                edits.setdefault(row['_source_id'],[]).append(dict(left=row['_left'],right=row['_right'],text=text,reason=change['reason'],uncertain=uncertain))
            with self.db.connect() as db:db.execute('UPDATE review_jobs SET completed=? WHERE id=?',(index+1,job['id']))
        with span('review.assemble'):
            proposals=assemble(rows,edits)
        # Confidence flags trigger audio checks even when the LLM offers no edit.
        by_segment={p['segment_id']:p for p in proposals}
        for row in rows:
            if not row.get('recognition_uncertain'):continue
            if row['id'] in by_segment:
                by_segment[row['id']]['uncertain']=True
            else:
                proposals.append(dict(segment_id=row['id'],original=row['transcript'],proposed=row['transcript'],reason='Low recognition confidence. Listen to the retained audio before correcting this passage.',uncertain=True,blocked=False,start_sec=row['start_sec'],end_sec=row['end_sec']))
        emit('audit.proposals', proposal_count=len(proposals), uncertain_count=sum(bool(p['uncertain']) for p in proposals), blocked_count=sum(bool(p['blocked']) for p in proposals))
        chunks=self.db.all('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(job['meeting_id'],))
        from pathlib import Path
        audio=bool(chunks) and all(Path(c['path']).is_file() for c in chunks)
        uncertain=[p for p in proposals if p['uncertain']]
        self.unload_review_model(strict=bool(audio and self.verifier and uncertain))
        self.progress(job,'audio',0,len(uncertain) if audio and self.verifier else 0,
                      'Audio unavailable; continuing with text-only review' if not audio else 'Rechecking uncertain passages against retained audio')
        for index,proposal in enumerate(uncertain if audio and self.verifier else []):
            self.progress(job,'audio',index,len(uncertain),f'Audio recheck: passage {index+1} of {len(uncertain)}')
            try:
                proposal['audio_evidence']=self.checkpoint(job,'audio',index,lambda:self.verifier(chunks,proposal['start_sec'],proposal['end_sec'],analysis))
            except (ReviewCancelled,ProcessingPaused):raise
            except Exception:
                logger.exception('review.audio_recheck_failed',extra={'context':{'meeting_id':job['meeting_id'],'segment_id':proposal['segment_id']}})
                proposal['audio_evidence']=''
            self.check(job)
        for proposal in uncertain:
            evidence=proposal.get('audio_evidence','')
            needs_audio=strict or bool(audio and self.verifier) or any(r['id']==proposal['segment_id'] and r.get('recognition_uncertain') for r in rows)
            proposal['audio_unresolved']=int(needs_audio and (not evidence or wording(evidence)!=wording(proposal['proposed'])))
            if proposal['audio_unresolved']:proposal['reason']='Needs listening: audio did not corroborate the proposed wording. '+proposal['reason']
        self.progress(job,'validation',0,1,'Preparing comparison; no changes have been applied')
        with span('review.commit'), self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current=db.execute('SELECT cancel_requested FROM review_jobs WHERE id=?',(job['id'],)).fetchone()
            if not current or current['cancel_requested']:raise ReviewCancelled()
            for p in proposals:
                stored=db.execute('SELECT transcript FROM segments WHERE id=? AND meeting_id=?',(p['segment_id'],job['meeting_id'])).fetchone()
                if not stored or stored['transcript']!=p['original']:raise ValueError('Transcript changed during review')
                db.execute('''INSERT INTO review_proposals(review_id,segment_id,original,proposed,reason,uncertain,blocked,start_sec,audio_evidence,audio_unresolved)
                    VALUES(?,?,?,?,?,?,?,?,?,?)''',(job['id'],p['segment_id'],p['original'],p['proposed'],p['reason'],int(p['uncertain']),int(p['blocked']),p['start_sec'],p.get('audio_evidence'),p.get('audio_unresolved',0)))
            db.execute("UPDATE review_jobs SET state='ready',phase='ready',completed=1,total=1,message=?,audio_available=? WHERE id=?",(f'{len(proposals)} suggestions ready for your decisions',int(audio),job['id']))
    def decide(self,id,proposal_id,decision):
        if decision not in ('accepted','rejected','pending'):raise HTTPException(422,'Invalid decision')
        with self.lock,self.db.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            p=db.execute('''SELECT p.* FROM review_proposals p JOIN review_jobs j ON p.review_id=j.id
                WHERE p.id=? AND j.meeting_id=? AND j.state='ready' ''',(proposal_id,id)).fetchone()
            if not p:raise HTTPException(404,'Review suggestion not found')
            if decision=='accepted' and cosmetic(p):raise HTTPException(422,'Punctuation-only suggestions are ignored')
            if decision=='accepted' and p['blocked']:raise HTTPException(422,'A number, unit, charge or formula changed; this suggestion cannot be applied')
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
            proposals=[p for p in db.execute('''SELECT p.* FROM review_proposals p JOIN segments s ON s.id=p.segment_id
                JOIN meetings m ON m.id=s.meeting_id WHERE p.review_id=? AND
                (m.only_speaker IS NULL OR s.speaker=m.only_speaker OR s.speaker IS NULL OR s.speaker_uncertain=1)''',(job['id'],)) if bulk_eligible(p)]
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
