#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
test -s release/firmware/SHA256SUMS || scripts/build-firmware.sh
stage=$(mktemp -d "$PWD/build/release-stage.XXXXXX")
trap 'rm -rf "$stage"' EXIT HUP INT TERM
mkdir -p "$stage/klipper/klippy/extras" release/web
cp upstream/klipper/klippy/extras/load_cell.py "$stage/klipper/klippy/extras"
${PYTHON:-python3} scripts/install.py install --klipper-dir "$stage/klipper" --web-dir "$stage/web"
cp -a "$stage/web/bdpressure" "$stage/web/kapat" release/web/
(cd release/web && find bdpressure kapat -type f | LC_ALL=C sort | while read -r path; do sha256sum "$path"; done > SHA256SUMS)
tar -czf release/bdpressureE-1.1.0-local.tar.gz README.md PROGRESS.md docs examples firmware klipper \
    scripts tests virtual web web-kapat upstream.lock requirements-dev.txt LICENSES release/firmware release/web
(cd release && sha256sum bdpressureE-1.1.0-local.tar.gz > SHA256SUMS)
printf '%s\n' 'Local release: release/bdpressureE-1.1.0-local.tar.gz (read docs/PROVENANCE.md before redistributing)'
