# bdpressureE → Klipper load cell

**Software-tested commissioning candidate. Not hardware-validated.** Keeps the STM32C011/ADS1220 sensor firmware, USB register bus and separate physical Z trigger. Adds signed 24-bit load-cell telemetry at **400 SPS / 38,400 baud** or an opt-in **600 SPS / 115,200 baud**. The ADC still runs at its original rate in each legacy mode. No Klipper MCU port, wiring change, or replacement Fluidd build.

- [Raspberry Pi install: transfer, preflight, setup and rollback](docs/PRINTER-INSTALL.md)
- [Development build and virtual testing](docs/INSTALL.md)
- [Hardware commissioning: checkpoints and stop conditions](docs/COMMISSIONING.md)
- [Protocol, timestamps and architecture](docs/PROTOCOL.md)
- [Software verification and known limits](docs/VERIFICATION.md)
- [Source pins and license provenance](docs/PROVENANCE.md)

## Layout

| Path | Contents |
|---|---|
| [`firmware/`](firmware/) | STM32 overlay, target-independent stream code |
| [`klipper/`](klipper/) | Shared Python transport, native ADC extra, small reversible upstream patches |
| [`web/`](web/) · [`web-kapat/`](web-kapat/) | `/bdpressure/` native-data UI and thin `/kapat/` same-origin adapter; no Node.js needed |
| [`virtual/`](virtual/) · [`tests/`](tests/) | C-backed PTY, Linux MCU + real Klippy/Moonraker, synthetic motion/force, regression and browser tests |
| [`scripts/`](scripts/) · [`examples/`](examples/) | Repeatable builds, install/rollback, standalone recorder, sample config |
| `release/firmware/` · `release/host/` · `release/web/` | Locally built artifacts, checksums and offline install payload (generated) |
| [`docs/screenshots/`](docs/screenshots/) | Actual Playwright captures; all printer data simulated |

Start with [virtual testing](docs/INSTALL.md#virtual-printer). On hardware, use original physical probe and stock safety clearances. `KAPAT_SWEEP` is report-only by default; applying PA is separate and explicit. Do not use load-cell USB data as an endstop or a replacement for collision protection.
