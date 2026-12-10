# Installation and test environments

## Virtual printer

Linux only. Needs C toolchains (`gcc`, `make`, Python headers/CFFI, GNU `arm-none-eabi-gcc` + newlib/binutils, `clang` for fuzzing), `patch`, Git, `uv` and Chromium's runtime libraries. No printer devices used. The virtual fixture builds a stock Klipper **Linux-process** MCU; `src/simulator` at this pin has no interactive serial receive implementation. Klipper file-output mode is not used for end-to-end claims.

```sh
cd ~/Projects/bd-pE-Klipper-Integration
scripts/fetch-upstreams.sh
uv venv --python 3.14 .venv
uv pip install -r requirements-dev.txt -r upstream/moonraker/pyproject.toml
export PLAYWRIGHT_BROWSERS_PATH="$PWD/build/browsers"
.venv/bin/python -m playwright install chromium
scripts/build-firmware.sh
scripts/build-virtual.sh
.venv/bin/python -m virtual.printer "$(mktemp -d "$PWD/build/virtual.XXXXXX")"
```

Open printed URLs for **simulation only** (`/bdpressure/`, `/kapat/`). Ctrl-C cleans up child processes. Loopback ports, PTYs, configuration, Moonraker database, captures and logs are isolated under the disposable path. Real parts: Klippy, native load cell/collector, Moonraker, compiled portable firmware parser/stream code, upstream KAPAT and built UI. Simulated parts: ADC, clock and UART pacing, register-side hardware effects, motion scheduling, hotend temperature, and force from a simple first-order model. No physical motion generator, Z probe, thermistor hardware or CoreXY kinematics are simulated.

```sh
# Full project suite (including live/browser tests and one documented xfail)
.venv/bin/python -m pytest -q -rx tests
# Upstream unit tests
(cd upstream/bd_pressure && ../../.venv/bin/python -m unittest discover -s tests)
.venv/bin/python -m pytest -q upstream/KAPAT/tests
# Optional, native sanitizers / coverage-guided fuzzing
mkdir -p build/corpus
build/native/fuzz-stream build/corpus -seed=413 -max_len=512 -max_total_time=35
# Optional desktop soak (UART-paced, using the C-backed sensor)
.venv/bin/python scripts/soak.py --rate 400 --seconds 180
PYTHON=.venv/bin/python scripts/package-release.sh
```

Launches no persistent service. Chromium tests save PNGs to `build/screenshots/`. `requirements-dev.txt` is pinned to tested versions; build dependencies can vary by distro. The toolchain version used for the shipped images is in `release/firmware/TOOLCHAIN.txt`.

## Physical install (manual, on printer host)

Read [commissioning](COMMISSIONING.md) first. Never install/restart during a print. Keep original backup, firmware, and live config untouched until each gating step passes. New binaries and web assets are in the local release archive. If unpacked archive has no upstream checkouts, fetch them at pinned revisions. Host requires Python 3.10+ for KAPAT, pyserial and NumPy **in Klipper's environment**. Check interpreter path against the real service. The standalone capture tool uses Python 3 with pyserial and NumPy. Node.js is not required on printer.

```sh
# Run as the user owning the Klipper checkout; adjust paths for your system.
cd ~/bd-pE-Klipper-Integration
scripts/fetch-upstreams.sh
(cd release/firmware && sha256sum -c SHA256SUMS)
~/klippy-env/bin/python -c 'import serial, numpy; print(serial.VERSION, numpy.__version__)'
python3 scripts/install.py install --dry-run \
  --klipper-dir "$HOME/klipper" --web-dir "$HOME/bdpe-web"
# Only after manually stopping your Klipper service and backing up config:
python3 scripts/install.py install \
  --klipper-dir "$HOME/klipper" --web-dir "$HOME/bdpe-web"
```

Preflight compares `load_cell.py` byte for byte with the supported pinned interface. It refuses unknown existing extras/unmanaged web files; do not force-replace custom modules. Existing exact-match driver symlinks are backed up as links, not overwritten at their targets. `~/.…` is not used: installer backup manifest is `<klipper-dir>/.bdpe-integration.json`; keep it. Repeat install with same options is idempotent. Version updates are manual: backup, uninstall, fetch new pin in a clean workspace, stage, verify, reinstall. No Moonraker update-manager entry that might auto-change a Klipper core file.

1. For the hardware phase, flash and test in the order in [commissioning](COMMISSIONING.md). Firmware flash is **not** part of installer.
2. Merge [`examples/bdpressure-load-cell.cfg`](../examples/bdpressure-load-cell.cfg) into existing config **by hand**. Keep existing `bdpressure` name, working `thrhold`, physical `[probe]`, load check and guard settings. Start with **400 SPS**. `sample_rate: 600` negotiates 115200 only at startup/resume; validate separately before relying on it. Do not set `[bdpressure ...] baud` to 115200. Do not add `[load_cell_probe]`.
3. Serve the two directories under `~/bdpe-web` beside Fluidd, via your existing web server. See [`examples/nginx-bdpressure.conf`](../examples/nginx-bdpressure.conf). Adapt absolute paths/permissions, only add missing routes, test server config before an approved reload. Moonraker's same-origin `/printer/`, `/server/`, `/access/`, `/websocket` and `/klippysocket` routes must remain authenticated/restricted. Keep Moonraker off the public internet; do not bypass IP/authorization checks to make KAPAT connect. The diagnostics app can request a one-shot token using an API key entered for the tab; use TLS if transporting credentials over a network. Pinned KAPAT UI expects an already authorized/trusted connection; use KAPAT G-code through your existing authenticated client if that UI cannot authenticate. `/klippysocket` is the native Klippy bridge, not a new service.
4. `/bdpressure/` monitors and exports CSV; `/kapat/` retains the bundled PA interface. Pinned Fluidd `extensions` handles Moonraker agents, not plugin route/card registration. Existing Fluidd root and navigation remain unchanged; bookmark the new path. No Fluidd fork or forced UI replacement. KAPAT keeps its upstream retention of five recent raw captures; export/archive anything you need to retain.

### Offline sensor CLI

Run only with Klipper stopped and while port is not shared with another process; no motor/temperature actions.

```sh
PORT=/dev/serial/by-path/REPLACE_WITH_SENSOR_PATH
python3 scripts/bdpressure.py --port "$PORT" diagnostics
python3 scripts/bdpressure.py --port "$PORT" record --seconds 10 --sample-rate 400 --output bench.npz
python3 scripts/bdpressure.py --port "$PORT" record --seconds 3 --output bench.csv
```

Diagnostics supports baseline register-only firmware; recording requires new firmware. NPZ includes spectrum and metrics JSON where valid. `record` returns 2 and marks export degraded on capture faults (no PSD for degraded data), 1 if capture could not start. Timestamp is sensor acquisition translated to Python host monotonic seconds, not wall time. Use web CSV for native print time and force. Don't treat an open CSV containing gaps as suitable for calibration.

## Rollback

Stop printer work and manually stop its Klipper instance. First revert added config sections and web server locations from your backups. Run:

```sh
cd ~/bd-pE-Klipper-Integration  # location of extracted project on printer host
python3 scripts/install.py rollback --dry-run --klipper-dir "$HOME/klipper"
python3 scripts/install.py rollback --klipper-dir "$HOME/klipper"
```

`uninstall` is equivalent to `rollback`. State records exact original bytes, mode or symlink target. Changed-after-install files are refused; back up/reconcile edits first. User captures/configs are not deleted; only managed files are restored/removed. Restoring software does not restore hardware firmware. Follow bootloader recovery in [commissioning](COMMISSIONING.md), then verify the known-good sensor/driver and physical probe at no motion before supervised test.
