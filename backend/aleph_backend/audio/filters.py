"""Conservative, opt-in recognition preprocessing. Source files are never changed."""
from pathlib import Path
from threading import Event, Thread
from time import perf_counter, process_time
import os
import numpy as np
import psutil
from ..models.settings import AudioFilterSettings
from ..monitoring.audit import emit, span

RATE=16000
VERSION=1


def _iir(audio,sos):
    from scipy.signal import sosfilt
    result=np.empty_like(audio)
    state=np.zeros((len(sos),2))
    for start in range(0,len(audio),16384):
        block,state=sosfilt(sos,audio[start:start+16384],zi=state)
        result[start:start+len(block)]=block
    return result


def _denoise(audio):
    # Estimate stationary noise from the quietest sampled frames. Limit suppression
    # to 6 dB and retain the original timeline via overlap/add, including endpoints.
    from scipy.fft import rfft, irfft
    size,hop=512,256
    padded=np.pad(audio,(size,size))
    window=np.hanning(size).astype(np.float32)
    starts=range(0,len(padded)-size+1,hop)
    sample_starts=np.linspace(0,len(starts)-1,min(128,len(starts)),dtype=int)*hop
    spectra=np.stack([np.abs(rfft(padded[s:s+size]*window)) for s in sample_starts])
    energy=np.sum(spectra*spectra,axis=1)
    quiet=spectra[energy<=np.quantile(energy,.2)]
    noise=np.median(quiet,axis=0)
    result=np.zeros_like(padded);weight=np.zeros_like(padded)
    for start in starts:
        spectrum=rfft(padded[start:start+size]*window)
        gain=np.maximum(.5,1-.8*noise/np.maximum(np.abs(spectrum),1e-12))
        result[start:start+size]+=irfft(spectrum*gain,n=size)*window
        weight[start:start+size]+=window*window
    return (result[size:size+len(audio)]/np.maximum(weight[size:size+len(audio)],1e-12)).astype(np.float32)


def apply_filters(audio,options):
    from scipy.signal import butter, iirnotch, tf2sos
    data=np.asarray(audio,dtype=np.float32)
    if data.ndim!=1 or not np.isfinite(data).all():raise ValueError('Expected finite mono audio samples')
    if not len(data) or not options.enabled:return data
    # Every transform returns new samples: never mutate a caller's original audio.
    original=data
    if options.rumble:data=_iir(data,butter(2,80,btype='highpass',fs=RATE,output='sos'))
    if options.hum_hz:
        b,a=iirnotch(options.hum_hz,30,fs=RATE)
        data=_iir(data,tf2sos(b,a))
    if options.denoise:data=_denoise(data)
    if options.normalize:
        peak=max(abs(float(data.min())),abs(float(data.max())))
        if data is original:data=data.copy()
        if peak>1e-5:data*=min(4.,10**(-3/20)/peak)
    # Filters can overshoot; guarantee valid input without changing its length.
    return np.clip(data,-1,1,out=data)


def measured_filters(audio,options):
    """CPU is process-wide; RSS peak is sampled, not an exact allocation peak."""
    process=psutil.Process(os.getpid())
    baseline=process.memory_info().rss
    peak=[baseline];stopped=Event()
    def sample():
        while not stopped.wait(.01):peak[0]=max(peak[0],process.memory_info().rss)
    sampler=Thread(target=sample,daemon=True,name='aleph-filter-memory')
    started=perf_counter();cpu=process_time();sampler.start()
    try:result=apply_filters(audio,options)
    finally:
        cpu=process_time()-cpu;elapsed=perf_counter()-started
        stopped.set();sampler.join()
    peak[0]=max(peak[0],process.memory_info().rss)
    seconds=len(audio)/RATE
    metrics=dict(filter_version=VERSION,filters=options.model_dump(),audio_seconds=seconds,
        duration_seconds=elapsed,process_cpu_seconds=cpu,
        real_time_factor=elapsed/seconds if seconds else 0,
        rss_before_bytes=baseline,rss_peak_sampled_bytes=peak[0],rss_growth_sampled_bytes=max(0,peak[0]-baseline),
        rss_sample_interval_ms=10,input_bytes=audio.nbytes,output_bytes=result.nbytes,
        input_peak=max(abs(float(audio.min())),abs(float(audio.max()))) if len(audio) else 0,
        output_peak=max(abs(float(result.min())),abs(float(result.max()))) if len(result) else 0)
    return result,metrics


def prepare_audio(audio,settings):
    options=AudioFilterSettings.model_validate(settings)
    if not options.enabled:
        emit('audit.audio_filters',filter_version=VERSION,filters=options.model_dump(),enabled=False)
        return audio
    with span('audio.preprocess',filters=options.model_dump(),filter_version=VERSION):
        if isinstance(audio,(str,Path)):
            from faster_whisper.audio import decode_audio
            audio=decode_audio(str(audio),sampling_rate=RATE)
        result,metrics=measured_filters(audio,options)
        emit('audit.audio_filters',enabled=True,**metrics)
        return result
