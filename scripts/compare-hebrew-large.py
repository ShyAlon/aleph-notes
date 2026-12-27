#!/usr/bin/env python3
"""Compare full Hebrew Large-v3 to saved Nano Turbo results; no audio uploads."""
import argparse,hashlib,http.client,json,os,resource,socket,sqlite3,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
sys.path.insert(0,str(ROOT/'scripts'))

from aleph_backend.config.config import Config
from aleph_backend.config.logging import configure_logging
from aleph_backend.main import Service
from aleph_backend.monitoring.priority import lower_processing_priority
from aleph_backend.transcription.fragments import reading_rows
from aleph_backend.transcription.accurate import HEBREW_LARGE_MODEL
import psutil

SECTIONS=('thermodynamics','ripening','dlvo')
def backend_idle(data):
    sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);sock.settimeout(1)
    try:
        sock.connect(str(data/'backend.sock'));connection=http.client.HTTPConnection('localhost',timeout=1);connection.sock=sock
        connection.request('GET','/health');response=json.loads(connection.getresponse().read())
        return not response.get('active_meeting_id') and response.get('processing',{}).get('stage')=='idle'
    except (OSError,ValueError):return True
    finally:sock.close()

def save(path,value):
    temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2));temporary.replace(path)

def frozen_context(svc,baseline,path):
    """Replay the same Turbo-derived hints, avoiding model-dependent retrieval drift."""
    path=Path(path);id=path.parent.name;number=int(path.stem)
    current=baseline.execute('SELECT segments_json FROM live_transcript_chunks WHERE meeting_id=? AND chunk_number=?',(id,number)).fetchone()
    previous=baseline.execute('SELECT transcript FROM segments WHERE meeting_id=? AND chunk_number=? ORDER BY start_sec,id',(id,number-1)).fetchall()
    query=' '.join([r['transcript'] for r in previous]+[r['transcript'] for r in json.loads(current['segments_json'])])
    context=svc.materials.context(id,query)
    context['prompt']='; '.join(p for p in (svc.hints_for_audio(path),', '.join(context['terms'])) if p)[:1200]
    context['hotwords']=' '.join(context['terms'])[:900]
    return context

def worker(args):
    lower_processing_priority();configure_logging(args.folder/'data')
    svc=Service(Config(data_dir=args.folder/'data'))
    baseline=sqlite3.connect((args.baseline/'data/notes.sqlite3').as_uri()+'?mode=ro',uri=True);baseline.row_factory=sqlite3.Row
    svc.worker.transcriber.context_provider=lambda path,query='':frozen_context(svc,baseline,path)
    state_path=args.folder/(args.section+'.json')
    state=json.loads(state_path.read_text()) if state_path.exists() else dict(model=HEBREW_LARGE_MODEL,beam=5,compute_type='int8',threads=2,inference_seconds=0,completed=0,total=4,peak_rss_bytes=0,minimum_available_bytes=psutil.virtual_memory().available)
    id=json.loads((args.baseline/args.section/'state.json').read_text())['meeting_id']
    try:
        while True:
            chunks=svc.db.all('SELECT * FROM chunks WHERE meeting_id=? AND accurate_done=0 ORDER BY chunk_number LIMIT 1',(id,))
            if not chunks:break
            needed=(4*1024**3 if svc.worker.transcriber.loader.model is None else 768*1024**2)
            while not backend_idle(Config().data_dir) or psutil.virtual_memory().available<needed:
                svc.worker.sleep_guard.set_processing(False);print('Waiting for idle app and memory headroom',flush=True);time.sleep(5)
            svc.worker.sleep_guard.set_processing(True)
            started=time.monotonic();svc.worker.process_accurate(chunks[0]);elapsed=time.monotonic()-started
            if svc.meetings.get(id)['accurate_status']=='failed':raise RuntimeError('Inference failed; see isolated app.log')
            state['inference_seconds']+=elapsed;state['completed']+=1
            state['peak_rss_bytes']=max(state['peak_rss_bytes'],resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            state['minimum_available_bytes']=min(state['minimum_available_bytes'],psutil.virtual_memory().available)
            save(state_path,state)
            rows=[r for r in reading_rows(svc.segments.list(id)) if not r['suppressed_fragment']]
            (args.folder/(args.section+'.txt')).write_text('\n'.join(r['transcript'] for r in rows)+'\n')
            print(args.section,state['completed'],'out of',4,'saved',round(elapsed,1),'seconds',flush=True)
        state['complete']=True;save(state_path,state)
    finally:svc.worker.release_models();svc.worker.sleep_guard.close();baseline.close()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--baseline',type=Path,default=ROOT/'comparisons/nano-ingestion');parser.add_argument('--folder',type=Path,default=ROOT/'comparisons/nano-large-v3');parser.add_argument('--worker',action='store_true');parser.add_argument('--section',choices=SECTIONS)
    args=parser.parse_args();args.baseline=args.baseline.resolve();args.folder=args.folder.resolve()
    os.umask(0o077)
    if args.worker:return worker(args)
    args.folder.mkdir(parents=True,exist_ok=True);data=args.folder/'data';data.mkdir(exist_ok=True)
    if not (data/'notes.sqlite3').exists():
        with sqlite3.connect((args.baseline/'data/notes.sqlite3').as_uri()+'?mode=ro',uri=True) as source,sqlite3.connect(data/'notes.sqlite3') as target:
            source.backup(target)
            target.execute('DELETE FROM review_jobs');target.execute("UPDATE meetings SET transcription_model='hebrew_large',accurate_status='pending',processing_paused=0")
            target.execute('UPDATE chunks SET accurate_done=0')
    for section in SECTIONS:
        result=args.folder/(section+'.json')
        if result.exists() and json.loads(result.read_text()).get('complete'):continue
        command=[sys.executable,str(Path(__file__).resolve()),'--worker','--section',section,'--baseline',str(args.baseline),'--folder',str(args.folder)]
        child=subprocess.Popen(command)
        try:
            while child.poll() is None:
                try:
                    rss=psutil.Process(child.pid).memory_info().rss
                    if rss>6*1024**3 or psutil.virtual_memory().available<768*1024**2:
                        raise RuntimeError('Memory guard stopped only the comparison process; completed chunks are saved')
                except psutil.NoSuchProcess:pass
                time.sleep(.5)
            if child.returncode:raise RuntimeError('Comparison stopped; see experiment.log and data/logs/app.log')
        finally:
            if child.poll() is None:child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait()
    lines=['# Full Hebrew Large-v3 versus Hebrew Turbo','', 'Same six minutes of retained Nano audio. Hebrew forced, CPU int8, two threads, beam 5, VAD, ±2-second overlap, same source-derived hints replayed from the Turbo run. No LLM review applied to these new outputs. Original app sessions untouched. No verified reference: accuracy unscored.','', '| Sample | Turbo seconds | Full seconds | Full process peak GiB |','|---|---:|---:|---:|']
    for section in SECTIONS:
        old=json.loads((args.baseline/section/'state.json').read_text());new=json.loads((args.folder/(section+'.json')).read_text())
        lines.append(f"| {section} | {old['accurate_seconds']:.1f} | {new['inference_seconds']:.1f} | {new['peak_rss_bytes']/1024**3:.2f} |")
    for section in SECTIONS:
        lines+=['',f'## {section}',f'- [Audio]({args.baseline/section/"sample.flac"})',f'- [Turbo]({args.baseline/section/"after-accurate.txt"})',f'- [Full Large-v3]({args.folder/(section+".txt")})']
    (args.folder/'report.md').write_text('\n'.join(lines)+'\n');print('Report:',args.folder/'report.md',flush=True)
if __name__=='__main__':main()
