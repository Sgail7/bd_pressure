#!/usr/bin/env bash
# Everything goes under specified workspace (default .local-virtual in checkout).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORKSPACE="${1:-$REPO/.local-virtual}"
mkdir -p "$WORKSPACE/vendor" "$WORKSPACE/tmp" "$WORKSPACE/virtual/results"
WORKSPACE="$(cd "$WORKSPACE" && pwd)"
KLIPPER="$WORKSPACE/vendor/klipper"
REV=f7e0207c4e82c1961476874aad070b1dfc76667e
if [[ ! -d "$KLIPPER/.git" ]]; then
    git init "$KLIPPER"
    git -C "$KLIPPER" remote add origin https://github.com/Klipper3d/klipper.git
    git -C "$KLIPPER" fetch --depth=1 origin "$REV"
    git -C "$KLIPPER" checkout --detach FETCH_HEAD
fi
[[ "$(git -C "$KLIPPER" rev-parse HEAD)" == "$REV" ]] || { echo "Klipper revision differs from tested $REV" >&2; exit 1; }
[[ -x "$WORKSPACE/.venv/bin/python" ]] || python3 -m venv "$WORKSPACE/.venv"
PIP_CACHE_DIR="$WORKSPACE/.cache/pip" TMPDIR="$WORKSPACE/tmp" "$WORKSPACE/.venv/bin/pip" install -r "$REPO/experiments/requirements-virtual.txt"
for name in bdpressure bdpressure_usb bdpressure_check bdp_guard bdpressure_calibrate bdpressure_pa_math bdpressure_experiments bdpressure_experiment_math; do
    ln -sfn "$REPO/klipper/$name.py" "$KLIPPER/klippy/extras/$name.py"
done
printf 'Virtual environment ready: %s\n' "$WORKSPACE"
printf 'Run: %s/.venv/bin/python %s/experiments/run_virtual_tests.py --workspace %s\n' "$WORKSPACE" "$REPO" "$WORKSPACE"
