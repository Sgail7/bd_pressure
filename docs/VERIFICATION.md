# Verification summary — 1.1.0 commissioning candidate

No hardware flash, active printer configuration changes, real motion/heating, service restarts or remote pushes. All recordings/screenshots here use software fixtures. Tested CPython 3.14.10, GNU Arm Embedded GCC 16.2.0/newlib 4.6, desktop Linux. Upstream pins: [`upstream.lock`](../upstream.lock).

| Category | Executed / passed / failed / skipped | Evidence and limits |
|---|---|---|
| Stable `usb-support` build | 1 / 1 / 0 / 0 | Actual STM32C011 linker/build, not test harness. 15,856 B flash / 5,168 B RAM incl. stack. Pinned original HEX also staged. |
| New target build | 1 / 1 / 0 / 0 | Actual STM32C011F6 ELF/HEX/BIN, map, checksums and stack-usage reports in `release/firmware/`. See below. |
| Sgail7 upstream tests | 24 / 24 / 0 / 0 | Parser, UART rings, installer, guard/mock fault handling on original checkout. |
| KAPAT upstream tests | 8 / 8 / 0 / 0 | Original analysis tests, no changes to estimator math. |
| Project protocol/clock/PTY/installer/regression | 16 / 16 / 0 / 0 | C encoder ↔ real Python decoder; randomized partitioning/corruption/sign bytes; affine interval checks with asymmetry/rollover; paced PTY at both bauds; load checks, lease, CRC, queue overflow, saturation, stale, clock jumps, reset/disconnect; diagnostics/NPZ; install/dry-run/reinstall/uninstall and restore exact bytes/modes/symlinks. Extracted Pi bundle also tested without Git/patch and with a stub systemd unit: active-unit refusal, mismatched files, corrupted payload, optional web and rollback. |
| Native legacy differential | included above | 9,200 shared sample/command steps through both revisions' actual C probe, auto-baseline, load-check, register and legacy PA routines. Compared legacy outputs including a nonzero PA result sequence. Both start with handshake gating. Scope excludes actual GPIO/I²C/TIM/watchdog electrical behavior. One intentional legacy log index fix: `set_open()` uses wrapped position when `r_index==0`; Z pin decisions remain unchanged. |
| Sanitizers/libFuzzer | 1 run, 1,927,320 inputs / no findings | 36 s, coverage 320 and 1785 features at completion; seed 413, max 512 bytes, LLVM ASan+UBSan. Actual C parser, encoder, stream state and native UART stubs; not HAL or proof of absence of bugs. |
| Klippy + Moonraker + KAPAT | 2 / 2 / 0 / 0 | Linux MCU, real native collector/webhook and actual patched KAPAT. Native tare, known-load calibration, force conversion, all sweep modes, captures, report-only and explicit apply, saturated/no-signal captures rejected, cancellation/cleanup, guard priority, guard reset shutdown. Firmware transport is actual C hooked to PTY; virtual toolhead scheduling and hotend are lightweight substitutes, not a CoreXY physics model. |
| Playwright Chromium | 1 / 1 / 0 / 0 | Built `/bdpressure/` and `/kapat/`: real waveform and PSD, theme/mobile, capture/export from backend, native tare/abort, KAPAT sweep/cancel/apply, USB disconnect and no console/page errors. [Screenshots](screenshots/). |
| Numerical PA tests | 2 / 1 / 1 expected / 0 | 32 seeded first-order cases × three search modes. Intentionally tracked xfail: stricter half-step P95 under timestamp skew is not met by pinned estimator. See below. |
| Soak 400/600 | 2 × 180 s / 1 clean / 1 flagged / 0 | 72,088 / 108,136 valid samples, no missing/queue losses. 400 run rejected one ADC timing-gap batch; 600 had one gap during warm-up and no in-window fault. Simulator deliberately flags ADC servicing gaps when the desktop thread falls behind; no claim of 30–60 minute or real Pi/ADC soak. |
| Hardware / stock Klipper AVR load-cell test | not run | No real board access; AVR `load_cell.test` requires its AVR dictionary/toolchain. Actual interactive Linux MCU + Klippy coverage above. I²C bus loading, watchdog reset causes, oscillator, CH340 timing, stack high-water and Z probing require hardware checks. |

Command `pytest -q -rx tests`: **20 passed, 1 expected failure** after the Pi installer update. Firmware images were unchanged. Regression and installation tests run only in disposable paths. Build warning report includes baseline signedness/unused-variable and GNU nano/nosys stub warnings; linker warning for RWX flash segment on embedded ELF. Artifacts produce checksum-verifiable builds; paths/compiler/build metadata can change ELF bytes across environments.

## Target memory

| | Baseline | 1.1.0 |
|---|---:|---:|
| Flash (32,768 B) | 15,856 B (48.39%) | 17,552 B (53.56%) |
| SRAM counted by linker (6,144 B; includes reserve) | 5,168 B (84.11%) | 5,464 B (88.93%) |
| Stack reserve | 1,024 B | 1,024 B + 680 B outside linked sections |

`_ebss=0x20001158` and `_estack=0x20001800`, leaving 1,704 B address range after static sections. No heap. Linker asserts 1 KiB minimum. GCC `.su`: main 80 B; parser 96 B + reply 128 B + CRC 16 B (320 B in direct chain); stream service 88 B + encoder 96 B + CRC 16 B + main 80 B (280 B). ISR/HAL and exception stacking add overhead (e.g., I²C ISR 8 B, HAL event dispatch 8 B, slave ISR 32 B, plus callbacks and exception frame); not a measured IRQ-stack watermark. New static ADC queue is 256 B plus counters. Runtime cycle budget and stack watermark still hardware work.

## Clock and PA results

- PTY soak (ground-truth sensor drift +1250 ppm, before the final more conservative minimum UART serialization bound; [run data](evidence/)): 400 Hz clock RMS **0.146 ms**, P95 absolute **0.285 ms**, worst **0.698 ms**; 600 Hz RMS **0.090 ms**, P95 **0.180 ms**, worst **0.431 ms**. Bias +0.095/−0.009 ms. Latest delivered sample P95 age 29.9/9.5 ms including UART and batches. Desktop simulator + host transport CPU ~4–4.4% of one core; peak capture queue 16 samples. These measure the mock clock, not ADS1220 or real absolute alignment.
- End-to-end reference PA `0.040 s`: one clean run grid composite `0.0343 s` (integral fit `0.0421 s`), midpoint bisection `0.0423 s`, secant `0.0418 s`. End-to-end acceptance checks grid composite within 0.012 s, midpoint/secant and integral within 0.004 s. Different fits are intentionally not conflated.
- Held-out 32-case numeric first-order model varies τ, gain, noise, ripple, drift, sample rate/phase, quantization, timestamp skew. Unmodified integral-area fitter: bias **+0.00154 s**, RMS **0.00201 s**, P95 abs **0.00374 s**, max abs **0.00424 s** across modes. This meets one 0.005 s search step, not a stricter half-step P95. Bias can arise from sub-sample transition alignment and window discretization; no estimator retuning or claim of practical PA accuracy made. Real captures must be compared to conventional print calibration.

## Python 3.9 Pi installer follow-up

The original launcher required Python 3.10 unnecessarily. The pinned KAPAT uses postponed annotations and avoids `dataclass(slots=True)`. Updated preflight accepts 3.9 and checks the actual SciPy signal imports, NumPy, and pyserial in Klipper's interpreter. On desktop CPython 3.9.25 with pyserial 3.4, NumPy 2.0.2, and SciPy 1.13.1: extracted-bundle install/rollback tests and all eight upstream KAPAT tests passed. Real Klippy running under that interpreter, native load cell and synthetic reference `K=0.040 s` completed a report-only secant sweep at `K=0.04129 s`. This is not a hardware or Raspberry Pi OS wheel test.

## Release boundaries

- No physical serial/firmware validation, 230400 support, 660 SPS setting, native load-cell probe, Fluidd fork/cards, independent control-loop use, or frontend NPZ acquisition. Existing KAPAT raw captures are NPZ; standalone CLI exports CSV/NPZ. Forced extra UI/history or complex multi-point calibration not needed for core release.
- KAPAT uses upstream motion/heating sequence when explicitly requested. Cancellation checks stop scheduling further steps, restore modal state/PA/accel, but cannot instantly abort already queued motion or a heater wait; use normal physical emergency procedures. A guard-protected run is never resumed automatically after reset.
- Stable baseline vs modified probing equivalence has native differential evidence, **not** measured trigger latency on an STM32/real Z motion. Follow [commissioning](COMMISSIONING.md) and stop on deviations.
