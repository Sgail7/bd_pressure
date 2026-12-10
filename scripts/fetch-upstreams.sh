#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p upstream
while read -r name url rev; do
    dest="upstream/$name"
    if [ ! -d "$dest/.git" ]; then
        git init -q "$dest"
        git -C "$dest" remote add origin "$url"
    fi
    if ! git -C "$dest" cat-file -e "$rev^{commit}" 2>/dev/null; then
        git -C "$dest" fetch -q --depth 1 "$url" "$rev"
    fi
    if [ "$(git -C "$dest" rev-parse HEAD 2>/dev/null || :)" != "$rev" ]; then
        git -C "$dest" checkout -q --detach "$rev"
    fi
    if [ "$name" = bd_pressure ]; then
        git -C "$dest" tag stable-usb-baseline "$rev" 2>/dev/null ||
            test "$(git -C "$dest" rev-parse stable-usb-baseline)" = "$rev"
    fi
done < upstream.lock
