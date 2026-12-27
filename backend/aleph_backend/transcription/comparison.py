"""Offline, resumable ASR comparison. Results never replace meeting transcripts."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import tempfile
import resource
import sqlite3
import subprocess
import sys
from time import monotonic
import unicodedata

IVRIT_MODEL = 'ivrit-ai/whisper-large-v3-turbo-ct2'
BASE_MODEL = 'large-v3-turbo'


def write_json(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    temporary.replace(path)


def normalize(text):
    text = unicodedata.normalize('NFKC', text).lower()
    return ''.join(' ' if unicodedata.category(c).startswith('P') else c
                   for c in text if not unicodedata.category(c).startswith('M')).split()


def word_error_rate(reference, hypothesis):
    a, b = normalize(reference), normalize(hypothesis)
    if not a: raise ValueError('Reference must contain words')
    previous = list(range(len(b)+1))
    for i, word in enumerate(a, 1):
        current = [i]
        for j, other in enumerate(b, 1):
            current.append(min(current[-1]+1, previous[j]+1, previous[j-1]+(word != other)))
        previous = current
    return dict(word_errors=previous[-1], reference_words=len(a), wer=previous[-1]/len(a))


def prepare(database, meeting, output, start, seconds):
    if output.exists(): raise ValueError('Output folder already exists; use run to resume it')
    if not 0 <= start or not 30 <= seconds <= 600: raise ValueError('Choose 30–600 seconds and a nonnegative start')
    # mode=ro sees WAL updates and does not run application migrations.
    with tempfile.TemporaryDirectory(prefix='aleph-asr-read-') as scratch:
        snapshot=Path(scratch)/'notes.sqlite3'
        shutil.copyfile(database,snapshot)
        wal=database.with_name(database.name+'-wal')
        if wal.exists():shutil.copyfile(wal,snapshot.with_name(snapshot.name+'-wal'))
        return prepare_snapshot(snapshot,meeting,output,start,seconds)


def prepare_snapshot(database, meeting, output, start, seconds):
    import numpy as np
    import soundfile as sf
    with sqlite3.connect(database.resolve().as_uri()+'?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        m = db.execute('SELECT * FROM meetings WHERE id=?',(meeting,)).fetchone()
        if not m: raise ValueError('Meeting not found')
        if not m['end_time']: raise ValueError('Stop recording before preparing a comparison')
        chunks = [dict(r) for r in db.execute('SELECT * FROM chunks WHERE meeting_id=? AND start_sec<? AND start_sec+duration>? ORDER BY start_sec',(meeting,start+seconds,start))]
        segments = [dict(r) for r in db.execute('SELECT start_sec,end_sec,transcript FROM segments WHERE meeting_id=? AND start_sec<? AND end_sec>? ORDER BY start_sec,id',(meeting,start+seconds,start))]
    if not chunks: raise ValueError('No audio chunks in the selected interval')
    end = min(start+seconds,max(c['start_sec']+c['duration'] for c in chunks))
    audio = np.zeros(round((end-start)*16000),dtype='float32')
    covered = np.zeros(len(audio),dtype=bool)
    for chunk in chunks:
        path = Path(chunk['path'])
        if not path.is_file(): raise ValueError('Audio has been removed for part of this interval; choose a retained recording')
        left=max(start,chunk['start_sec']); right=min(end,chunk['start_sec']+chunk['duration'])
        with sf.SoundFile(path) as source:
            if source.samplerate != 16000 or source.channels != 1: raise ValueError('Expected mono 16 kHz recording')
            source.seek(round((left-chunk['start_sec'])*16000))
            samples=source.read(round((right-left)*16000),dtype='float32')
        offset=round((left-start)*16000)
        count=min(len(samples),len(audio)-offset)
        audio[offset:offset+count]=samples[:count];covered[offset:offset+count]=True
    if not covered.all(): raise ValueError('The selected interval contains missing audio; choose another interval')
    output.mkdir(parents=True,mode=0o700)
    sf.write(output/'sample.flac', audio, 16000, subtype='PCM_16')
    write_json(output/'sample.json',dict(meeting_id=meeting,start_seconds=start,audio_seconds=end-start,chunk_seconds=30,language='he'))
    (output/'original.txt').write_text('\n'.join(s['transcript'] for s in segments))
    (output/'reference.txt').write_text('')
    (output/'vocabulary.txt').write_text('')
    (output/'README.txt').write_text('Listen to sample.flac and type the actual words in reference.txt. original.txt is unverified ASR, not ground truth. Optional: put a short topic and vocabulary in vocabulary.txt. Run the comparison, then score with --reference-confirmed. Outputs are private local files; no audio is uploaded.\n')
    print(f'Prepared {end-start:.1f}s of audio in {output}',flush=True)


def worker(folder, name, model, beam, prompt, download):
    import soundfile as sf
    from ..monitoring.priority import lower_processing_priority
    lower_processing_priority()
    from importlib.metadata import version
    from .model_loader import ModelLoader
    from ..config.config import Config
    audio,rate=sf.read(folder/'sample.flac',dtype='float32')
    if rate != 16000 or audio.ndim != 1: raise ValueError('Expected mono 16 kHz sample')
    fingerprint=hashlib.sha256((folder/'sample.flac').read_bytes()+json.dumps(dict(model=model,beam=beam,prompt=prompt,language='he',chunk_seconds=30,runtime=version('faster-whisper'),threads=2),sort_keys=True).encode()).hexdigest()
    checkpoint=folder/(name+'.json')
    result=json.loads(checkpoint.read_text()) if checkpoint.exists() else dict(fingerprint=fingerprint,model=model,beam_size=beam,segments=[],completed_chunks=0,inference_seconds=0.,load_seconds=0.,peak_rss_bytes=0)
    if result['fingerprint'] != fingerprint: raise ValueError('Sample/settings changed; use a new comparison folder')
    total=(len(audio)+479999)//480000
    if result['completed_chunks'] == total:
        print(name+': already complete',flush=True);return
    started=monotonic()
    loader=ModelLoader(Config(model=model,local_model_only=not download,transcription_threads=2))
    engine=loader.load()
    result['load_seconds']+=monotonic()-started
    for index in range(result['completed_chunks'],total):
        started=monotonic();offset=index*30
        rows,_=engine.transcribe(audio[index*480000:(index+1)*480000],language='he',beam_size=beam,vad_filter=True,condition_on_previous_text=False,word_timestamps=True,initial_prompt=prompt or None)
        result['segments'].extend(dict(start=offset+r.start,end=offset+r.end,text=r.text.strip()) for r in rows if r.text.strip())
        result['inference_seconds']+=monotonic()-started
        result['completed_chunks']=index+1
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result['peak_rss_bytes']=max(result['peak_rss_bytes'],rss if platform.system()=='Darwin' else rss*1024)
        result['audio_seconds']=len(audio)/16000
        result['runtime']=dict(faster_whisper=version('faster-whisper'),ctranslate2=version('ctranslate2'),device='cpu',compute_type='int8',threads=2)
        write_json(checkpoint,result)
        (folder/(name+'.txt')).write_text('\n'.join(r['text'] for r in result['segments']))
        print(f'{name}: chunk {index+1}/{total} saved ({monotonic()-started:.1f}s)',flush=True)
    loader.release()


def score(folder, confirmed, allow_unconfirmed=False):
    reference=(folder/'reference.txt').read_text().strip()
    if reference and not confirmed:
        if allow_unconfirmed:reference=''
        else:raise ValueError('Confirm reference.txt was manually checked with --reference-confirmed')
    rows=[]
    for path in sorted(folder.glob('*.json')):
        if path.name in ('sample.json','report.json'):continue
        result=json.loads(path.read_text())
        if 'completed_chunks' not in result:continue
        text=' '.join(s['text'] for s in result['segments'])
        row=dict(candidate=path.stem,completed_chunks=result['completed_chunks'],complete=result['completed_chunks']==int((result['audio_seconds']+29.999999)//30),inference_seconds=round(result['inference_seconds'],2),model_load_seconds=round(result['load_seconds'],2),peak_rss_mib=round(result['peak_rss_bytes']/1024**2,1))
        if reference and row['complete']:row.update(word_error_rate(reference,text))
        rows.append(row)
    write_json(folder/'report.json',rows)
    lines=['# Hebrew transcription comparison','', 'Punctuation and Hebrew vowel marks are ignored in WER. WER can exceed 100%. Memory is the peak of each isolated candidate process; inference time includes all saved chunks, while loading time includes resumed launches.', '', 'Reference: manually confirmed.' if reference else 'No confirmed reference yet: accuracy is unscored. Listen and correct reference.txt before choosing a winner.', '', '| Candidate | Chunks | Inference seconds | Load seconds | Peak MiB | WER |','|---|---:|---:|---:|---:|---:|']
    for r in rows:lines.append(f"| {r['candidate']} | {r['completed_chunks']} | {r['inference_seconds']} | {r['model_load_seconds']} | {r['peak_rss_mib']} | {r.get('wer','unscored')} |")
    (folder/'report.md').write_text('\n'.join(lines)+'\n')
    print(f'Report: {folder / "report.md"}',flush=True)


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['prepare','run','score','_worker'])
    parser.add_argument('--folder',type=Path,required=True)
    parser.add_argument('--data-dir',type=Path,default=Path(os.getenv('ALEPH_DATA_DIR','~/Library/Application Support/AlephNotes')).expanduser())
    parser.add_argument('--meeting');parser.add_argument('--start',type=float,default=60);parser.add_argument('--seconds',type=float,default=300)
    parser.add_argument('--download-models',action='store_true',help='Allow missing model weights to download; audio remains local')
    parser.add_argument('--reference-confirmed',action='store_true')
    parser.add_argument('--candidate');parser.add_argument('--model');parser.add_argument('--beam',type=int)
    args=parser.parse_args();folder=args.folder.resolve()
    try:
        if args.command=='prepare':
            if not args.meeting:raise ValueError('--meeting is required')
            with (args.data_dir/'backend.lock').open('r') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise ValueError('Quit Aleph Notes before preparing a sample')
                prepare(args.data_dir/'notes.sqlite3',args.meeting,folder,args.start,args.seconds)
        elif args.command=='score':score(folder,args.reference_confirmed)
        elif args.command=='_worker':worker(folder,args.candidate,args.model,args.beam,(folder/'vocabulary.txt').read_text().strip()[:1200],args.download_models)
        else:
            # Hold the backend's exclusive lock so a Dock launch cannot start a second model.
            with (args.data_dir/'backend.lock').open('r') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise ValueError('Quit Aleph Notes and wait for its backend to stop before comparing')
                for name,model,beam in [('baseline',BASE_MODEL,1),('beam5',BASE_MODEL,5),('hebrew-beam5',IVRIT_MODEL,5)]:
                    command=[sys.executable,'-m','aleph_backend.transcription.comparison','_worker','--folder',str(folder),'--candidate',name,'--model',model,'--beam',str(beam)]
                    if args.download_models:command.append('--download-models')
                    subprocess.run(command,check=True)
                    score(folder,args.reference_confirmed,allow_unconfirmed=True)
    except (ValueError,OSError,subprocess.CalledProcessError) as exc:
        print(f'Comparison stopped: {exc}',file=sys.stderr);return 1
    return 0

if __name__=='__main__':sys.exit(main())
