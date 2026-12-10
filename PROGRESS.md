# Progress

- Pinned all six upstreams in `upstream.lock`; `stable-usb-baseline` points to Sgail7 `24a4aab467b96f1ae917b0ca098e555bce9fc179` in separate checkout. Baseline built with GNU Arm GCC 16.2.0; 24 upstream tests passed.
- Firmware overlay builds: signed ADC counts in parallel with unchanged legacy units, TIM3 DRDY-observation timestamp, COBS + CRC batches, bounded UART service, new framed commands, volatile optional 115200 baud. No ADC settings or pin assignments changed. Klipper pin has no STM32C0 target. TI ADS1220 SBAS501: probe steady config `0e b4 10 00` = PGA enabled, gain 128, turbo continuous 1200 SPS; telemetry 400/600 SPS by decimation. Startup `d4` = 2000 SPS, legacy PA `34` = 90 SPS.
- First build: 17,540 B flash, 5,336 B RAM including 1 KiB stack reserve. Stack call-path review pending. No hardware validation.
- Sgail7 root README labels project MIT but lacks root license text; preserve upstream notices and ship patch/source overlay. Firmware and KAPAT assets can be built/staged locally. Confirm upstream rights before publishing packaged binaries or source mirrors.
- Next: shared transport/clock, native load cell + KAPAT invalid-data gating, PTY/C protocol tests, web and packaging.
