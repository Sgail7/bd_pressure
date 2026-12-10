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
      '  --wheelhouse DIR        install missing Python packages from local wheels only' \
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
dep_args=()
while (($#)); do
    case $1 in
        --klipper-dir|--klipper-python|--klipper-service|--web-dir|--wheelhouse)
            (( $# >= 2 )) && [[ -n $2 && $2 != --* ]] || fail "Missing value for $1"
            case $1 in
                --klipper-dir) klipper=$2 ;;
                --klipper-python) klipper_python=$2 ;;
                --klipper-service) service=$2 ;;
                --web-dir) web=$2 ;;
                --wheelhouse) dep_args=(--wheelhouse "$2") ;;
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
supports_installer() {
    "$1" -B -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1
}
installer_python=python3
if ! supports_installer "$installer_python"; then
    if [[ -x $klipper_python ]] && supports_installer "$klipper_python"; then
        installer_python=$klipper_python
    else
        fail 'Installer needs Python 3.9+. Check python3 --version and --klipper-python; do not replace system Python.'
    fi
fi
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
    exec "$installer_python" -B "$root/scripts/install.py" rollback "${args[@]}"
fi
[[ -x $klipper_python ]] || fail "No Klipper Python at $klipper_python. Check --klipper-python."
[[ -s $root/release/printer-payload.json ]] || fail 'Packaged host files missing. Extract the updated local release bundle (or run scripts/package-release.sh on the development machine).'
(cd "$root/release/firmware" && sha256sum -c SHA256SUMS) || fail 'Firmware bundle checksum failed. Re-transfer the release.'
[[ -z $web ]] || args+=(--web-dir "$web")
[[ $no_kapat == false ]] || args+=(--no-kapat-web)
"$installer_python" -B "$root/scripts/install.py" install --release-payload --dry-run "${args[@]}"
if [[ $mode == preflight ]]; then
    exec "$klipper_python" -B "$root/scripts/printer-deps.py" check "${dep_args[@]}"
fi
"$klipper_python" -B "$root/scripts/printer-deps.py" install "${dep_args[@]}"
active=$(systemctl show --property=ActiveState --value -- "$service") || fail "Cannot confirm $service is still inactive."
[[ $active == inactive ]] || fail "$service was started during setup. Klipper files were not changed."
exec "$installer_python" -B "$root/scripts/install.py" install --release-payload "${args[@]}"
