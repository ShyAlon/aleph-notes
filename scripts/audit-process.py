#!/usr/bin/env python3
"""Summarize content-free processing logs. No server, model, or network required."""
import argparse
from collections import defaultdict
import json
from math import ceil
from pathlib import Path
from statistics import median


def summarize(rows):
    groups=defaultdict(list);started={};finished=set();heartbeats={};llm=[];checkpoints=[]
    for row in rows:
        event=row.get('event');key=(row.get('session_id'),row.get('span_id'))
        if event=='audit.started':started[key]=row
        elif event=='audit.heartbeat':heartbeats[key]=row
        elif event=='audit.finished':
            finished.add(key);groups[row['operation']].append(row)
        elif event=='audit.llm_metrics':llm.append(row)
        elif event=='audit.checkpoint':checkpoints.append(row)
    operations=[]
    for name,items in groups.items():
        times=sorted(r['duration_seconds'] for r in items)
        operations.append(dict(operation=name,calls=len(items),total_seconds=round(sum(times),3),
            median_seconds=round(median(times),3),p95_seconds=round(times[min(len(times)-1,ceil(len(times)*.95)-1)],3),
            max_seconds=times[-1],failed=sum(r.get('outcome')!='completed' for r in items)))
    operations.sort(key=lambda r:r['total_seconds'],reverse=True)
    totals={key:round(sum(r.get(key,0) for r in llm),3) for key in (
        'total_duration_seconds','load_duration_seconds','prompt_eval_duration_seconds','eval_duration_seconds','prompt_eval_count','eval_count')}
    for prefix in ('prompt_eval','eval'):
        duration=totals[prefix+'_duration_seconds']
        if duration:totals[prefix+'_tokens_per_second']=round(totals[prefix+'_count']/duration,3)
    phases=[]
    phase_rows=defaultdict(list)
    for row in rows:
        if row.get('event')=='audit.finished' and row.get('operation')=='review.section':
            phase_rows[row.get('phase','unknown')].append(row['duration_seconds'])
    for phase,times in phase_rows.items():
        phases.append(dict(phase=phase,calls=len(times),total_seconds=round(sum(times),3),median_seconds=round(median(times),3)))
    resource_summary={}
    for key,aggregate in (('backend_rss_bytes',max),('system_available_bytes',min),('swap_used_bytes',max),('system_memory_percent',max)):
        values=[r[key] for r in rows if isinstance(r.get(key),(int,float))]
        if values:resource_summary[('min_' if aggregate is min else 'max_')+key]=aggregate(values)
    incomplete=[]
    for key,row in started.items():
        if key not in finished:
            incomplete.append({k:v for k,v in {**row,**heartbeats.get(key,{})}.items() if k in (
                'session_id','span_id','operation','meeting_id','review_id','phase','section','time','elapsed_seconds')})
    filter_groups=defaultdict(list)
    for row in rows:
        if row.get('event')=='audit.audio_filters' and row.get('enabled'):
            filter_groups[json.dumps(row['filters'],sort_keys=True)].append(row)
    filters=[]
    for config,items in filter_groups.items():
        filters.append(dict(filters=json.loads(config),calls=len(items),
            audio_seconds=sum(r['audio_seconds'] for r in items),
            median_seconds=median(r['duration_seconds'] for r in items),
            median_real_time_factor=median(r['real_time_factor'] for r in items),
            process_cpu_seconds=sum(r['process_cpu_seconds'] for r in items),
            max_rss_growth_sampled_bytes=max(r['rss_growth_sampled_bytes'] for r in items)))
    return dict(events=len(rows),operations=operations,review_phases=phases,resources=resource_summary,audio_filters=filters,llm_calls=len(llm),llm=totals,
        checkpoint_hits=sum(bool(r.get('cache_hit')) for r in checkpoints),checkpoint_misses=sum(not r.get('cache_hit') for r in checkpoints),
        incomplete_spans=incomplete,latest_queue=next((r for r in reversed(rows) if r.get('event')=='audit.queue'),None),
        review_plans=[{k:r[k] for k in ('review_id','section_count','context_section_count','segment_count','transcript_chars','model') if k in r} for r in rows if r.get('event')=='audit.review_plan'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log-dir',type=Path,default=Path.home()/'Library/Application Support/AlephNotes/logs')
    parser.add_argument('--review-id');parser.add_argument('--meeting-id');parser.add_argument('--session-id')
    parser.add_argument('--json',action='store_true',help='Emit machine-readable report')
    args=parser.parse_args()
    rows=[];malformed=0
    paths=list(reversed([args.log_dir/'audit.jsonl']+[args.log_dir/f'audit.jsonl.{i}' for i in range(1,8)]))+list(reversed([args.log_dir/'app.log']+[args.log_dir/f'app.log.{i}' for i in range(1,16)]))
    for path in paths:
        if not path.exists():continue
        with path.open() as source:
            for line in source:
                try:row=json.loads(line)
                except ValueError:malformed+=1;continue
                if all(value is None or row.get(key)==value for key,value in (
                    ('review_id',args.review_id),('meeting_id',args.meeting_id),('session_id',args.session_id))):rows.append(row)
    rows.sort(key=lambda row:row.get('time',''))
    report=summarize(rows);report['malformed_lines']=malformed
    if args.json:print(json.dumps(report,indent=2));return
    if not rows:
        print('No audit events found. Restart the app with the instrumented backend, then run this report again.');return
    print(f"Processing audit: {len(rows)} events; {malformed} unreadable lines")
    print('Operation timings are inclusive: nested operations must not be added together.')
    print(f"{'Operation':32} {'Calls':>6} {'Total s':>10} {'Median s':>10} {'P95 s':>10} {'Failed':>7}")
    for r in report['operations']:
        print(f"{r['operation']:32} {r['calls']:6} {r['total_seconds']:10.2f} {r['median_seconds']:10.2f} {r['p95_seconds']:10.2f} {r['failed']:7}")
    print('\nReview phase timings: '+json.dumps(report['review_phases']))
    print('Resource extremes across sampled operations: '+json.dumps(report['resources']))
    if report['audio_filters']:print('Audio filter measurements (RSS sampled every 10 ms): '+json.dumps(report['audio_filters']))
    print(f"\nLLM: {report['llm_calls']} calls; seconds and tokens from Ollama:")
    print(json.dumps(report['llm'],indent=2))
    print(f"Checkpoint reuse: {report['checkpoint_hits']} hits, {report['checkpoint_misses']} new checkpoints")
    if report['review_plans']:print('Review plans: '+json.dumps(report['review_plans']))
    if report['latest_queue']:print('Last queue snapshot: '+json.dumps(report['latest_queue']))
    print(f"Unfinished spans: {len(report['incomplete_spans'])} (running, interrupted, or outside retained log history)")
    for row in report['incomplete_spans']:print(json.dumps(row))

if __name__=='__main__':main()
