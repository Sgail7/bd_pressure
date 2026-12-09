#!/usr/bin/env bash
set -euo pipefail
root="${1:?Usage: restore-usb.sh /path/to/klipper /path/to/driver-backup}"
backup="${2:?Specify driver backup directory}"
[[ -d "$root/klippy/extras" && -d "$backup" ]] || exit 1
if command -v systemctl >/dev/null && systemctl is-active --quiet klipper; then
    echo 'Stop Klipper before rollback.' >&2; exit 1
fi
for name in bdpressure.py bdpressure_usb.py bdpressure_check.py bdp_guard.py bdpressure_calibrate.py bdpressure_pa_math.py bdpressure_experiments.py bdpressure_experiment_math.py; do
    [[ -e "$backup/$name.original" || -L "$backup/$name.original" || -f "$backup/$name.absent" ]] || {
        echo "Incomplete backup: $name" >&2; exit 1;
    }
done
for name in bdpressure.py bdpressure_usb.py bdpressure_check.py bdp_guard.py bdpressure_calibrate.py bdpressure_pa_math.py bdpressure_experiments.py bdpressure_experiment_math.py; do
    rm -f -- "$root/klippy/extras/$name"
    if [[ -e "$backup/$name.original" || -L "$backup/$name.original" ]]; then
        cp -a -- "$backup/$name.original" "$root/klippy/extras/$name"
    fi
done
echo 'Driver links restored. Restore config and sensor firmware separately before normal use.'
