#!/usr/bin/env python3
"""Compare filter cost on bounded local audio; no models or network, no source writes."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from statistics import median

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
PROFILES={
    'off':{},'rumble':{'rumble':True},'hum50':{'hum_hz':50},
    'hum60':{'hum_hz':60},'denoise':{'denoise':True},'normalize':{'normalize':True},
    'combined50':{'rumble':True,'hum_hz':50,'denoise':True,'normalize':True}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('audio',type=Path,help='Retained mono 16 kHz FLAC/WAV chunk')
    parser.add_argument('--seconds',type=float,default=120)
    parser.add_argument('--repeats',type=int,default=3)
    parser.add_argument('--output',type=Path,help='Save the JSON report here')
    parser.add_argument('--worker',choices=PROFILES,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if not 0<args.seconds<=124 or not 1<=args.repeats<=20:parser.error('Use 0–124 seconds and 1–20 repeats')
    if args.worker is not None:
        import numpy as np
        import soundfile as sf
        from scipy import signal  # Exclude cold dependency import from filter-only timings.
        from aleph_backend.audio.filters import measured_filters
        from aleph_backend.models.settings import AudioFilterSettings
        with sf.SoundFile(args.audio) as source:
            if source.samplerate!=16000 or source.channels!=1:parser.error('Expected mono 16 kHz audio')
            audio=source.read(min(source.frames,round(args.seconds*16000)),dtype='float32')
        result,metrics=measured_filters(audio,AudioFilterSettings(**PROFILES[args.worker]))
        metrics['rms_change']=float(np.sqrt(np.mean(result**2))-np.sqrt(np.mean(audio**2))) if len(audio) else 0
        print(json.dumps(metrics));return
    rows=[]
    for name in PROFILES:
        runs=[]
        for _ in range(args.repeats):
            process=subprocess.run([sys.executable,str(Path(__file__).resolve()),str(args.audio),
                '--seconds',str(args.seconds),'--worker',name],capture_output=True,text=True)
            if process.returncode:raise RuntimeError(process.stderr)
            runs.append(json.loads(process.stdout))
        row=dict(profile=name,filters=PROFILES[name],runs=runs)
        for key in ('duration_seconds','process_cpu_seconds','real_time_factor','rss_growth_sampled_bytes'):
            row['median_'+key]=median(r[key] for r in runs)
        rows.append(row)
        print(f"{name}: {row['median_duration_seconds']:.4f}s; RTF {row['median_real_time_factor']:.4f}; sampled RSS growth {row['median_rss_growth_sampled_bytes']/1024**2:.2f} MiB",file=sys.stderr)
    report=dict(audio_seconds=runs[0]['audio_seconds'],repeats=args.repeats,profiles=rows,
        notes=['Each trial uses a fresh process; decoding and imports are excluded from filter timings.',
               'RSS is sampled every 10 ms and can miss short-lived peaks. CPU time is process-wide.',
               'This measures preprocessing cost, not transcript accuracy or recognizer cost. No speech model runs.'])
    encoded=json.dumps(report,indent=2)+'\n'
    if args.output:args.output.write_text(encoded)
    else:print(encoded,end='')

if __name__=='__main__':main()
