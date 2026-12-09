#!/usr/bin/env bash
# Backward-compatible entrypoint: accept home directory OR Klipper checkout.
set -euo pipefail
root="${1:-$HOME}"
if [[ ! -d "$root/klippy/extras" ]]; then root="$root/klipper"; fi
exec bash "$(dirname -- "$0")/install-usb.sh" "$root"
