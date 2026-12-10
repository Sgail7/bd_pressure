#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p build/native
inc=build/firmware/firmware_src/Core/Inc
parser=build/firmware/firmware_src/Core/Src/bdp_usb.c
test -f "$parser" || { echo 'Run scripts/build-firmware.sh first' >&2; exit 1; }
set -- -I"$inc" -Ifirmware -DBDP_ENABLE_STREAM "$parser" firmware/bdp_stream.c firmware/bdp_stream_wire.c virtual/sensor_hooks.c
${CC:-cc} -Wall -Wextra -fPIC -O2 -shared "$@" -o build/native/sensor.so
if command -v clang >/dev/null; then
    clang -O1 -g -fsanitize=fuzzer,address,undefined -fno-omit-frame-pointer \
        "$@" tests/fuzz_stream.c -o build/native/fuzz-stream
fi
