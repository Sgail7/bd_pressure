#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
test -s release/firmware/SHA256SUMS || scripts/build-firmware.sh
stage=$(mktemp -d "$PWD/build/release-stage.XXXXXX")
trap 'rm -rf "$stage"' EXIT HUP INT TERM
${PYTHON:-python3} scripts/build-printer-payload.py "$stage/release"
(cd "$stage/release/web" && find bdpressure kapat -type f | LC_ALL=C sort | while read -r path; do sha256sum "$path"; done > SHA256SUMS)
cp -a "$stage/release/host" "$stage/release/web" "$stage/release/printer-payload.json" release/
tar -czf release/bdpressureE-1.1.0-local.tar.gz README.md PROGRESS.md docs examples firmware klipper \
    scripts tests virtual web web-kapat upstream.lock requirements-dev.txt LICENSES release/firmware \
    -C "$stage" release/host release/web release/printer-payload.json
(cd release && sha256sum bdpressureE-1.1.0-local.tar.gz > SHA256SUMS)
printf '%s\n' 'Local release: release/bdpressureE-1.1.0-local.tar.gz (read docs/PROVENANCE.md before redistributing)'
