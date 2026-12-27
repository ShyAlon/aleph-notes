"""Early reversible cleanup: join connected fragments, hide isolated single words."""
import re


def one_word(text):return len(re.findall(r'[^\W_]+',text,flags=re.UNICODE))==1


def clean_segments(segments,enabled=True):
    if any(len(raw)<3 for raw in segments):raise ValueError('Invalid recognition segment')
    result=[]
    if not enabled:
        for raw in segments:
            row=list(raw)+[None]*max(0,7-len(raw));row[4]=int(bool(row[4]));row[6]=int(bool(row[6]))
            result.append(tuple(row)+(0,))
        return result
    for raw in segments:
        row=list(raw)+[None]*max(0,7-len(raw))
        row[4]=bool(row[4]);row[6]=bool(row[6])
        previous=result[-1] if result else None
        if previous and (one_word(previous[2]) or one_word(row[2])) and row[0]-previous[1]<=.8 and row[0]>=previous[0] and row[1]-previous[0]<=30 and previous[5]==row[5] and previous[6]==row[6]:
            previous[1]=max(previous[1],row[1]);previous[2]=previous[2].rstrip()+' '+row[2].lstrip()
            previous[3]=(previous[3] or [])+(row[3] or []) if previous[3] and row[3] else None
            previous[4]=previous[4] or row[4]
        else:result.append(row)
    return [tuple(row)+ (int(one_word(row[2])),) for row in result]


def reading_rows(rows):
    """Post-diarization grouping for display/review, retaining source IDs for audit."""
    result=[]
    for source in rows:
        row=dict(source);row['_source_ids']=[row['id']]
        previous=result[-1] if result else None
        compatible=bool(previous and previous.get('speaker')==row.get('speaker') and not previous.get('speaker_uncertain') and not row.get('speaker_uncertain') and -.1<=row['start_sec']-previous['end_sec']<=.8 and row['end_sec']-previous['start_sec']<=30)
        if compatible and (one_word(previous['transcript']) or one_word(row['transcript'])):
            if previous.get('original_transcript') is not None or row.get('original_transcript') is not None:
                previous['original_transcript']=(previous.get('original_transcript') or previous['transcript']).rstrip()+' '+(row.get('original_transcript') or row['transcript']).lstrip()
            previous['transcript']=previous['transcript'].rstrip()+' '+row['transcript'].lstrip()
            previous['end_sec']=max(previous['end_sec'],row['end_sec']);previous['_source_ids']+=row['_source_ids']
            previous['suppressed_fragment']=0
            previous['recognition_uncertain']=int(bool(previous.get('recognition_uncertain') or row.get('recognition_uncertain')))
        else:
            row['suppressed_fragment']=int(one_word(row['transcript']))
            result.append(row)
    return result
