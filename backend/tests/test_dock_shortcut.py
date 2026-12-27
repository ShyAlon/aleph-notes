import importlib.util
from pathlib import Path
import plistlib
from types import SimpleNamespace


def load():
    path=Path(__file__).resolve().parents[2]/'scripts/pin-to-dock.py'
    spec=importlib.util.spec_from_file_location('dock_shortcut',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def test_pin_preserves_existing_items_and_repeated_run_is_idempotent(tmp_path,monkeypatch):
    module=load();app=tmp_path/'Aleph Notes.app';binary=app/'Contents/MacOS/AlephNotes'
    binary.parent.mkdir(parents=True);binary.touch()
    preferences={'persistent-apps':[{'tile-data':{'file-data':{'_CFURLString':'file:///Applications/Mail.app/'}}}]}
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        if args[1]=='export':return SimpleNamespace(stdout=plistlib.dumps(preferences))
        if args[1]=='write':preferences['persistent-apps'].append(plistlib.loads(args[-1].encode()))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess,'run',run)
    monkeypatch.setattr('sys.argv',['pin-to-dock.py','--app',str(app)])
    module.main()
    assert len(preferences['persistent-apps'])==2
    assert calls[1][1:5]==['write','com.apple.dock','persistent-apps','-array-add']
    calls.clear();module.main()
    assert len(calls)==1 and calls[0][1]=='export'


def test_dry_run_does_not_change_dock(tmp_path,monkeypatch):
    module=load();app=tmp_path/'Aleph Notes.app';binary=app/'Contents/MacOS/AlephNotes'
    binary.parent.mkdir(parents=True);binary.touch();calls=[]
    def run(args,**kwargs):
        calls.append(args);return SimpleNamespace(stdout=plistlib.dumps({}))
    monkeypatch.setattr(module.subprocess,'run',run)
    monkeypatch.setattr('sys.argv',['pin-to-dock.py','--app',str(app),'--dry-run'])
    module.main()
    assert len(calls)==1 and calls[0][1]=='export'
