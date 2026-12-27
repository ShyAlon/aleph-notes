import importlib.util
import plistlib
import sys
from pathlib import Path


def test_build_stamp_matches_backend_and_is_stable_for_generated_metadata(tmp_path,monkeypatch):
    source=Path(__file__).resolve().parents[2]/'scripts/update-build-info.py'
    spec=importlib.util.spec_from_file_location('build_stamp',source);stamp=importlib.util.module_from_spec(spec);spec.loader.exec_module(stamp)
    swift=tmp_path/'frontend/AlephNotes/App/BuildInfo.swift';swift.parent.mkdir(parents=True)
    backend=tmp_path/'backend/aleph_backend/build_info.py';backend.parent.mkdir(parents=True)
    code=backend.parent/'code.py';code.write_text('first revision')
    monkeypatch.setattr(stamp,'ROOT',tmp_path);monkeypatch.setattr(stamp,'TARGET',swift);monkeypatch.setattr(stamp,'BACKEND_TARGET',backend)
    assert stamp.update()==1 and 'BUILD_NUMBER = 1' in backend.read_text()
    assert stamp.update()==1
    code.write_text('second revision')
    assert stamp.update()==2 and 'static let number = 2' in swift.read_text()
    assert 'BUILD_NUMBER = 2' in backend.read_text()
    backend.write_text('BUILD_NUMBER = 999')
    assert stamp.update()==2 and 'BUILD_NUMBER = 2' in backend.read_text()


def test_update_checks_are_read_only_and_plist_keeps_compiled_version(tmp_path, monkeypatch, capsys):
    source=Path(__file__).resolve().parents[2]/'scripts/update-build-info.py'
    spec=importlib.util.spec_from_file_location('build_stamp_readonly',source)
    stamp=importlib.util.module_from_spec(spec);spec.loader.exec_module(stamp)
    swift=tmp_path/'frontend/AlephNotes/App/BuildInfo.swift';swift.parent.mkdir(parents=True)
    backend=tmp_path/'backend/aleph_backend/build_info.py';backend.parent.mkdir(parents=True)
    code=backend.parent/'code.py';code.write_text('compiled revision')
    monkeypatch.setattr(stamp,'ROOT',tmp_path);monkeypatch.setattr(stamp,'TARGET',swift);monkeypatch.setattr(stamp,'BACKEND_TARGET',backend)
    assert stamp.update()==1
    metadata=(swift.read_bytes(),backend.read_bytes())
    code.write_text('revision edited during build')
    monkeypatch.setattr(sys,'argv',['update-build-info.py','--source'])
    stamp.main()
    assert capsys.readouterr().out.strip()==stamp.source_fingerprint()
    assert (swift.read_bytes(),backend.read_bytes())==metadata
    fingerprint=stamp.source_fingerprint()
    (tmp_path/'backend/pyproject.toml').write_text('[project]\nversion="0.2"\n')
    assert stamp.source_fingerprint()!=fingerprint
    plist=tmp_path/'Info.plist';plist.write_bytes(plistlib.dumps({'CFBundleVersion':'0'}))
    monkeypatch.setattr(sys,'argv',['update-build-info.py','--plist',str(plist),'--build-number','1'])
    stamp.main()
    assert plistlib.loads(plist.read_bytes())['CFBundleVersion']=='1'
    assert (swift.read_bytes(),backend.read_bytes())==metadata
