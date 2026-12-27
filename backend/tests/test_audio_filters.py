import logging
from types import SimpleNamespace
import numpy as np
import pytest
from aleph_backend.audio.filters import apply_filters, prepare_audio, measured_filters
from aleph_backend.models.settings import AudioFilterSettings, Settings
from aleph_backend.config.config import Config
from aleph_backend.transcription.transcriber import Transcriber


def tone(hz,seconds=3,level=.1):
    return (level*np.sin(np.arange(round(16000*seconds))*2*np.pi*hz/16000)).astype(np.float32)


def rms(audio):return np.sqrt(np.mean(audio**2))


def test_defaults_and_disabled_path_do_not_decode_or_change_audio():
    assert not Settings().audio_filters.enabled
    assert Settings.model_validate({'audio_filters':{'rumble':True}}).audio_filters.rumble
    assert prepare_audio('/missing/file.flac',{})=='/missing/file.flac'
    samples=tone(440)
    assert prepare_audio(samples,{}) is samples
    with pytest.raises(ValueError):AudioFilterSettings(hum_hz=55)


def test_rumble_and_hum_target_noise_without_removing_voice_band():
    low=tone(25);voice=tone(1000)
    opts=AudioFilterSettings(rumble=True)
    assert rms(apply_filters(low,opts)[16000:])<rms(low)*.15
    assert rms(apply_filters(voice,opts)[16000:])>rms(voice)*.95
    for hz in (50,60):
        opts=AudioFilterSettings(hum_hz=hz)
        assert rms(apply_filters(tone(hz),opts)[16000:])<.01*rms(tone(hz))
        assert rms(apply_filters(voice,opts)[16000:])>.95*rms(voice)


def test_normalization_is_bounded_and_silence_stays_silent():
    opts=AudioFilterSettings(normalize=True)
    quiet=tone(440,level=.01)
    np.testing.assert_allclose(apply_filters(quiet,opts),quiet*4,atol=1e-7)
    loud=tone(440,level=.95)
    assert np.max(np.abs(apply_filters(loud,opts)))==pytest.approx(10**(-3/20))
    assert not apply_filters(np.zeros(100,dtype=np.float32),opts).any()


def test_denoising_reduces_stationary_noise_preserves_shape_and_source():
    rng=np.random.default_rng(3)
    audio=rng.normal(0,.02,48000).astype(np.float32)
    saved=audio.copy()
    output=apply_filters(audio,AudioFilterSettings(denoise=True))
    assert output.shape==audio.shape and output.dtype==np.float32
    assert np.isfinite(output).all() and rms(output)<rms(audio)
    np.testing.assert_array_equal(audio,saved)
    for size in (0,1,255,512,1001):
        result=apply_filters(np.zeros(size,dtype=np.float32),AudioFilterSettings(denoise=True))
        assert result.shape==(size,) and np.isfinite(result).all() and not result.any()


def test_metrics_and_all_transcription_paths_receive_filtered_samples(tmp_path,monkeypatch,caplog):
    import soundfile as sf
    audio=tone(440,seconds=1,level=.01)
    path=tmp_path/'000000.flac';sf.write(path,audio,16000,subtype='PCM_16')
    original=path.read_bytes()
    config=Config(language="en",local_model_only=True)
    transcriber=Transcriber(config,filters_provider=lambda:{'normalize':True})
    inputs=[]
    class Model:
        def transcribe(self,audio,**kwargs):
            inputs.append(audio)
            return iter([]),None
    loader=SimpleNamespace(load=lambda:Model(),config=config)
    transcriber.loader=loader
    monkeypatch.setattr(transcriber,'loader_for',lambda *a:loader)
    chunk=dict(path=str(path),start_sec=0,duration=1,language='en')
    with caplog.at_level(logging.INFO):
        assert transcriber.transcribe(str(path))==[]
        assert transcriber.transcribe_accurate(chunk,[chunk])==[]
        assert transcriber.verify_audio([chunk],0,1,{})==''
    assert len(inputs)==3
    assert all(isinstance(x,np.ndarray) and np.max(np.abs(x))>.035 for x in inputs)
    assert path.read_bytes()==original
    events=[record.context for record in caplog.records if record.message=='audit.audio_filters']
    assert len(events)==3 and all(row['enabled'] and row['duration_seconds']>=0 and row['process_cpu_seconds']>=0 for row in events)
    assert all('rss_peak_sampled_bytes' in row and row['filter_version']==1 for row in events)
    result,metrics=measured_filters(audio,AudioFilterSettings())
    assert result is audio and metrics['audio_seconds']==1


def test_settings_save_reload_and_provider(tmp_path):
    from fastapi.testclient import TestClient
    from aleph_backend.main import create_app
    from test_pipeline import Capture
    config=Config(data_dir=tmp_path)
    filters=dict(rumble=True,hum_hz=50,denoise=True,normalize=True)
    with TestClient(create_app(config,Capture)) as client:
        settings=client.get('/settings').json()
        assert not any(settings['audio_filters'].values())
        settings['audio_filters']=filters
        response=client.put('/settings',json=settings)
        assert response.status_code==200,response.text
        assert client.app.state.service.worker.transcriber.filters_provider()==filters
    with TestClient(create_app(config,Capture)) as client:
        assert client.get('/settings').json()['audio_filters']==filters


def test_audit_report_groups_filter_cost_by_settings():
    import importlib.util
    from pathlib import Path
    path=Path(__file__).resolve().parents[2]/'scripts/audit-process.py'
    spec=importlib.util.spec_from_file_location('filter_audit_report',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    rows=[dict(event='audit.audio_filters',enabled=True,filters={'rumble':True},
        duration_seconds=value,real_time_factor=value/120,audio_seconds=120,
        process_cpu_seconds=value,rss_growth_sampled_bytes=1024) for value in (1,3)]
    report=module.summarize(rows)['audio_filters']
    assert len(report)==1 and report[0]['calls']==2
    assert report[0]['median_seconds']==2 and report[0]['audio_seconds']==240
    assert report[0]['process_cpu_seconds']==4 and report[0]['max_rss_growth_sampled_bytes']==1024
