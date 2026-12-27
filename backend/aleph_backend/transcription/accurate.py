"""Bounded audio windows and timestamp ownership for the accurate pass."""
import numpy as np
import soundfile as sf

HEBREW_MODEL='ivrit-ai/whisper-large-v3-turbo-ct2'
HEBREW_LARGE_MODEL='ivrit-ai/whisper-large-v3-ct2'


def audio_window(chunks, left, right):
    audio=np.zeros(max(1,round((right-left)*16000)),dtype=np.float32)
    covered=np.zeros(len(audio),dtype=bool)
    for chunk in chunks:
        begin=max(left,chunk['start_sec']);end=min(right,chunk['start_sec']+chunk['duration'])
        if end<=begin:continue
        with sf.SoundFile(chunk['path']) as source:
            if source.samplerate!=16000 or source.channels!=1:raise ValueError('Expected mono 16 kHz retained audio')
            source.seek(round((begin-chunk['start_sec'])*16000))
            samples=source.read(round((end-begin)*16000),dtype='float32')
        offset=round((begin-left)*16000);count=min(len(samples),len(audio)-offset)
        audio[offset:offset+count]=samples[:count];covered[offset:offset+count]=True
    if not covered.all():raise ValueError('Missing audio in recheck window; original transcript preserved')
    return audio


def owned_segments(rows, left, chunk):
    """A word belongs to exactly one original interval, regardless of overlap."""
    start=chunk['start_sec'];end=start+chunk['duration'];result=[]
    for row in rows:
        words=[]
        for word in row.words or []:
            midpoint=left+(word.start+word.end)/2
            if start<=midpoint<end:
                words.append(dict(start=max(0,left+word.start-start),end=min(chunk['duration'],left+word.end-start),text=word.word))
        uncertain=getattr(row,'avg_logprob',0)<-1 or getattr(row,'no_speech_prob',0)>.6
        if words:
            text=''.join(w['text'] for w in words).strip()
            uncertain=uncertain or any(getattr(w,'probability',1)<.4 for w in row.words or [] if start<=left+(w.start+w.end)/2<end)
            if text:result.append((words[0]['start'],words[-1]['end'],text,words,bool(uncertain)))
        elif not row.words and start<=left+(row.start+row.end)/2<end and row.text.strip():
            result.append((max(0,left+row.start-start),min(chunk['duration'],left+row.end-start),row.text.strip(),None,True))
    return result
