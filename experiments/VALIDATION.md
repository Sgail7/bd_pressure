# Validation record

## References
- Klipper: `f7e0207c4e82c1961476874aad070b1dfc76667e`
- OrcaSlicer 2.5.3: `40c05129f566f3aef354ef4f9a6b3761fc678365`
- Virtual MCU: STM32F103 dictionary built from that Klipper revision,
  GNU Arm 13.3.Rel1. File-output only; no MCU firmware is flashed.
- Python 3.14, greenlet 3.5.6, cffi 2.1.1, Jinja2 3.1.6, pyserial 3.5.

## Passed
- 59 unit/native tests: framing, UART/window/detector bounds, robust PA selection,
  failure cleanup, adaptive export, finite inputs, force fit, monitor gating,
  flow onset, bounded purge, path handling and driver rollback.
- Real Klipper single PA run: synthetic optimum selected; zero XY steps.
- Real Klipper 4-cell and full 12-cell adaptive runs with input shaping and
  active bed mesh: PA, XYZ, E coordinates, M220/M221 and modes preserved.
- Failed adaptive cell: prior PA restored; failure journal, no importable table.
- Feature run: sensor/health records, known-force fit, probe outlier rejection,
  flow onset, low-pressure monitor event and early stable-purge completion.
- Exported 4/12-row tables compile/round-trip against unmodified Orca 2.5.3
  C++ parser/interpolator; predictions match at sampled grid points.
- C parser: 100000 malformed inputs under ASan/UBSan.
- C PA window/detector: 200000 random/boundary histories under ASan/UBSan.

## Scope
Real Klipper planning, input shaping, bed mesh and restoration execute here.
Sensor/heater/probe signals are deterministic simulation fixtures. Firmware
hardware I/O and actual extrusion/print quality remain physical-test items.
USB already has preliminary hardware checks reported by Evan.

## Reproduce
Run `experiments/setup_virtual.sh WORKSPACE`, then use that environment's Python:

```
python experiments/run_virtual_tests.py --workspace WORKSPACE
```

Logs, synthetic exports and `summary.json` go under `WORKSPACE/virtual/results/`.
`--skip-orca` skips C++ source download/build for offline Klipper-only tests.
Native tests need gcc; Orca round-trip also needs g++ and initial Internet access.
Simulation filenames/metadata are marked; they are fixtures, not PLA presets.
