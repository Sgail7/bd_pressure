# Install on the Raspberry Pi

Use the updated `bdpressureE-1.1.0-local.tar.gz`. It contains prebuilt Klipper modules, both web apps, the firmware, and `scripts/install-printer.sh`. **No build tools, Node.js, upstream clones, or Git access are needed on the Pi.** The script does not install Python dependencies, flash the sensor, edit any configuration, or stop/start services. You do those steps explicitly at the checkpoints below.

Start with **400 SPS / 38400 baud**. Keep the physical Z trigger, current wiring, known-good Z offset, and existing threshold. Do not commission during a print. Read the [hardware safety checklist](COMMISSIONING.md) before touching wires, firmware, or the printer.

## 1. Transfer the bundle — run on your computer

Find the Pi’s LAN hostname/IP (e.g. from your router or Fluidd’s address bar) and the SSH username you normally use. SSH must already be enabled. Swap `pi@192.168.1.50` below for yours; verify the SSH host key if prompted. Don’t open SSH or Moonraker to the public internet for this.

```sh
cd ~/Projects/bd-pE-Klipper-Integration
(cd release && sha256sum -c SHA256SUMS)
PI=pi@192.168.1.50                  # replace with your Pi's SSH username and address
ssh "$PI" 'mkdir -p "$HOME/bdpe-transfer"'
scp release/bdpressureE-1.1.0-local.tar.gz release/SHA256SUMS "$PI:bdpe-transfer/"
ssh "$PI"
```

If you prefer a graphical SFTP client, transfer the same two files to `bdpe-transfer/` under your Pi home directory, then open an SSH terminal. Use the release archive, not individual HEX or Python files. An older 1.1.0 archive without `scripts/install-printer.sh` needs to be re-copied from this updated release. Firmware itself has not changed in this installer update.

## 2. Verify, unpack, and find your Klipper paths — run on the Pi

```sh
cd "$HOME/bdpe-transfer"
BDPE_DIR=$(mktemp -d "$HOME/bdpe-1.1.0.XXXXXX")
sha256sum -c SHA256SUMS && tar -xzf bdpressureE-1.1.0-local.tar.gz -C "$BDPE_DIR"
cd "$BDPE_DIR"
ls -l scripts/install-printer.sh release/firmware/bdpressureE-usb-1.1.0.hex
```

The archive must say `OK`; if verification or extraction fails, stop and re-transfer both files. Write down `BDPE_DIR` (`pwd`); variables need resetting in a new SSH session. No files were unpacked over your live Klipper or Fluidd installation.

Inspect the actual service and paths; commands below assume standard Pi OS/KIAUH-style paths:

```sh
systemctl show klipper.service -p User -p ExecStart -p FragmentPath
python3 --version
"$HOME/klippy-env/bin/python" --version
ls -ld "$HOME/klipper" "$HOME/klippy-env" "$HOME/printer_data/config"
ls -l /dev/serial/by-path/
```

Use the service name, Klipper checkout, Python interpreter and active config path shown for **your** instance. Multi-printer setups should pass `--klipper-service`, `--klipper-dir`, and `--klipper-python` explicitly. Run the script as the normal owner of the checkout, not with `sudo`. If the Pi uses something other than systemd, see the [manual-service fallback](#manual-service-fallback).

If Nginx cannot read through your home directory, choose a separate web directory now. For a **new** dedicated path only, `sudo mkdir -m 0755 /var/www/bdpe-web && sudo chown "$(id -u):$(id -g)" /var/www/bdpe-web`. Pass `--web-dir /var/www/bdpe-web` at preflight and install. Do not change permissions on your home or on Fluidd's existing directories.

## 3. Read-only preflight — before flashing or editing printer config

Default paths:

```sh
cd "$BDPE_DIR"
./scripts/install-printer.sh preflight
```

Example if paths differ (use the **same flags** for `install`):

```sh
./scripts/install-printer.sh preflight \
  --klipper-dir "$HOME/klipper" \
  --klipper-python "$HOME/klippy-env/bin/python" \
  --klipper-service klipper.service \
  --web-dir "$HOME/bdpe-web"
```

`preflight` is safe while Klipper runs and does not open serial. It checks firmware file hashes, packaged files, Python **3.9 or newer** plus `pyserial`, `numpy`, and `scipy` **in Klipper’s venv**, and whether the pinned `load_cell.py` interface and existing extras match supported bytes. Raspberry Pi OS Bullseye's 3.9.x does not require a Python upgrade. If you see `Python 3.10+ is required.`, verify and re-extract the updated archive into a new directory; that message is from an older installer. **If `load_cell.py` or an existing extra is not recognized, stop before flashing.** Do not force it, delete existing drivers, or switch Klipper versions mid-install. Record `git -C "$HOME/klipper" rev-parse HEAD` and the error for compatibility review.

If preflight reports missing Python packages, use the actual Klipper interpreter from step 2. The following is an explicit manual dependency install; only do it with Klipper stopped after step 4, then repeat preflight **before flashing**:

```sh
"$HOME/klippy-env/bin/python" -m pip install 'pyserial==3.4' numpy scipy
```

Keep your existing pyserial if preflight accepts it; `3.4` is the pin used by the tested Klipper checkout. SciPy is required for KAPAT’s analysis. If pip cannot find a usable NumPy or SciPy wheel for your Pi OS/Python, resolve that first. Don’t install into the system interpreter, replace the system Python, or upgrade unrelated Klipper packages to bypass a preflight error.

## 4. Save known-good state, then stop Klipper manually

Finish or cancel all printer work safely. With the stable setup, record the working serial path, probe and load-check behavior, `thrhold`, Z offset, and your known-good PA. Copy your active config and note the existing Klipper revision. If config uses includes or symlinks outside its directory, back up the referenced files too. Adjust `CONFIG_DIR` for your instance:

```sh
CONFIG_DIR="$HOME/printer_data/config"
BACKUP=$(mktemp -d "$HOME/bdpe-install-backup.XXXXXX")
cp -a "$CONFIG_DIR" "$BACKUP/config"
git -C "$HOME/klipper" rev-parse HEAD > "$BACKUP/klipper-revision.txt"
printf 'Keep this backup: %s\n' "$BACKUP"
# Only after the printer is idle and safe:
sudo systemctl stop klipper.service
systemctl is-active klipper.service   # expect inactive; exit status is nonzero when inactive
```

Leave Moonraker/Fluidd alone for now. The script refuses install or rollback unless the chosen Klipper service is **inactive**. Check that you selected the service actually using this checkout and tty; stop other tools that access the sensor. Clone-based/source installs still use the lower-level installer and do not provide this service check by default.

## 5. Back up and commission the sensor — no motion

Follow [commissioning stages 1–5 and the manual STM32 bootloader procedure](COMMISSIONING.md#manual-stm32c011-bootloader-commands). Substitute `cd "$BDPE_DIR"` for the project directory there. This is separate from `install-printer.sh`.

1. Power off before disconnecting the sensor’s physical Z/GND harness. With the harness detached and sensor USB unplugged, hold the sensor’s BOOT button, plug USB into the Pi, then release BOOT. Identify the correct tty, set `PORT` to its actual `/dev/serial/by-path/…` path, and confirm chip ID **0x0443 / STM32C011** with `stm32flash -b 115200 "$PORT"`. CH340 device names can change on replug; `/dev/serial/by-path/…` is tied to the USB port. If `stm32flash` is missing, install it manually (`sudo apt install stm32flash` on Pi OS). If that version cannot identify 0x0443, obtain a current version before attempting any write; do not guess the chip.
2. Back up your actual sensor flash twice (32,768 bytes each), compare and save a copy off the Pi. From a second terminal on your computer, `scp "$PI:bdpe-backups/ACTUAL_SENSOR_BACKUP.bin" /path/to/your/backup-directory/` (replace both paths). Compare the local `sha256sum` to the Pi’s recorded hash. **No verified backup, no flash.** Do not write option bytes or change readout protection.
3. Verify and flash `release/firmware/bdpressureE-usb-1.1.0.hex` using a `stm32flash` build that recognizes the device, with write verification on. Preserve the original flash backup. If already running 1.1.0, don't flash it again just for this installer update.
4. Run read-only diagnostics and a short acquisition with Klipper stopped and the Z harness still disconnected. Use the Klipper venv for pyserial/NumPy, and your sensor’s actual serial path:

   ```sh
   cd "$BDPE_DIR"
   PORT=/dev/serial/by-path/REPLACE_WITH_SENSOR_PATH
   "$HOME/klippy-env/bin/python" scripts/bdpressure.py --port "$PORT" diagnostics
   "$HOME/klippy-env/bin/python" scripts/bdpressure.py --port "$PORT" record \
     --sample-rate 400 --seconds 10 --output "$BACKUP/bench-400.csv"
   ```

   Expect build `bdp-usb-1.1.0`, protocol 1, UART 38400, ADC registers `0e b4 10 00`, gain 128, and usable signed counts without rails, recurring loss or rising errors. Without a stable stream or legacy readings, stop; do not try homing. This bench tool must never share the port with Klipper.

## 6. Install files, test the existing physical probe, then enable the load cell

While Klipper is stopped:

```sh
cd "$BDPE_DIR"
./scripts/install-printer.sh install
```

Use the same custom flags as at preflight. Optional `--no-web` installs Klipper extras only; `--no-kapat-web` stages `/bdpressure/` only. Files are backed up under `<klipper-dir>/.bdpe-integration.json`; **keep this manifest**. Re-running with the same settings is safe. An already-installed rollback manifest must be reconciled with the existing deployment; do not delete it to force an update.

1. Edit the **existing** `[bdpressure NAME]` section only if needed to match the working baseline: `port: usb`, correct `serial:`, `usb_protocol: 1`, `baud: 38400`. **Do not change your known-good `thrhold`, probe pin, offsets, or guard/load-check settings.** Do not duplicate the sensor section. Power off and restore original Z/GND wiring before starting Klipper.
2. Start Klipper manually (`sudo systemctl start klipper.service`). **Before adding `[load_cell]`**, verify probe behavior with no axis motion as described in [commissioning stages 6–7](COMMISSIONING.md). With guard unarmed and no active load check, `BDP_USB_INIT`, `BDP_USB_QUERY`, `BDP_CHECK_QUERY` (if configured), and `QUERY_PROBE` are useful. On a cold, stationary nozzle, gently apply/release force as directed by the checklist. Stop if trigger/release or baseline deviates. If something fails, do not enable streaming or home to test it.
3. Add the following to the live config once those checks pass. If it already contains `[load_cell]` or `[kapat]`, do not create a duplicate or replace an unrelated sensor; review the existing config first. Example also in [`examples/bdpressure-load-cell.cfg`](../examples/bdpressure-load-cell.cfg).

   ```ini
   [load_cell]
   sensor_type: bdpressure_usb
   sample_rate: 400

   [kapat]
   apply: false
   ```

4. Restart Klipper manually only after confirming it is idle. Confirm `LOAD_CELL_READ` reports live counts (uncalibrated until you calibrate), and repeat the no-motion probe check with streaming enabled. Follow [commissioning stages 8–15](COMMISSIONING.md) for supervised probing, load-check and guard verification, native tare/calibration, polarity, safe in-air excitation, and the first **`APPLY=0`** sweep. Never relax probe clearances or guard settings to make a sweep work. Leave the optional 600 SPS setting for later validation; the `[bdpressure NAME]` boot baud stays **38400**. If Klipper fails to start, read `journalctl -u klipper.service -n 100 --no-pager` and your Klippy log before retrying; do not test failures by moving the printer.

## 7. Optional: serve web apps beside Fluidd

Installer stages static files in `$HOME/bdpe-web/{bdpressure,kapat}` by default. It does **not** edit Nginx or replace Fluidd. On the Pi, inspect your installed server (`sudo nginx -T` for Nginx). Use [`examples/nginx-bdpressure.conf`](../examples/nginx-bdpressure.conf) **inside the existing Fluidd `server {}` block**, substituting the installed absolute paths. Preserve existing Moonraker routes/authentication; add `/klippysocket` only if missing. Do not add a duplicate route or create a public port. If the home directory is not traversable by Nginx, choose a dedicated readable `--web-dir` under `/var/www` instead of weakening home-directory permissions. Use that directory consistently at preflight/install; changing it on an existing install requires rollback and a new install.

Back up the site file before editing. Validate before manually reloading:

```sh
sudo nginx -t && sudo systemctl reload nginx
```

Open `http://YOUR-PI/bdpressure/` and `http://YOUR-PI/kapat/` (or the HTTPS origin you already use for Fluidd). Expect fresh counts, sample rate near 400 SPS, and a healthy clock after warm-up. A 404 typically means wrong alias path, access permissions, or a duplicate/missing server block. WebSocket/auth failures: verify same-origin `/klippysocket` upgrade forwarding and Moonraker permissions. Do not bypass authentication. Use KAPAT G-code in your existing authenticated client if the pinned KAPAT frontend cannot authenticate. If you change nothing in the web server, CLI/native Klipper features still work.

## 8. Rollback or later update

Idle and stop Klipper manually. Revert your added config sections and any web server changes from your backup; preserve unrelated edits and captures. From the extracted release:

```sh
cd "$BDPE_DIR"
./scripts/install-printer.sh rollback
# Or pass the same custom --klipper-dir and --klipper-service used for install.
```

The script restores original files/symlinks and refuses to overwrite modified-after-install files. Reverting software does not restore sensor flash. If needed, use your verified original sensor backup and the [ROM bootloader rollback procedure](COMMISSIONING.md#manual-stm32c011-bootloader-commands). Confirm the original setup again with no motion before supervised probing. Use rollback, verify your old files, then preflight the next bundle for upgrades; do not extract over the existing installation.

To copy your checks or captures back to your computer (run locally with the **actual Pi path** from step 4):

```sh
scp "$PI:bdpe-install-backup.REPLACE_WITH_SUFFIX/bench-400.csv" .
```

### Manual-service fallback

If your setup does not use systemd, stop the correct Klipper process yourself and verify no process owns the checkout or serial device. The lower-level offline installer has the same file compatibility and rollback checks but does **not** check services. Use `python3 scripts/install.py install --release-payload --dry-run --klipper-dir "$HOME/klipper" --web-dir "$HOME/bdpe-web"`; remove `--dry-run` only when fully stopped. `python3 scripts/install.py rollback --klipper-dir "$HOME/klipper"` restores the recorded pre-install files. Separately verify Python dependencies and firmware checksums as above.
