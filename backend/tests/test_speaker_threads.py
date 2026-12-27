import sys
from types import SimpleNamespace
from aleph_backend.diarization.pipeline import LocalDiarizer


def test_speaker_tensor_pool_is_bounded_without_loading_real_weights(tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(set_num_threads=lambda threads:calls.append(threads)))
    monkeypatch.setitem(sys.modules,'pyannote.audio',SimpleNamespace(Pipeline=SimpleNamespace(from_pretrained=lambda path:SimpleNamespace(segmentation_batch_size=32,embedding_batch_size=32))))
    monkeypatch.setenv('HF_HUB_OFFLINE','1')
    monkeypatch.setenv('PYANNOTE_METRICS_ENABLED','0')
    monkeypatch.delenv('ALEPH_SPEAKER_THREADS',raising=False)
    from huggingface_hub import constants
    monkeypatch.setattr(constants,'HF_HUB_OFFLINE',True)
    adapter=LocalDiarizer(tmp_path)
    monkeypatch.setattr(adapter,'installed',lambda:True)
    pipeline=adapter.load();assert calls==[2]
    assert pipeline.segmentation_batch_size==pipeline.embedding_batch_size==4
    assert adapter.load() is pipeline and calls==[2] # Cached loads retain the configured batches.
    adapter.pipeline=None
    monkeypatch.setenv('ALEPH_SPEAKER_THREADS','100')
    pipeline=adapter.load();assert calls==[2,8]
    assert pipeline.segmentation_batch_size==pipeline.embedding_batch_size==4
