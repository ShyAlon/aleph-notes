from .model_loader import ModelLoader
class Transcriber:
    def __init__(self, config): self.loader, self.config = ModelLoader(config), config
    def transcribe_for_speakers(self, path):
        return self.transcribe(path, word_timestamps=True)
    def transcribe(self, path, word_timestamps=False):
        segments, _ = self.loader.load().transcribe(str(path), language=self.config.language,
            beam_size=1, vad_filter=True, condition_on_previous_text=False, word_timestamps=word_timestamps)
        return [(s.start, s.end, s.text.strip(),
                 [{'start': w.start, 'end': w.end, 'text': w.word} for w in (s.words or [])])
                for s in segments if s.text.strip()]
    def verify_audio(self, chunks, start, end, analysis):
        import numpy as np
        import soundfile as sf
        left=max(0,start-2);right=min(end+2,left+45)
        audio=np.zeros(max(1,round((right-left)*16000)),dtype=np.float32)
        for chunk in chunks:
            begin=max(left,chunk['start_sec']);finish=min(right,chunk['start_sec']+chunk['duration'])
            if finish<=begin:continue
            with sf.SoundFile(chunk['path']) as file:
                if file.samplerate!=16000 or file.channels!=1:raise ValueError('Invalid retained audio format')
                file.seek(round((begin-chunk['start_sec'])*16000))
                samples=file.read(round((finish-begin)*16000),dtype='float32')
            offset=round((begin-left)*16000);count=min(len(samples),len(audio)-offset)
            audio[offset:offset+count]=samples[:count]
        terms=', '.join(e['value'] for e in analysis.get('entities',[])[:20])
        segments,_=self.loader.load().transcribe(audio,language=self.config.language,beam_size=5,
            vad_filter=True,condition_on_previous_text=False,initial_prompt=terms or None)
        return ' '.join(s.text.strip() for s in segments).strip()
