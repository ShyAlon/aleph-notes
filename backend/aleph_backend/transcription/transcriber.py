from ..monitoring.audit import audited, emit
from .model_loader import ModelLoader
class Transcriber:
    def __init__(self, config, language_provider=None, hints_provider=None, profile_provider=None,context_provider=None,filters_provider=None):
        self.loader, self.config = ModelLoader(config), config
        self.language_provider=language_provider or (lambda:config.language)
        self.context_provider=context_provider
        self.profile_provider=profile_provider
        self.last_language=None
        self.hints_provider=hints_provider or (lambda path: "")
        self.filters_provider=filters_provider or (lambda:{})
    def prepare_audio(self,audio):
        from ..audio.filters import prepare_audio
        return prepare_audio(audio,self.filters_provider())
    def recognition_context(self,path,query=''):
        context=self.context_provider(path,query) if self.context_provider else dict(prompt=self.hints_provider(path),hotwords='')
        emit('audit.recognition_context',document_count=context.get('document_count',0),context_fingerprint=context.get('fingerprint',''),hint_chars=len(context.get('prompt','')))
        return context
    def transcribe_for_speakers(self, path):
        return self.transcribe(path, word_timestamps=True)
    @audited('transcription.inference')
    def transcribe(self, path, word_timestamps=False):
        language=self.language_provider()
        self.last_language=language
        emit('audit.transcription_language',language=language or 'auto')
        context=self.recognition_context(path)
        loader=self.loader_for(path,language)
        options=getattr(loader,'config',self.config)
        emit('audit.transcription_options',engine=getattr(loader,'engine','cpu'),device='gpu' if getattr(loader,'engine','cpu')=='mlx' else 'cpu',model=options.model,cpu_threads=options.transcription_threads,word_timestamps=word_timestamps,beam_size=1)
        audio=self.prepare_audio(str(path))
        segments, _ = loader.load().transcribe(audio, language=language,
            beam_size=1, vad_filter=True, condition_on_previous_text=False, word_timestamps=word_timestamps,
            initial_prompt=context.get('prompt') or None,hotwords=context.get('hotwords') or None)
        return [(s.start, s.end, s.text.strip(),
                 [{'start': w.start, 'end': w.end, 'text': w.word} for w in (s.words or [])],
                 bool(getattr(s,'avg_logprob',0)<-1 or getattr(s,'no_speech_prob',0)>.6 or any(getattr(w,'probability',1)<.4 for w in s.words or [])))
                for s in segments if s.text.strip()]
    def loader_for(self,path,language,engine=None):
        from dataclasses import replace
        from .accurate import HEBREW_MODEL,HEBREW_LARGE_MODEL
        profile=self.profile_provider(path) if self.profile_provider else {}
        engine=engine or profile.get('transcription_engine',getattr(self.config,'transcription_engine','cpu'))
        if engine=='mlx':
            from .mlx_loader import MLXModelLoader,model_for
            model=model_for(profile,language)
            if getattr(self.loader,'engine','cpu')!='mlx' or self.loader.config.model!=model:
                self.loader.release()
                self.loader=MLXModelLoader(replace(self.config,model=model,local_model_only=True))
        elif self.profile_provider or getattr(self.loader,'engine','cpu')!='cpu':
            model=self.config.model
            if language=='he' and model=='large-v3-turbo':
                model={'hebrew':HEBREW_MODEL,'hebrew_large':HEBREW_LARGE_MODEL}.get(profile.get('transcription_model'),model)
            if getattr(self.loader,'engine','cpu')!='cpu' or self.loader.config.model!=model or not self.loader.config.local_model_only:
                self.loader.release()
                self.loader=ModelLoader(replace(self.config,model=model,local_model_only=True))
        return self.loader

    @audited('transcription.accurate_chunk')
    def transcribe_accurate(self,chunk,chunks):
        from .accurate import audio_window,owned_segments
        language=chunk.get('language') or self.profile_provider(chunk['path'])['transcription_language'] if self.profile_provider else chunk.get('language') or self.language_provider()
        language=None if language=='auto' else language
        left=max(0,chunk['start_sec']-2)
        right=min(max(c['start_sec']+c['duration'] for c in chunks),chunk['start_sec']+chunk['duration']+2)
        audio=self.prepare_audio(audio_window(chunks,left,right))
        context=self.recognition_context(chunk['path'])
        emit('audit.refinement_engine',engine='cpu',reason='beam_search')
        rows,_=self.loader_for(chunk['path'],language,'cpu').load().transcribe(audio,language=language,beam_size=5,
            vad_filter=True,condition_on_previous_text=False,word_timestamps=True,initial_prompt=context.get('prompt') or None,hotwords=context.get('hotwords') or None)
        return owned_segments(rows,left,chunk)

    @audited('transcription.audio_recheck')
    def verify_audio(self, chunks, start, end, analysis):
        language=self.language_provider()
        from .accurate import audio_window
        left=max(0,start-2);right=min(end+2,left+45)
        right=min(right,max(c['start_sec']+c['duration'] for c in chunks))
        audio=self.prepare_audio(audio_window(chunks,left,right))
        path=chunks[0]['path']
        if self.profile_provider:
            matching=next((c for c in chunks if c['start_sec']<=start<c['start_sec']+c['duration']),chunks[0])
            language=matching.get('language') or self.profile_provider(path)['transcription_language']
            language=None if language=='auto' else language
        context=self.recognition_context(path,' '.join(analysis.get('vocabulary',[])))
        terms=', '.join(e['value'] for e in analysis.get('entities',[])[:20])
        terms='; '.join(part for part in (self.hints_provider(path),terms) if part)[:1200]
        if context.get('document_count') or context.get('notes'):terms=context['prompt']
        # Use a different cached recognizer for Hebrew evidence. Never retain both.
        from dataclasses import replace
        from .accurate import HEBREW_MODEL,HEBREW_LARGE_MODEL
        profile=self.profile_provider(path) if self.profile_provider else {}
        primary=self.config.model
        if language=='he' and primary=='large-v3-turbo':primary={'hebrew':HEBREW_MODEL,'hebrew_large':HEBREW_LARGE_MODEL}.get(profile.get('transcription_model'),primary)
        alternate=('large-v3-turbo' if primary in (HEBREW_MODEL,HEBREW_LARGE_MODEL) else HEBREW_MODEL) if language=='he' else primary
        if getattr(self.loader,'engine','cpu')!='cpu' or self.loader.config.model!=alternate or not self.loader.config.local_model_only:
            self.loader.release();self.loader=ModelLoader(replace(self.config,model=alternate,local_model_only=True))
        emit('audit.audio_evidence_model',model=alternate,independent=alternate!=primary)
        segments,_=self.loader.load().transcribe(audio,language=language,beam_size=5,
            vad_filter=True,condition_on_previous_text=False,initial_prompt=terms or None,hotwords=context.get('hotwords') or None)
        return ' '.join(s.text.strip() for s in segments).strip()


def transcription_hints(topic, vocabulary):
    """Short recognition hints, never instructions to invent missing speech."""
    return '; '.join(part.strip() for part in (topic, vocabulary) if part.strip())[:1200]
