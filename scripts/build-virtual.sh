#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
rev=$(awk '$1=="klipper" {print $3}' upstream.lock)
mkdir -p build/live-klipper
git -C upstream/klipper archive "$rev" | tar -x -C build/live-klipper
cp build/live-klipper/test/configs/linuxprocess.config build/live-klipper/.config
make -C build/live-klipper olddefconfig
make -C build/live-klipper -j "${JOBS:-4}"
scripts/build-native.sh
