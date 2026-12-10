#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ -x "$PWD/build/toolchain/usr/bin/arm-none-eabi-gcc" ]; then
    export PATH="$PWD/build/toolchain/usr/bin:$PATH"
fi
rev=$(awk '$1=="bd_pressure" {print $3}' upstream.lock)
for stage in firmware-baseline firmware; do
    mkdir -p "build/$stage"
    git -C upstream/bd_pressure archive "$rev" firmware_src | tar -x -C "build/$stage"
    tree="build/$stage/firmware_src"
    if [ "$stage" = firmware ]; then
        patch -s -d "build/$stage" -p1 < firmware/usb-stream.patch
        cp firmware/bdp_stream.h "$tree/Core/Inc/"
        cp firmware/bdp_stream*.c "$tree/Core/Src/"
    fi
    make -C "$tree" clean
    make -C "$tree" -j "${JOBS:-4}" > "build/$stage.log" 2>&1 || {
        tail -40 "build/$stage.log" >&2; exit 1;
    }
    tail -10 "build/$stage.log"
done
mkdir -p release/firmware
for ext in elf bin hex; do
    cp "build/firmware/firmware_src/build-usb/bdpressure-usb.$ext" "release/firmware/bdpressureE-usb-1.1.0.$ext"
done
cp build/firmware/firmware_src/build-usb/bdpressure-usb.map release/firmware/bdpressureE-usb-1.1.0.map
cp build/firmware-baseline/firmware_src/release_hex/BDpressureE_usb_1.0.0.hex release/firmware/BDpressureE_usb_1.0.0-pinned-upstream.hex
grep -E 'warning:' build/firmware.log > release/firmware/COMPILER_WARNINGS.txt || :
grep -A2 '^Memory region' build/firmware.log > release/firmware/MEMORY.txt
find build/firmware/firmware_src/build-usb -name '*.su' -exec awk '$2 > 0' {} + \
    | sort -nr -k2 > release/firmware/STACK_USAGE.txt
arm-none-eabi-gcc --version > release/firmware/TOOLCHAIN.txt
(cd release/firmware && sha256sum ./*.hex ./*.elf ./*.bin ./*.map > SHA256SUMS)
