#!/bin/bash
# One-time local bilingual OCR setup; no document is sent over the network.
set -euo pipefail
cd "$(dirname "$0")/.."
tesseract_path="${ALEPH_TESSERACT:-}"
if [[ -z "$tesseract_path" ]]; then tesseract_path="$(command -v tesseract || true)"; fi
if [[ -z "$tesseract_path" ]]; then
    for candidate in /opt/homebrew/bin/tesseract /usr/local/bin/tesseract; do
        if [[ -x "$candidate" ]]; then tesseract_path="$candidate"; break; fi
    done
fi
if [[ -z "$tesseract_path" ]]; then
    brew_path="$(command -v brew || true)"
    if [[ -z "$brew_path" ]]; then echo "Install Homebrew and run scripts/setup-ocr.sh for Hebrew+English image OCR." >&2; exit 1; fi
    HOMEBREW_NO_AUTO_UPDATE=1 "$brew_path" install tesseract
    tesseract_path="$("$brew_path" --prefix)/bin/tesseract"
fi
mkdir -p frontend/.build/tessdata
# Official compact integer LSTM language models; fixed release for reproducibility.
for language in heb eng; do
    target="frontend/.build/tessdata/$language.traineddata"
    if [[ ! -s "$target" ]]; then
        curl --fail --location --retry 2 "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/$language.traineddata" --output "$target.part"
        mv "$target.part" "$target"
    fi
done
if [[ ! -s frontend/.build/tessdata/LICENSE ]]; then
    curl --fail --location --retry 2 https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/LICENSE --output frontend/.build/tessdata/LICENSE.part
    mv frontend/.build/tessdata/LICENSE.part frontend/.build/tessdata/LICENSE
fi
OMP_THREAD_LIMIT=1 "$tesseract_path" --tessdata-dir "$PWD/frontend/.build/tessdata" --list-langs
