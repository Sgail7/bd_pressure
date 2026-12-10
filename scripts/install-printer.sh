#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

usage() {
    printf '%s\n' \
      'Usage: scripts/install-printer.sh {preflight|install|rollback} [options]' \
      '  --klipper-dir DIR       default: ~/klipper' \
      '  --klipper-python FILE   default: ~/klippy-env/bin/python' \
      '  --klipper-service UNIT  default: klipper.service' \
      '  --web-dir DIR           default: ~/bdpe-web' \
      '  --no-web                skip both frontend directories' \
      '  --no-kapat-web          stage only the diagnostics frontend' \
      'Run as your normal printer user, not with sudo.' \
      'This installer never flashes firmware, edits configuration, or changes service state.'
}
fail() { printf 'bdpressure printer installer: %s\n' "$*" >&2; exit 1; }

case ${1:-} in
    -h|--help) usage; exit 0 ;;
    preflight|install|rollback|uninstall) mode=$1; shift ;;
    *) usage >&2; exit 2 ;;
esac
klipper=$HOME/klipper
klipper_python=$HOME/klippy-env/bin/python
service=klipper.service
web=$HOME/bdpe-web
no_kapat=false
while (($#)); do
    case $1 in
        --klipper-dir|--klipper-python|--klipper-service|--web-dir)
            (( $# >= 2 )) && [[ -n $2 && $2 != --* ]] || fail "Missing value for $1"
            case $1 in
                --klipper-dir) klipper=$2 ;;
                --klipper-python) klipper_python=$2 ;;
                --klipper-service) service=$2 ;;
                --web-dir) web=$2 ;;
            esac
            shift 2 ;;
        --no-web) web=; shift ;;
        --no-kapat-web) no_kapat=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown option: $1" ;;
    esac
done
[[ $EUID != 0 ]] || fail 'Run as the Klipper checkout owner, without sudo.'
[[ $service =~ ^[[:alnum:]_.@-]+\.service$ && $service != -* ]] || fail 'Use the full systemd service name (e.g. klipper.service).'
command -v systemctl >/dev/null || fail 'systemctl unavailable; see non-systemd instructions in docs/PRINTER-INSTALL.md.'
command -v python3 >/dev/null || fail 'Python 3.10+ is required.'
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || fail 'Python 3.10+ is required.'
load=$(systemctl show --property=LoadState --value -- "$service") || fail "Cannot inspect $service. Check unit name and systemd access."
[[ $load == loaded ]] || fail "$service is not loaded. Check --klipper-service."
active=$(systemctl show --property=ActiveState --value -- "$service") || fail "Cannot determine state of $service."
[[ -n $active ]] || fail "No active state returned for $service."
printf 'Klipper unit: %s (%s)\nTarget checkout: %s\n' "$service" "$active" "$klipper"
if [[ $mode != preflight && $active != inactive ]]; then
    fail "After safely finishing printer work, stop $service yourself, then retry. No files were changed."
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
args=(--klipper-dir "$klipper")
if [[ $mode == rollback || $mode == uninstall ]]; then
    exec python3 -B "$root/scripts/install.py" rollback "${args[@]}"
fi
[[ -x $klipper_python ]] || fail "No Klipper Python at $klipper_python. Check --klipper-python."
"$klipper_python" -B - <<'PY' || fail 'Klipper environment check failed. See Python dependency steps in docs/PRINTER-INSTALL.md.'
import sys
if sys.version_info < (3, 10):
    sys.exit('Klipper Python 3.10+ required')
import numpy
import serial
from serial import Serial
print('Klipper Python:', sys.executable, '| pyserial:', serial.VERSION, '| NumPy:', numpy.__version__)
PY
[[ -s $root/release/printer-payload.json ]] || fail 'Packaged host files missing. Extract the updated local release bundle (or run scripts/package-release.sh on the development machine).'
(cd "$root/release/firmware" && sha256sum -c SHA256SUMS) || fail 'Firmware bundle checksum failed. Re-transfer the release.'
[[ -z $web ]] || args+=(--web-dir "$web")
[[ $no_kapat == false ]] || args+=(--no-kapat-web)
[[ $mode != preflight ]] || args+=(--dry-run)
exec python3 -B "$root/scripts/install.py" install --release-payload "${args[@]}"
