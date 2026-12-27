#!/usr/bin/env python3
"""Explicit MLX weight provisioning; normal transcription remains offline."""
import argparse
from pathlib import Path
import platform
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from aleph_backend.transcription.mlx_loader import MLX_MODELS


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',choices=MLX_MODELS,default='hebrew_large')
    args=parser.parse_args()
    if sys.platform!='darwin' or platform.machine()!='arm64':parser.error('MLX requires Apple Silicon macOS')
    try:import mlx_whisper
    except ImportError:parser.error('Install the optional engine first: .venv/bin/python -m pip install -e "./backend[mlx]"')
    from huggingface_hub import snapshot_download
    path=snapshot_download(MLX_MODELS[args.model],allow_patterns=['config.json','weights.safetensors','weights.npz'],max_workers=2)
    print('Cached MLX model:',path)


if __name__=='__main__':main()
