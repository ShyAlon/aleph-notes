"""Explicit one-time download; never uploads audio or persists the supplied token."""
import getpass
import os
import sys


MODEL_REPO = 'pyannote/speaker-diarization-community-1'
MODEL_URL = 'https://huggingface.co/' + MODEL_REPO


def download_speaker_model(path, token):
    from huggingface_hub import HfApi, snapshot_download
    from huggingface_hub.errors import GatedRepoError, HfHubHTTPError
    try:
        print('Checking speaker-model access before downloading…')
        HfApi().auth_check(MODEL_REPO, repo_type='model', token=token)
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        snapshot_download(MODEL_REPO, local_dir=path, token=token)
    except GatedRepoError:
        raise SystemExit(
            'Speaker model access denied (HTTP 403).\n'
            '1. Open ' + MODEL_URL + ' in your browser.\n'
            '2. Sign in to the SAME account that owns your token; accept/request model access.\n'
            '3. Wait for access approval if the page shows a pending request.\n'
            '4. Use a read token permitted to access this model, then rerun the launcher.\n'
            'To launch without speaker setup: ./scripts/setup-and-run-debug.sh --no-speakers\n'
            'The app records without labels and shows a warning until the speaker model is ready.'
        ) from None
    except HfHubHTTPError as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        if status == 401:
            message = 'Hugging Face rejected the token (HTTP 401). Supply a valid read token for your account.'
        elif status == 403:
            message = ('Hugging Face denied permission (HTTP 403). Check model access at ' + MODEL_URL +
                       ' and allow this repository in your token permissions.')
        else:
            message = f'Hugging Face download failed (HTTP {status or "unknown"}). Check connectivity and retry.'
        raise SystemExit(message + '\nCompleted downloads are kept and reused on retry. You can also run with --no-speakers.') from None
    except OSError:
        raise SystemExit('Speaker model setup failed during network or file access. Check connectivity, free space, and folder permissions, then retry. Completed downloads are reused.') from None


def main():
    os.umask(0o077)
    os.environ['HF_HUB_OFFLINE'] = '0'
    os.environ['PYANNOTE_METRICS_ENABLED'] = '0'
    from huggingface_hub import constants
    from aleph_backend.config.config import Config
    from aleph_backend.diarization.pipeline import LocalDiarizer
    constants.HF_HUB_OFFLINE = False
    from setup_checks import speaker_ready, mark_speaker_ready
    path = Config().diarization_model
    if speaker_ready(path):
        print('Speaker model already validated; skipping setup.')
        return
    # Existing/manual downloads need only an offline validation, not a token.
    if LocalDiarizer(path).installed():
        try:
            print('Checking existing local speaker model…')
            LocalDiarizer(path).load()
        except Exception as exc:
            print(f'Local validation failed: {type(exc).__name__}. Checking model download next.')
            os.environ['HF_HUB_OFFLINE'] = '0'
            constants.HF_HUB_OFFLINE = False
        else:
            mark_speaker_ready(path)
            print('Local speaker model is ready; no download needed.')
            return
    print('Accept access terms at https://huggingface.co/pyannote/speaker-diarization-community-1 first.')
    if not os.getenv('HF_TOKEN') and not sys.stdin.isatty():
        raise SystemExit('Speaker setup needs HF_TOKEN or an interactive Terminal. Use --no-speakers to skip it.')
    token = (os.getenv('HF_TOKEN') or getpass.getpass('Hugging Face read token (not saved): ')).strip()
    if not token.strip(): raise SystemExit('A token is required. Accept the model terms first; see docs/speakers.md.')
    download_speaker_model(path, token)
    print('Checking local model load with network access disabled…')
    LocalDiarizer(path).load()
    mark_speaker_ready(path)
    print('Ready. Restart Aleph Notes. Speaker labels default to on; re-enable them in Settings if previously turned off.')


if __name__ == '__main__': main()
