# Architecture and wire protocol

## Decision

Keep the pinned [`usb-support`](https://github.com/Sgail7/bd_pressure/tree/usb-support) application. The reviewed Klipper tree has no STM32C011/STM32C0 target. Existing physical Z output, ADC operating modes, I²C banking, load check and watchdog stay on the sensor. Implement telemetry parallel to the existing ADC path, not a Klipper MCU or host endstop. Linux host telemetry is not real-time protection.

`ADS1220 → ADC/DRDY → STM32 USART1 → CH340E → single Python Transport → BDPressureADC → Klipper LoadCell → KAPAT + webhooks`. Klipper's native `sensor_type` table is hardcoded at the pinned revision; [`load-cell.patch`](../klipper/load-cell.patch) adds two lines. No `load_cell_probe` changes. `USBRegisterBus` handles register operations and data reads through the same `Transport`, one outstanding ASCII request, no write retries. Linux pyserial `exclusive=True` uses cooperative advisory locking (other patched drivers and this CLI honor it; uncooperative serial software must stay off the port).

## ADC and modes

- ADS1220 returns MSB first, signed two's complement. `a<<16 | b<<8 | c` uses unsigned bytes, then sign extension to `[-8388608, 8388607]`. Stream counts are native ADC polarity, independent of legacy inversion. Legacy threshold and scaled raw path remain `signed_legacy / 1000 + 6000` with C truncation. 24-bit nominal code width is not ENOB.
- TI ADS1220 datasheet [SBAS501](https://www.ti.com/lit/ds/symlink/ads1220.pdf), register 1 (DR and MODE): turbo not duty-cycle, continuous conversion. Startup `D4` is 2000 SPS, steady probe `B4` is 1200 SPS, legacy PA `34` is 90 SPS. Other valid turbo rates include 180, 350, 660 SPS; moving the ADC there would change probe/PA behavior. First release uses synchronous integer decimation of **existing** 1200 SPS by 3 or 2. No averaging/interpolation in the driver, so decimated data can alias; diagnostics spectra are not calibrated frequency-response measurements.
- Commanded register bytes are `0e {d4,b4,34} 10 00`. `0e` selects AIN0–AIN1, PGA enabled, gain 128; some baseline C macro names are misleading relative to actual bit polarity. Reported settings are commanded bytes, not a hardware readback.
- Streaming never sets an ADC mode, threshold, baseline or force limit. Firmware emits only in steady probe mode, not during legacy PA or legacy ASCII raw mode. Mode mismatch invalidates capture. Probe/load check continue under telemetry. Before upstream `BDP_GUARD_ARM`, host stops telemetry and its own background queries; guard uses the register bus with no competing stream writes. Disarm/timeout allows streaming to reacquire; pause never disarms protection. Software rejects KAPAT during an active guard or load check, and legacy PA/load-check starts that conflict with an armed guard. Legacy application USB mode is restored after reboot or expiry of the high-baud lease.

## ASCII request/reply (unchanged legacy protocol)

Request `@IIII[OP]AALL[hex_data]*CCCC;`; reply `@IIIISSLLQQQQQQQQTTTTTTTT[hex_data]*CCCC\n`. Uppercase ASCII hex; `I` request ID, `SS` status, `Q` legacy 32-bit ADC sequence, `T` legacy HAL milliseconds. CRC16-CCITT-FALSE (poly `0x1021`, start `0xffff`, no final xor; `123456789` → `29b1`), over bytes between `@` and `*`. `V` handshake required after every sensor reset. After invalid/missing write ACK, outcome unknown: inspect status, do not replay. Existing registers **0–107** keep all addresses/units. Register 88's build string and `V` return `bdp-usb-1.1.0`. See pinned `USB_PROTOCOL.md` for registers/status/legacy commands.

New operations have length `00`, no hex data in requests:

| Op | Address | Reply payload / effect |
|---|---:|---|
| `D` | `00` | 32-byte diagnostics (below); status 1 on old baseline |
| `T` | `00` | LE `uint32` microsecond clock at parsing completion; host synchronization |
| `S` | `00` / `01` / `02` | Stop / start 400 / start 600 SPS; empty ACK; 600 requires fast baud |
| `B` | `00` / `01` | 38400 / 115200. Requires stopped stream and empty TX queue. ACK at old speed, switch after TX complete, host waits 40 ms then `V` at new speed. No stored setting. |

`B` and `S` return status 3 when busy/conflicting. Successful framed requests renew a **four-second lease**: expired stream stops; fast UART returns to 38400 after current transmission. Reset boots at 38400. Firmware accepts legacy unframed commands only at default baud; use original tools there. Do not probe a running Klipper port. UART throughput at 38400 8N1 is 3840 B/s; eight samples/frame occupy 56 B → 2800 B/s at 400, 4200 B/s at 600. 115200 leaves more margin. 230400 is unnecessary for these rates and was not enabled/qualified.

`D` packed LE as `<8BHHIIIIi`: protocol version (1), requested stream code, baud code, state bits (0 physical probe output, 1 load check active, 2 legacy PA, 3 legacy raw), four ADC registers, nominal ADC SPS (u16), configured stream SPS or 0 inactive (u16), uint32 cumulative rail observations, queue/encoding drops, ADC interval anomalies, last acquisition tick in µs, last signed ADC count (i32). Counters wrap; UART errors/TX drops remain in legacy registers 104–107. Stream flags include saturation and timing anomalies from non-decimated ADC conversions. Rate detection cannot prove no conversions were missed on hardware.

## Binary sample frames (device → host)

Wire `00 COBS(payload) 00`; naked ASCII logs occur **between** frames only. Payload:

| Offset | Type | Field |
|---:|---|---|
| 0 | u8 | `0x11`: sample type 1, version 1 |
| 1 | u8 | Sample count 1–8; release firmware emits 8 |
| 2 | u8 | `1` ADC interval anomaly, `2` rail observation, `4` stream resumed from mode conflict |
| 3 | u32 LE | First selected-sample sequence number |
| 7 | u32 LE | First acquisition tick, nominal 1 µs units |
| 11 | repeating | Signed 24-bit LE raw count; u16 LE tick delta from previous sample (first delta 0) |
| 11 + 5×n | u16 LE | CRC16 over preceding decoded bytes |

Binary payload length `13+5n`, max wire length 56. No binary commands accepted. 32 selected samples in a fixed ring. Drop oldest eight at overflow without blocking; sequence counts selected samples even when dropped. Byte-stuffed frame starts only with TX ring empty, leaving room for a full command reply. RX IRQ does not parse; main polls at most 24 bytes after probe/load processing. Firmware buffers are static. Fragmentation is ordinary; corruption invalidates CRC and decoder re-synchronizes at delimiters. Gaps, duplicates, order, rollover and freshness are checked host-side. Sample tick wraps ~71.6 min; stream seq wraps ~83–124 days, not the legacy ADC sample counter. Discontinuities and reset invalidate active collections; Klipper explicitly restarts to recover after a transport/session failure (no automatic handshake under guard).

## Timing and quality

TIM3 runs at nominal 1 MHz, 16-bit counter with overflow extension. Timestamp is taken when PA3 DRDY is **observed low**, before SPI transfer and legacy scaling. It is not an exact ADC aperture or a phase-locked hardware IRQ edge. Host uses interval bounds from two-way `T`: earliest after request UART serialization, latest before reply UART serialization. Remaining USB/OS delay can be asymmetric. A 32-observation moving fit yields feasible slope bounds, interval intersection and drift; high-RTT/stale/contradictory observations do not yield apparently good timestamps. Slewing fit changes preserves order and counts corrections toward uncertainty. Then Klipper's `mcu.estimated_print_time()` maps Klippy `CLOCK_MONOTONIC_RAW` to main MCU print time. Packet arrival is never assigned to all samples.

`clock_error_ms` bounds the host fit under an affine sensor clock plus conservative UART assumptions and a small software observation margin. It **does not** include ADS1220 conversion/filter phase lag, GPIO poll worst case, USB bridge specifics not modeled, or mainboard clock-fit error. Absolute timing needs hardware validation. Acquisition publishes only valid timestamp batches; error/overflow counters propagate to native collectors. KAPAT rejects counter changes, invalid coverage, non-monotonic timestamps, ADC rails, tare changes and low robust SNR. It does not retune the existing PA algorithms. Quality snapshot includes integral bracket, SNR and last clock uncertainty; it is not a statistical confidence interval. Grid composite and integral/lag estimates can disagree: compare them and verify with a conventional PA print before applying.
