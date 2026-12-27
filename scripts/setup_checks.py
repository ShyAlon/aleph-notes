"""Cheap, offline setup probes used by the Bash launcher (no inference loads)."""
import argparse
import importlib.util
import json
import sys
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = '.aleph-ready.json'


def dependencies(speakers=False):
    try:
        from packaging.requirements import Requirement
    except ImportError:
        from pip._vendor.packaging.requirements import Requirement
    project = tomllib.loads((ROOT/'backend'/'pyproject.toml').read_text())['project']
    required = project['dependencies'] + (project['optional-dependencies']['speakers'] if speakers else [])
    missing = []
    for value in required:
        requirement = Requirement(value)
        if requirement.marker and not requirement.marker.evaluate(): continue
        try: installed = version(requirement.name)
        except PackageNotFoundError:
            missing.append(value)
            continue
        if installed not in requirement.specifier: missing.append(value)
    spec = importlib.util.find_spec('aleph_backend')
    if spec is None or Path(spec.origin).resolve().parent != ROOT/'backend'/'aleph_backend':
        missing.append('editable backend from this checkout')
    if missing: raise RuntimeError('Missing or incompatible: ' + ', '.join(missing))


def whisper_path(model=None):
    from aleph_backend.config.config import Config
    from faster_whisper.utils import download_model
    model = model or Config().model
    if Path(model).expanduser().is_dir(): return Path(model).expanduser()
    return Path(download_model(model, local_files_only=True))


def check_whisper_model(model):
    path = whisper_path(model)
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        file = path/name
        if not file.is_file() or file.stat().st_size == 0:
            raise RuntimeError(f'Incomplete Whisper model: missing {name}')


def required_whisper_models():
    from aleph_backend.config.config import Config
    from aleph_backend.models.settings import Settings
    from aleph_backend.transcription.accurate import HEBREW_MODEL,HEBREW_LARGE_MODEL
    config=Config()
    path=config.data_dir/'settings.json'
    settings=Settings.model_validate(json.loads(path.read_text()) if path.exists() else {})
    models=[config.model]
    if config.model=='large-v3-turbo':
        selected={'hebrew':HEBREW_MODEL,'hebrew_large':HEBREW_LARGE_MODEL}.get(settings.transcription_model)
        if selected:models.append(selected)
    return models


def check_whisper():
    for model in required_whisper_models():check_whisper_model(model)


def runtime_versions():
    return {name: version(name) for name in ('pyannote.audio', 'torch', 'torchaudio', 'torchcodec')}


def speaker_ready(path):
    try:
        record = json.loads((path/MARKER).read_text())
        if record['versions'] != runtime_versions(): return False
        if 'config.yaml' not in record['files']: return False
        for name, expected in record['files'].items():
            stat = (path/name).stat()
            if [stat.st_size, stat.st_mtime_ns] != expected: return False
        return True
    except (OSError, ValueError, KeyError, PackageNotFoundError): return False


def mark_speaker_ready(path):
    files = {}
    for file in path.rglob('*'):
        relative = file.relative_to(path)
        if any(part.startswith('.') for part in relative.parts) or not file.is_file(): continue
        stat = file.stat()
        files[str(relative)] = [stat.st_size, stat.st_mtime_ns]
    temporary = path/(MARKER+'.tmp')
    temporary.write_text(json.dumps({'versions': runtime_versions(), 'files': files}))
    temporary.chmod(0o600)
    temporary.replace(path/MARKER)


def backend_ready():
    import http.client
    import socket
    from aleph_backend.config.config import Config
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        sock.connect(str(Config().socket_path))
        connection = http.client.HTTPConnection('localhost', timeout=0.5)
        connection.sock = sock
        try:
            connection.request('GET', '/health')
            response = connection.getresponse()
            if response.status != 200 or json.loads(response.read())['status'] != 'ok':
                raise RuntimeError('Backend is not healthy')
        finally: connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('check', choices=['dependencies', 'whisper', 'speakers', 'download-whisper', 'backend-ready'])
    parser.add_argument('--speakers', action='store_true')
    args = parser.parse_args()
    try:
        if args.check == 'dependencies': dependencies(args.speakers)
        elif args.check == 'whisper': check_whisper()
        elif args.check == 'speakers':
            from aleph_backend.config.config import Config
            if not speaker_ready(Config().diarization_model):
                raise RuntimeError('Speaker model needs setup or local validation')
        elif args.check == 'download-whisper':
            from aleph_backend.config.config import Config
            from faster_whisper.utils import download_model
            for model in required_whisper_models():
                try:check_whisper_model(model)
                except Exception:
                    if Path(model).expanduser().is_dir():raise
                    download_model(model)
                    check_whisper_model(model)
        else: backend_ready()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__': sys.exit(main())
