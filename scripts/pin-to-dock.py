#!/usr/bin/env python3
"""Pin the packaged local app without replacing other Dock items."""
import argparse
from pathlib import Path
import plistlib
import subprocess
from urllib.parse import unquote,urlparse


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',type=Path,default=Path(__file__).resolve().parents[1]/'dist/Aleph Notes.app')
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args();app=args.app.resolve()
    if not (app/'Contents/MacOS/AlephNotes').is_file():parser.error('Build the app with scripts/package-release.sh first')
    result=subprocess.run(['/usr/bin/defaults','export','com.apple.dock','-'],capture_output=True,check=True)
    preferences=plistlib.loads(result.stdout)
    for item in preferences.get('persistent-apps',[]):
        url=item.get('tile-data',{}).get('file-data',{}).get('_CFURLString','')
        if Path(unquote(urlparse(url).path)).resolve()==app:
            print('Aleph Notes is already pinned in the Dock.');return
    tile={'tile-type':'file-tile','tile-data':{'file-data':{'_CFURLString':app.as_uri()+'/', '_CFURLStringType':15},'file-label':'Aleph Notes','file-type':41}}
    if args.dry_run:
        print('Would pin '+str(app));return
    xml=plistlib.dumps(tile,fmt=plistlib.FMT_XML).decode()
    subprocess.run(['/usr/bin/defaults','write','com.apple.dock','persistent-apps','-array-add',xml],check=True)
    subprocess.run(['/usr/bin/killall','Dock'],check=True)
    print('Pinned Aleph Notes in the Dock.')

if __name__=='__main__':main()
