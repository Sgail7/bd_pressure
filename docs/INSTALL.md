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
# Build local package before testing the extracted offline installer.
PYTHON=.venv/bin/python scripts/package-release.sh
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
```

Launches no persistent service. Chromium tests save PNGs to `build/screenshots/`. `requirements-dev.txt` is pinned to tested versions; build dependencies can vary by distro. The toolchain version used for the shipped images is in `release/firmware/TOOLCHAIN.txt`.

## Physical install (manual, on printer host)

Use the [Raspberry Pi installation guide](PRINTER-INSTALL.md) and `scripts/install-printer.sh`. It covers SSH/SCP, checksum verification, dependency and compatibility preflight, backups, installation, optional web setup, and rollback. Install from the extracted release; no upstream checkout or build is needed on the Pi. The separate [commissioning checklist](COMMISSIONING.md) covers manual flashing and hardware verification.

Pinned Fluidd has no third-party route/card registration. Existing Fluidd root and navigation remain unchanged; bookmark `/bdpressure/` or `/kapat/`. KAPAT keeps its upstream retention of five recent raw captures; export/archive anything you need to retain.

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

See [printer rollback](PRINTER-INSTALL.md#8-rollback-or-later-update). If working on dev fixtures rather than a live service, `python3 scripts/install.py rollback --dry-run --klipper-dir PATH` previews compatibility, and dropping `--dry-run` restores managed files only.
