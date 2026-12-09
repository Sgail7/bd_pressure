#!/usr/bin/env bash
# Run ONLY after stopping Klipper. Never flashes firmware or edits printer config.
set -euo pipefail
root="${1:-$HOME/klipper}"
source_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
[[ -d "$root/klippy/extras" ]] || { echo "Not a Klipper checkout: $root" >&2; exit 1; }
if command -v systemctl >/dev/null && systemctl is-active --quiet klipper; then
    echo 'Stop Klipper first: sudo systemctl stop klipper' >&2
    exit 1
fi
backup="$HOME/bdp_usb_driver_backups/$(date +%Y%m%d_%H%M%S)_$$"
mkdir -p "$backup"
cp -- "$source_dir/restore-usb.sh" "$backup/restore-matching-drivers.sh"
for name in bdpressure.py bdpressure_usb.py bdpressure_check.py bdp_guard.py bdpressure_calibrate.py bdpressure_pa_math.py bdpressure_experiments.py bdpressure_experiment_math.py; do
    destination="$root/klippy/extras/$name"
    if [[ -e "$destination" || -L "$destination" ]]; then
        # Preserve original link and a dereferenced content copy, when available.
        cp -a -- "$destination" "$backup/$name.original"
        if [[ -f "$destination" ]]; then cp -L -- "$destination" "$backup/$name.content"; fi
    else
        touch "$backup/$name.absent"
    fi
    ln -sfn -- "$source_dir/$name" "$destination"
    if [[ -f "$root/.git/info/exclude" ]] && ! grep -qxF "klippy/extras/$name" "$root/.git/info/exclude"; then
        printf '%s\n' "klippy/extras/$name" >> "$root/.git/info/exclude"
    fi
done
printf 'Installed links. Driver backup: %s\n' "$backup"
printf 'No config changes, flash writes, service starts, or guard activation performed.\n'
