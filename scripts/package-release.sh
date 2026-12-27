#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
configuration="${1:-release}"
if [[ "$configuration" != debug && "$configuration" != release ]]; then echo "Usage: $0 [debug|release]" >&2; exit 2; fi
echo "ALEPH_UPDATE_STAGE 0.05 Preparing components…"
scripts/setup-ocr.sh
build_number="$(python3 scripts/update-build-info.py --number-only)"
echo "Aleph Notes build $build_number"
build_options=(--disable-sandbox --package-path frontend --configuration "$configuration")
if [[ -n "${ALEPH_SWIFT_SCRATCH_PATH:-}" ]]; then build_options+=(--scratch-path "$ALEPH_SWIFT_SCRATCH_PATH"); fi
echo "ALEPH_UPDATE_STAGE 0.15 Building app…"
swift build "${build_options[@]}"
bin_path="$(swift build "${build_options[@]}" --show-bin-path)"
final_app="$PWD/dist/Aleph Notes.app"
mkdir -p "$PWD/dist"
staging="$(mktemp -d "$PWD/dist/.aleph-build.XXXXXX")"
app="$staging/Aleph Notes.app"
icon_work=""
trap 'rm -rf "$staging"; if [[ -n "$icon_work" ]]; then rm -rf "$icon_work"; fi' EXIT
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
echo "ALEPH_UPDATE_STAGE 0.60 Building document tools…"
extractor="$(scripts/build-material-extractor.sh)"
cp "$extractor" "$app/Contents/Resources/material-extractor"
cp -R frontend/.build/tessdata "$app/Contents/Resources/tessdata"
codesign --force --sign - "$app/Contents/Resources/material-extractor"
cp "$bin_path/AlephNotes" "$app/Contents/MacOS/"
cp frontend/AlephNotes/Resources/Info.plist "$app/Contents/Info.plist"
python3 scripts/update-build-info.py --plist "$app/Contents/Info.plist" --build-number "$build_number"
python3 - "$app/Contents/Info.plist" "$PWD" <<'PY'
import plistlib,sys
from pathlib import Path
path=Path(sys.argv[1]);data=plistlib.loads(path.read_bytes())
data.update(AlephWorkspacePath=sys.argv[2],CFBundleIconFile='AppIcon',LSMultipleInstancesProhibited=True)
path.write_bytes(plistlib.dumps(data))
PY
echo "ALEPH_UPDATE_STAGE 0.75 Packaging app and resources…"
icon_work="$(mktemp -d /tmp/aleph-icon.XXXXXX)"
mkdir "$icon_work/AppIcon.iconset"
swift scripts/make-app-icon.swift "$icon_work/source.png"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$icon_work/source.png" --out "$icon_work/AppIcon.iconset/icon_${size}x${size}.png" >/dev/null
    doubled=$((size * 2))
    sips -z "$doubled" "$doubled" "$icon_work/source.png" --out "$icon_work/AppIcon.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$icon_work/AppIcon.iconset" -o "$app/Contents/Resources/AppIcon.icns"
echo "ALEPH_UPDATE_STAGE 0.85 Signing and installing update…"
codesign --force --sign - "$app"
# Rename complete bundles rather than overwriting an executing Mach-O file.
previous="$PWD/dist/.Aleph Notes.previous.app"
rm -rf "$previous"
if [[ -d "$final_app" ]]; then mv "$final_app" "$previous"; fi
if ! mv "$app" "$final_app"; then
    if [[ -d "$previous" ]]; then mv "$previous" "$final_app"; fi
    exit 1
fi
echo "Built $final_app. Launches the backend from this checkout; Quit saves capture and stops the app-managed backend."
