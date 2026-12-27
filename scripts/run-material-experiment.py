#!/usr/bin/env python3
"""Private Nano ingestion trial, using retained audio and local cached models."""
import argparse
from datetime import datetime,timedelta
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import sqlite3
import sys
import tempfile
import time
import http.client
import socket
import psutil

_SERVICE=None
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from aleph_backend.config.config import Config
from aleph_backend.config.logging import configure_logging
from aleph_backend.main import Service
from aleph_backend.storage.database import Database
from aleph_backend.materials.service import MaterialService
from aleph_backend.transcription.accurate import audio_window
from aleph_backend.transcription.fragments import clean_segments,reading_rows
from aleph_backend.monitoring.priority import lower_processing_priority
import soundfile as sf


def write(path,data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2));tmp.replace(path)


def backend_idle(data):
    sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);sock.settimeout(1)
    try:
        sock.connect(str(data/'backend.sock'));connection=http.client.HTTPConnection('localhost',timeout=1);connection.sock=sock
        connection.request('GET','/health');response=json.loads(connection.getresponse().read())
        return not response.get('active_meeting_id') and response.get('processing',{}).get('stage')=='idle'
    except (OSError,ValueError):return True
    finally:sock.close()


def main():
    os.umask(0o077);lower_processing_priority()
    parser=argparse.ArgumentParser();parser.add_argument('--pdf',type=Path,required=True);parser.add_argument('--meeting',required=True);parser.add_argument('--folder',type=Path,required=True)
    parser.add_argument('--resume-saved-transcription',action='store_true',help='Retain completed ASR from the recorded earlier signature; audit the new review signature separately')
    args=parser.parse_args();folder=args.folder.resolve();folder.mkdir(parents=True,exist_ok=True)
    source=Config().data_dir
    with tempfile.TemporaryDirectory(prefix='aleph-trial-') as scratch:
        snapshot=Path(scratch)/'notes.sqlite3';shutil.copyfile(source/'notes.sqlite3',snapshot)
        wal=source/'notes.sqlite3-wal'
        if wal.exists():shutil.copyfile(wal,snapshot.with_name(snapshot.name+'-wal'))
        db=sqlite3.connect(snapshot);db.row_factory=sqlite3.Row
        meeting=dict(db.execute('SELECT * FROM meetings WHERE id=?',(args.meeting,)).fetchone())
        chunks=[dict(r) for r in db.execute('SELECT * FROM chunks WHERE meeting_id=? ORDER BY chunk_number',(args.meeting,))]
        original=[dict(r) for r in db.execute('SELECT * FROM segments WHERE meeting_id=? ORDER BY start_sec,id',(args.meeting,))]
    global _SERVICE
    configure_logging(folder/'data')
    svc=Service(Config(data_dir=folder/'data'));_SERVICE=svc
    with svc.db.connect() as db:
        db.execute("UPDATE review_jobs SET state='queued' WHERE state='running'")
        db.execute("UPDATE meeting_materials SET state='queued' WHERE state='extracting'")
    svc.safety_thread.start();svc.worker.sleep_guard.set_processing(True)
    # One-time real PDF ingestion, then reuse that extraction for each isolated clip session.
    docs=svc.materials.overview(None)['documents']
    if not docs:
        upload=folder/'upload.pdf';shutil.copyfile(args.pdf,upload);svc.materials.add(None,args.pdf.name,upload)
    for doc in svc.materials.overview(None)['documents']:
        if doc['state']=='failed':
            with svc.db.connect() as db:db.execute("UPDATE meeting_materials SET state='queued',completed=0,total=0,pages_json='[]' WHERE id=?",(doc['id'],))
    while any(d['state']=='queued' for d in svc.materials.overview(None)['documents']):svc.materials.step()
    overview=svc.materials.overview(None);write(folder/'material-context.json',overview)
    if not overview['terms']:raise RuntimeError('No source context extracted')
    print('Material context ready:',overview['documents'][0]['completed'],'pages',flush=True)
    sections=[('thermodynamics',240,120),('ripening',3960,120),('dlvo',4860,120)]
    signature=hashlib.sha256(b''.join((ROOT/name).read_bytes() for name in ('backend/aleph_backend/materials/context.py','backend/aleph_backend/transcription/transcriber.py','backend/aleph_backend/transcription/fragments.py','backend/aleph_backend/review/service.py','backend/aleph_backend/review/text.py'))).hexdigest()
    results=[]
    for name,start,duration in sections:
        clip=folder/name;clip.mkdir(exist_ok=True)
        state_path=clip/'state.json'
        if state_path.exists():
            state=json.loads(state_path.read_text());id=state['meeting_id']
            if state.get('pipeline_signature')!=signature:
                remaining=svc.db.all("SELECT 1 FROM chunks WHERE meeting_id=? AND (status!='done' OR accurate_done=0)",(id,))
                if not args.resume_saved_transcription or remaining:raise RuntimeError('Experiment configuration changed; use a new output folder or explicitly retain completed ASR')
                state['review_pipeline_signature']=signature
                write(state_path,state)
        else:
            m=svc.meetings.create('Nano trial: '+name,retain_audio=True);id=m['id'];svc.meetings.end(id)
            with svc.db.connect() as db:db.execute("UPDATE meetings SET transcription_model='hebrew',transcription_language='he',ingestion_cleanup=1,accurate_status='pending',start_time=? WHERE id=?",((datetime.fromisoformat(meeting['start_time'])+timedelta(seconds=start)).isoformat(),id))
            upload=clip/'upload.pdf';shutil.copyfile(args.pdf,upload);svc.materials.add(id,args.pdf.name,upload)
            audio=audio_window(chunks,start,start+duration);audio_dir=folder/'data/audio'/id;audio_dir.mkdir(parents=True)
            sf.write(clip/'sample.flac',audio,16000,subtype='PCM_16')
            with svc.db.connect() as db:
                for number in range(duration//30):
                    path=audio_dir/f'{number:06}.flac';sf.write(path,audio[number*480000:(number+1)*480000],16000,subtype='PCM_16')
                    db.execute("INSERT INTO chunks(meeting_id,chunk_number,start_sec,duration,path,language) VALUES(?,?,?,?,?,'he')",(id,number,number*30,30,str(path)))
            selected=[r for r in original if r['start_sec']<start+duration and r['end_sec']>start]
            (clip/'before-reviewed.txt').write_text('\n'.join(r['transcript'] for r in selected))
            (clip/'before-asr.txt').write_text('\n'.join(r.get('original_transcript') or r['transcript'] for r in selected))
            state=dict(pipeline_signature=signature,meeting_id=id,live_seconds=0,accurate_seconds=0,source_start_seconds=start,source_duration_seconds=duration,minimum_available_bytes=psutil.virtual_memory().available)
            write(state_path,state)
        for stage in ('live','accurate'):
            while True:
                sql="SELECT * FROM chunks WHERE meeting_id=? AND "+("status='queued'" if stage=='live' else "accurate_done=0")+' ORDER BY chunk_number LIMIT 1'
                pending=svc.db.all(sql,(id,))
                if not pending:break
                chunk=pending[0]
                needed=3*1024**3 if svc.worker.transcriber.loader.model is None else 768*1024**2
                while not backend_idle(source) or psutil.virtual_memory().available<needed:
                    svc.worker.sleep_guard.set_processing(False)
                    print('Waiting for the app to be idle and sufficient memory...',flush=True);time.sleep(5)
                svc.worker.sleep_guard.set_processing(True)
                started=time.monotonic()
                if stage=='live':svc.worker.process(chunk)
                else:svc.worker.process_accurate(chunk)
                state[stage+'_seconds']+=time.monotonic()-started
                state['minimum_available_bytes']=min(state['minimum_available_bytes'],psutil.virtual_memory().available)
                state['peak_process_rss_bytes']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                write(state_path,state)
                current=svc.db.all('SELECT status FROM chunks WHERE meeting_id=? AND chunk_number=?',(id,chunk['chunk_number']))[0]
                if current['status']=='failed' or svc.meetings.get(id)['accurate_status']=='failed':raise RuntimeError('ASR failed; checkpoints retained')
                rows=svc.segments.list(id);(clip/('after-'+stage+'.txt')).write_text('\n'.join(r['transcript'] for r in reading_rows(rows) if not r['suppressed_fragment']))
                print(name,stage,'chunk',chunk['chunk_number']+1,'of',4,'saved',flush=True)
            if stage=='accurate':
                with svc.db.connect() as db:db.execute("UPDATE meetings SET accurate_status='done' WHERE id=?",(id,))
        svc.worker.release_models()
        rows=svc.segments.list(id);state['raw_passages']=len(rows);state['reading_passages']=sum(not r['suppressed_fragment'] for r in reading_rows(rows))
        # Reuse checkpoints if the experiment was interrupted during review.
        job=svc.reviewer.status(id)
        if not job or job['state']!='ready':
            while not backend_idle(source) or psutil.virtual_memory().available<svc.reviewer.engine.memory_requirement():
                print('Waiting for local-review memory headroom...',flush=True);time.sleep(5)
            if not job or job['state'] in ('failed','blocked','cancelled','paused'):job=svc.reviewer.start(id)
            svc.worker.sleep_guard.set_processing(True)
            svc.reviewer.run_next(job['id'])
            job=svc.reviewer.status(id)
        write(clip/'review.json',job)
        if job['state']!='ready':raise RuntimeError('Review failed; see review.json; saved checkpoints remain')
        accepted=svc.reviewer.accept_all(id)
        rows=svc.segments.list(id);(clip/'after-review.txt').write_text('\n'.join(r['transcript'] for r in reading_rows(rows) if not r['suppressed_fragment']))
        state.update(accepted_corroborated=sum(p['decision']=='accepted' for p in svc.reviewer.status(id)['proposals']),review_proposals=len(job['proposals']),unresolved=sum(p.get('audio_unresolved',0) for p in job['proposals']))
        write(state_path,state);results.append(dict(section=name,**state));print(name,'review complete',flush=True)
    write(folder/'results.json',results)
    lines=['# Nano ingestion experiment','', 'Same retained audio; original session and PDF unchanged. No manually verified reference: accuracy is unscored. Before-reviewed is the previous accepted transcript; before-asr restores pre-review wording. New outputs use local document retrieval, word hints, fragment cleanup, the cached Hebrew recognizer, and stricter review with independent cached-model audio checks.','', '| Section | Fast seconds | Accurate seconds | Source passages | Reading passages | Corroborated edits | Unresolved |','|---|---:|---:|---:|---:|---:|---:|']
    for r in results:lines.append(f"| {r['section']} | {r['live_seconds']:.1f} | {r['accurate_seconds']:.1f} | {r['raw_passages']} | {r['reading_passages']} | {r['accepted_corroborated']} | {r['unresolved']} |")
    for name,_,_ in sections:
        lines+=['',f'## {name}']
        for file in ('sample.flac','before-reviewed.txt','before-asr.txt','after-live.txt','after-accurate.txt','after-review.txt','review.json'):lines.append(f'- [{file}]({folder/name/file})')
    (folder/'report.md').write_text('\n'.join(lines)+'\n');svc.worker.release_models()
    print('Report:',folder/'report.md',flush=True)

if __name__=='__main__':
    try:main()
    finally:
        if _SERVICE:
            _SERVICE.safety_stop.set()
            if _SERVICE.safety_thread.is_alive():_SERVICE.safety_thread.join(timeout=2)
            _SERVICE.worker.release_models();_SERVICE.worker.sleep_guard.close()
            _SERVICE.reviewer.unload_review_model()

