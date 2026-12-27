"""Lossless session export using bounded decode buffers and atomic replacement."""
import math
import os
from pathlib import Path
import stat
import shutil
import tempfile

import soundfile as sf

from ..config.constants import SAMPLE_RATE

BLOCK_FRAMES = 16_384


def write_session_audio(chunks, destination):
    destination = Path(destination)
    if not chunks:
        raise ValueError('No retained audio is available for this session')
    seconds = sum(chunk['duration'] for chunk in chunks)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('Session has an invalid duration')

    paths = [Path(chunk['path']) for chunk in chunks]
    if destination.resolve() in {path.resolve() for path in paths}:
        raise ValueError('Choose a destination outside the original audio files')

    source_bytes = 0
    for path in paths:
        try:
            info = path.stat()
        except FileNotFoundError as exc:
            raise ValueError('Retained audio is missing or was cleaned up') from exc
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('Retained audio is missing or was cleaned up')
        source_bytes += info.st_size

    frames = 0
    formats = []
    for index, (chunk, path) in enumerate(zip(chunks, paths)):
        start, duration = chunk['start_sec'], chunk['duration']
        if (chunk['chunk_number'] != index or not math.isfinite(start)
                or not math.isfinite(duration) or duration <= 0
                or abs(start * SAMPLE_RATE - frames) > 1):
            raise ValueError('Session has missing or overlapping audio chunks')
        source = sf.info(path)
        if (source.samplerate != SAMPLE_RATE or source.channels != 1
                or source.subtype != 'PCM_16'
                or abs(source.frames - duration * SAMPLE_RATE) > 1):
            raise ValueError('Audio chunk has an unexpected format or duration')
        frames += source.frames
        formats.append(source.format)

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix='.aleph-audio-', suffix='.flac', dir=destination.parent, delete=False,
        ) as staging:
            temporary = Path(staging.name)
        if len(paths) == 1 and formats[0] == 'FLAC':
            # Preserve an already valid export byte-for-byte, including its
            # encoder settings and metadata. No decode/re-encode is needed.
            shutil.copyfile(paths[0], temporary)
        else:
            with sf.SoundFile(
                temporary, mode='w', samplerate=SAMPLE_RATE, channels=1,
                subtype='PCM_16', format='FLAC', compression_level=1.0,
            ) as output:
                for path in paths:
                    with sf.SoundFile(path) as source:
                        for block in source.blocks(blocksize=BLOCK_FRAMES, dtype='int16'):
                            output.write(block)
        if temporary.stat().st_size > source_bytes:
            raise ValueError(
                'Lossless export would exceed the source audio size; '
                'original files are available in the audio folder'
            )
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
