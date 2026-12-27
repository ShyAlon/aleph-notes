#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
work="$(mktemp -d /tmp/aleph-bilingual-checks.XXXXXX)"
trap 'rm -rf "$work"' EXIT
helper="$(scripts/build-material-extractor.sh)"
swift -module-cache-path /tmp/aleph-material-cache frontend/Tests/MaterialExtractorFixtures.swift "$work" >/dev/null
.venv/bin/python - "$helper" "$work" <<'PY'
import sys,subprocess,json,os,zipfile
from pathlib import Path
sys.path.insert(0,'backend')
from aleph_backend.materials.service import MaterialService,pptx_pages
from aleph_backend.storage.database import Database
helper,folder=Path(sys.argv[1]),Path(sys.argv[2])
for name in ('scanned.pdf','mixed.pdf','bilingual.png'):
    result=subprocess.run([str(helper),str(folder/name),'1',str(os.getpid())],capture_output=True,text=True,check=True)
    page=json.loads(result.stdout.splitlines()[-1])
    assert 'אנרגיה' in page['text'] and 'nucleation' in page['text'].lower(),page
    assert page['warning']=='' and page['ocr_engine']=='tesseract:heb+eng',page
    if name=='mixed.pdf':assert 'Selectable English lecture notes' in page['text']
    print(name+': Hebrew and English retained')
path=folder/'mixed.pptx'
with zipfile.ZipFile(path,'w') as z:
    z.writestr('ppt/slides/slide1.xml','<p:sld xmlns:p="p" xmlns:a="a" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><a:t>Selectable English technical notes with more than sixty characters: chemistry and equilibrium.</a:t><a:blip r:embed="picture"/></p:sld>')
    z.writestr('ppt/slides/_rels/slide1.xml.rels','<Relationships><Relationship Id="picture" Type="x/image" Target="../media/figure.png"/></Relationships>')
    z.write(folder/'bilingual.png','ppt/media/figure.png')
svc=MaterialService(Database(folder/'data/notes.sqlite3'),folder/'data',helper=helper)
page=list(pptx_pages(path,svc.read_image))[0]
assert 'אנרגיה' in page['text'] and 'nucleation' in page['text'].lower() and 'Selectable English technical notes' in page['text']
assert page['warning']=='' and page['extractor_version']==2
print('mixed.pptx: embedded Hebrew/English image and native text retained')
PY
