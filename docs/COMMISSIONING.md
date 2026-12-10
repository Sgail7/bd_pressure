# Hardware commissioning — stop at first failed checkpoint

**Nothing in this project has been flashed or tested on physical hardware.** This is a supervised procedure for the printer owner, not an installer script. Do not use ADC telemetry or the host guard as a safety interlock. Physical Z trigger and original clearances remain mandatory. Keep an emergency stop accessible; power off before moving connectors. Do not test a suspected bad probe by homing.

| Stage | Action and pass condition |
|---|---|
| 1. Baseline | On stable firmware, with printer idle and nozzle clear, record your existing firmware build/diagnostics, serial path, probe output, threshold and probe repeatability (e.g. existing trusted `PROBE_ACCURACY` procedure). Save Klipper/Moonraker/Fluidd config, old extras, and Klipper SHA. Record prior known-good PA and load-check/guard behavior. |
| 2. Back up flash | Stop Klipper manually. Power off printer and unplug sensor Z/GND harness per baseline guide to avoid backfeed. Use BOOT while powering sensor over USB. Confirm ROM bootloader chip ID `0x0443` (STM32C011), actual bdpressureE board, and correct `/dev/serial/by-path/…`. Read all 32768 flash bytes twice, compare, hash, keep an off-device copy. **No backup, no flash.** Do not change option bytes/readout protection. |
| 3. Verify and flash | `sha256sum -c SHA256SUMS` must pass inside `release/firmware` as shown below. Use `bdpressureE-usb-1.1.0.hex` only, not a G-board HEX or the pinned 1.0.0 backup. Require STM32Flash write **and verify** success. Replug USB without BOOT; leave Z harness unplugged initially. |
| 4. No-motion USB | Run standalone `diagnostics` with Klipper stopped. Expect `bdp-usb-1.1.0`, protocol 1, baud 38400, stable advancing sample counters, `0e b4 10 00`, nominal ADC 1200 SPS, gain 128. Cold unloaded counts must be stable relative to gentle safely applied test load, not stuck near ±8.4M. Legacy scaled readings/threshold must look like baseline. Check UART/reset counters; unexplained boot loops, growing errors or failed ACKs: stop. |
| 5. Raw stream & polarity | Record ≥10 s at 400 SPS unloaded; verify calibrated local clock quality, ~400 SPS within nominal oscillator tolerance, no recurring missing/corrupt packets, no saturation, useful resolution below 1000 counts. Repeat with controlled load in same direction as extrusion. Record whether counts increase or decrease and choose native `sensor_orientation` and independent KAPAT `counts_polarity` accordingly. If trying 600 SPS, measure separately and confirm recovery to 38400 after closing/failure. Do not change ADC registers to chase rates. |
| 6. Software & wiring | Follow [install](INSTALL.md) while Klipper stopped. Power off/unplug USB; restore original Z/GND wiring exactly, then power back up. Start Klipper manually. With guard unarmed and no load check, `BDP_USB_INIT`, `BDP_USB_QUERY`, `BDP_CHECK_QUERY` must succeed. No competing serial tools. |
| 7. No-motion physical Z | `QUERY_PROBE` with nozzle unloaded and cold must read open. Gently load in intended trigger direction with axis stationary, then release: trigger and release must be repeatable and must match old behavior. Verify with stream off first (omit `[load_cell]` for that stage), then on. If incorrect, **do not home**. |
| 8. Supervised conservative probing | With generous physical clearance, verified stop access and your baseline safe test procedure, use conservative Z speeds. Check first trigger at safe clearance, then repeat original repeatability tests. Compare trigger repeatability, misses, offsets, and range/threshold behavior on/off. Any degradation beyond baseline tolerance: stop and roll back. Do not reduce clearances due to telemetry. |
| 9. Legacy modes and load check | Follow known working `usb-support` procedure, not new movement macros. Legacy PA should enter its existing 90 SPS mode, pause telemetry, return to probe mode and enable healthy samples after mode restoration. Check `BDP_CHECK_START/STOP/QUERY` using a safe controlled force/no-motion test; compare detection, peak, duration and reset to baseline. Avoid concurrent PA/guard/load checks. |
| 10. Guard | With clear nozzle, stopped axes, and your existing guard config, arm **log** mode first; confirm sampling, response and pause indication. In an explicitly supervised no-motion fixture, confirm stop-mode action on controlled trigger or disconnected USB, and no automatic re-arm/continuation after fault. Confirm normal disarm allows stream to resync. Never intentionally collide with bed. If expected shutdown does not occur, stop and roll back. |
| 11. Timing | Use `/bdpressure/#diagnostics` at idle and under realistic CPU/network load. After warm-up, expect healthy sample times, configured SPS, no growing error counters, low drift relative to initial calibration, and clock uncertainty within configured limit (default 8 ms). If marginal, compare 600 SPS after proving recovery, and investigate USB power/cabling/host load. Independent absolute timing need not match model bounds; compare controlled step timings, and use external timing instrumentation if available. ADS1220 filter delay is not corrected. |
| 12. Native scale | With toolhead parked/cold and mechanically supported, remove load, `LOAD_CELL_TARE` and check near zero. Use `LOAD_CELL_CALIBRATE`, then `TARE`, settle a known safe load, `CALIBRATE GRAMS=...`, review magnitude and sign, `ACCEPT` or `ABORT`. Compare a second known load; avoid exceeding safe mechanical force just to pass Klipper's ≥1% full-scale delta criterion. Save only after verifying (`SAVE_CONFIG` is manual and restarts Klipper). Native grams are gram-force equivalent; 1 g ≈ 0.00980665 N. |
| 13. UI & force | Verify actual ADC counts, relative counts and calibrated force in `/bdpressure/`; recording/export preserves full delivered rates. Cold no-load noise/PSD are baseline references, not ENOB proof. Check `/kapat/` detects `load_cell`; use authenticated G-code if old bundle cannot authenticate. |
| 14. In-air excitation | **Only with explicit operator approval**, safely park in air and use supervised conservative flow and acceleration within hardware/firmware limits. Confirm extrusion produces consistent polarity and adequate signal without rails, timing faults or unintended motion. Do not override guard or temperature/flow/cross-section limits to make a test run. |
| 15. Report-only PA | No print running/paused. Confirm correct profile/filament, verified clearance, extrusion temperature, allowable wobble and flow bounds. Use KAPAT with `APPLY=0` and small validated range; preserve original PA setting. Review data quality, check response plots, bracket result, compare grid/phase/integral estimates and a conventional printed PA test. Invalid/edge/ambiguous result: do not apply. Use explicit `KAPAT_APPLY` only after review; do not rely on model accuracy. |

## Manual STM32C011 bootloader commands

Adapt actual paths. Use a current `stm32flash` recognizing 0x0443 as described in pinned `upstream/bd_pressure/USB_INSTALL.txt`. Protect known-good backups; do not write over them. Commands below are for an **unpowered printer with detached probe harness**, and sensor in ROM bootloader over USB as in stage 2.

```sh
PORT=/dev/serial/by-path/REPLACE_WITH_SENSOR_PATH
cd ~/bd-pE-Klipper-Integration
(cd release/firmware && sha256sum -c SHA256SUMS)
stm32flash -b 115200 "$PORT"   # STOP unless 0x0443 / STM32C011xx verified
mkdir -p "$HOME/bdpe-backups"
BACKUP="$HOME/bdpe-backups/sensor-$(date +%Y%m%d-%H%M%S).bin"
test ! -e "$BACKUP" && test ! -e "$BACKUP.second"
stm32flash -b 115200 -r "$BACKUP" -S 0x08000000:32768 "$PORT"
stm32flash -b 115200 -r "$BACKUP.second" -S 0x08000000:32768 "$PORT"
test "$(stat -c %s "$BACKUP")" = 32768 && cmp "$BACKUP" "$BACKUP.second"
sha256sum "$BACKUP"          # record and copy backup off-device
```

If either read failed, sizes differ, or `cmp` fails, **do not proceed**. After manually reviewing all checks above, the separate write command is:

```sh
stm32flash -b 115200 -w release/firmware/bdpressureE-usb-1.1.0.hex -v "$PORT"
```

Bootloader baud is independent of application UART baud. For rollback, go back into ROM BOOT with harness disconnected and correct ID verified, use verified full backup in place of HEX with `-S 0x08000000:32768 -v`, replug without BOOT and verify stable firmware. Restore host files and configuration with [software rollback](INSTALL.md#rollback). If no response from ROM bootloader or backup verification fails, **stop**; do not modify protection/option bytes or keep trying unknown images. The upstream shipped stable HEX is included as a separately identifiable fallback, not a substitute for backing up your actual device.

## Troubleshooting

- **Port busy:** expected while Klipper owns it. Do not remove locks; stop the owner deliberately if doing CLI bench work. Check by-path, permissions (`dialout`/`uucp` as appropriate), USB cables and power.
- **Timeout after using 115200 / firmware reset:** leave port quiet ≥4.2 s, restart using boot baud 38400. Do not automatically replay writes or re-arm guard. Inspect reset cause and physical probe before resuming.
- **Rails/no force signal:** inspect sensor mounting and wiring without changing pinout. Do not assume `counts_per_gram` or tare calibration can fix saturation. Keep physical Z behavior at known-good until diagnosis.
- **`healthy: false` / quality errors:** check operating mode, guard state, KAPAT logs and actual sample loss. Avoid big unsolicited register queries during capture, check host load, and verify synchronization in bench mode. Do not increase uncertainty limits simply to obtain a plausible PA estimate.
- **Unknown Klipper interface or web authorization error:** stop and follow preflight, do not force patches or enable anonymous/public Moonraker access. `/klippysocket` needs WebSocket upgrade via existing proxy; ensure correct same-origin route.
