"""Exercise Bash orchestration with fake tools: no installs, downloads or GUI."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[2]


def launcher(tmp_path):
    scripts=tmp_path/'scripts';scripts.mkdir()
    shutil.copy(ROOT/'scripts/setup-and-run-debug.sh',scripts)
    bin=tmp_path/'bin';bin.mkdir()
    for name in ['uname','swift','xcrun']:
        file=bin/name
        file.write_text('#!/bin/bash\necho Darwin\n')
        file.chmod(0o755)
    venv=tmp_path/'.venv/bin';venv.mkdir(parents=True)
    python=venv/'python'
    python.write_text('''#!/bin/bash
set -e
printf '%s\\n' "$*" >> "$SETUP_TEST_LOG"
case "$*" in
  *setup_checks.py*dependencies*)
    if [[ "${SETUP_TEST_MISSING:-0}" == 1 && ! -f "$SETUP_TEST_ROOT/installed" ]]; then exit 1; fi ;;
  *pip*install*) touch "$SETUP_TEST_ROOT/installed" ;;
  *setup_checks.py*download-whisper*) touch "$SETUP_TEST_ROOT/whisper" ;;
  *setup_checks.py*whisper*)
    if [[ "${SETUP_TEST_MISSING:-0}" == 1 && ! -f "$SETUP_TEST_ROOT/whisper" ]]; then exit 1; fi ;;
esac
''')
    python.chmod(0o755)
    run=scripts/'run-dev.sh'
    run.write_text('#!/bin/bash\necho "launched $ALEPH_LOG_LEVEL $ALEPH_LOCAL_MODEL_ONLY" >> "$SETUP_TEST_LOG"\n')
    run.chmod(0o755)
    env=dict(os.environ,PATH=str(bin)+':'+os.environ['PATH'],SETUP_TEST_LOG=str(tmp_path/'calls'),SETUP_TEST_ROOT=str(tmp_path))
    return scripts/'setup-and-run-debug.sh',env


def test_repeat_launch_skips_ready_dependencies_and_models(tmp_path):
    script,env=launcher(tmp_path)
    for _ in range(2): subprocess.run(['/bin/bash',str(script),'--no-blackhole'],env=env,check=True,capture_output=True)
    calls=(tmp_path/'calls').read_text()
    assert 'pip install' not in calls
    assert 'download-whisper' not in calls
    assert 'setup-speakers.py' not in calls
    assert calls.count('launched DEBUG true')==2
    assert 'dependencies --speakers' in calls


def test_missing_setup_is_repaired_only_once(tmp_path):
    script,env=launcher(tmp_path);env['SETUP_TEST_MISSING']='1'
    for _ in range(2): subprocess.run(['/bin/bash',str(script),'--no-blackhole','--no-speakers','--setup-only'],env=env,check=True,capture_output=True)
    calls=(tmp_path/'calls').read_text()
    assert calls.count('-m pip install -e ./backend')==1
    assert calls.count('setup_checks.py download-whisper')==1
    assert 'setup_checks.py speakers' not in calls
    assert 'launched' not in calls


def test_model_validation_marker_invalidates_when_files_change(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('setup_checks',ROOT/'scripts/setup_checks.py')
    checks=importlib.util.module_from_spec(spec);spec.loader.exec_module(checks)
    monkeypatch.setattr(checks,'runtime_versions',lambda:{'runtime':'1'})
    (tmp_path/'config.yaml').write_text('pipeline: local')
    (tmp_path/'weights.bin').write_bytes(b'weights')
    assert not checks.speaker_ready(tmp_path)
    checks.mark_speaker_ready(tmp_path)
    assert checks.speaker_ready(tmp_path)
    (tmp_path/'weights.bin').write_bytes(b'updated weights')
    assert not checks.speaker_ready(tmp_path)
    checks.mark_speaker_ready(tmp_path)
    monkeypatch.setattr(checks,'runtime_versions',lambda:{'runtime':'2'})
    assert not checks.speaker_ready(tmp_path)


def test_dev_launcher_refuses_duplicate_backend(tmp_path):
    script,env=launcher(tmp_path)
    shutil.copy(ROOT/'scripts/run-dev.sh',script.parent/'run-dev.sh')
    # The fake Python health probe succeeds: an existing backend is already up.
    result=subprocess.run(['/bin/bash',str(script.parent/'run-dev.sh')],env=env,capture_output=True,text=True)
    assert result.returncode==1
    assert 'already running' in result.stderr


def test_dev_launcher_does_not_open_app_if_backend_fails(tmp_path):
    script,env=launcher(tmp_path)
    shutil.copy(ROOT/'scripts/run-dev.sh',script.parent/'run-dev.sh')
    python=tmp_path/'.venv/bin/python'
    python.write_text('#!/bin/bash\nexit 1\n');python.chmod(0o755)
    backend=script.parent/'run-backend.sh'
    backend.write_text('#!/bin/bash\nexit 7\n');backend.chmod(0o755)
    swift=tmp_path/'bin/swift'
    swift.write_text('#!/bin/bash\necho opened >> "$SETUP_TEST_LOG"\n');swift.chmod(0o755)
    result=subprocess.run(['/bin/bash',str(script.parent/'run-dev.sh')],env=env,capture_output=True,text=True,timeout=5)
    assert result.returncode==1
    assert 'Backend exited during startup' in result.stderr
    assert not (tmp_path/'calls').exists()
