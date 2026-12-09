# Adaptive PA + sensor experiments

USB is preliminarily hardware-verified. PA/adaptive and the new sensor tools
have virtual-Klipper coverage; physical checks are next. Work is contained in
`~/Projects/bd_pressure_experiments/`.

## Install
Use PA firmware **1.1.0** and the PA setup in [PA_README.md](PA_README.md).
No further sensor firmware change is needed for these experiments.
Stop Klipper, run `bash klipper/install-usb.sh ~/klipper`, copy
`klipper/experiments.cfg` into live config, include it, then restart.
The installer saves the matching restore script with its driver backup.

## Auto adaptive PA — Orca 2.5.3
Home/park over purge area at Z>=10, disarm guard, then:

```gcode
AUTO_ADAPTIVE_PA CONFIRM=1 MATERIAL=PLA NOZZLE_TEMP=210 FLOWS=4,8 ACCELS=1000,2000
```

Start with that 2x2 grid. Default grid is 4/8/12/16 mm3/s at 1000/2000/4000
mm/s2. Set `max_test_accel` to your input-shaper recommendation, not merely
printer's maximum. Whole matrix is checked for reachable flow and filament
budget before heating. Each cell uses tagged, repeated coarse/fine PA sweeps.
Fine step defaults .001. A full 12-cell run can take roughly an hour.

Optional uneven grid, matching the structure of your example:

```gcode
AUTO_ADAPTIVE_PA CONFIRM=1 MATERIAL=PLA NOZZLE_TEMP=210 CELLS=500:4,8|2000:4,8,12,16
```

Results go to `~/printer_data/config/bdpressure_results/`:
- `.txt`: only `PA, volumetric flow, acceleration` rows for Orca.
- `.json`: progress, scores, metadata, fallback PA and completion status.

No importable table is written unless every cell passes. Prior PA, heater target,
XYZ and G-code overrides are restored. Synthetic exports start `simulated_`.
Paste real table into Orca's **Adaptive pressure advance measurements**; enable
PA/adaptive PA and use JSON's median `fallback_pa` in regular PA field. Keep the
same Klipper smooth_time. Initially leave adaptive overhangs off and bridge PA
unchanged. Check printed results before expanding the grid.

## Other tools
Commands below run between prints; motion/extrusion tests require `CONFIRM=1`.
`PRESSURE_LIMIT` is an explicit raw-count ceiling; choose it from measured
pressure. Reaching it stops Klipper. Saved-file IDs are filename stems, no `.json`.

| Tool | Example / behavior |
|---|---|
| Telemetry | `BDP_SENSOR_RECORD CONFIRM=1 LABEL=baseline DURATION=5` — timestamped raw/delta/temperature JSON |
| Health tracking | `BDP_HEALTH_COMPARE CONFIRM=1 BASELINE=<saved_ID>` — zero drift/noise at comparable temperature |
| Force calibration | `BDP_FORCE_ZERO CONFIRM=1`, then `BDP_FORCE_POINT CONFIRM=1 FORCE_N=...` for >=2 known forces, then `BDP_FORCE_FIT` / `BDP_FORCE_QUERY` |
| Flow sweep | `BDP_FLOW_TEST CONFIRM=1 FLOWS=4,8,12,16 PRESSURE_LIMIT=<measured_limit>` — pressure nonlinearity onset and conservative recommendation |
| Adaptive purge | `BDP_PURGE_ADAPTIVE CONFIRM=1 MIN_E=10 MAX_E=60 FLOW=8 PRESSURE_LIMIT=<measured_limit>` — stops after minimum purge + sustained stable pressure |
| Extrusion monitor | `BDP_MONITOR_START CONFIRM=1 MODEL=<flow_record_ID> MODE=log`, then `BDP_MONITOR_QUERY` / `BDP_MONITOR_STOP`; optional `MODE=pause` |
| Probe quality | `BDP_PROBE_QUALITY CONFIRM=1 SAMPLES=10` — noise-gated taps, Z outlier rejection and report; no offset/mesh changes |

Force calibration uses known axial loads at the same temperature (N = kg*9.80665),
not guessed nozzle pressure. Flow onset isn't proof of a hard melt/slip limit.
Stable purge pressure doesn't prove color/material purity. Low pressure cannot
uniquely distinguish runout from slipping; monitor reports the combined symptom.
Train references per material/nozzle/temperature; monitor starts on free nozzle
and owns the frozen-baseline check until stopped. Stop it before probing/loading.

## Repeat tests
```bash
bash experiments/setup_virtual.sh ~/Projects/bd_pressure_experiments
~/Projects/bd_pressure_experiments/.venv/bin/python experiments/run_virtual_tests.py --workspace ~/Projects/bd_pressure_experiments
```

Tests use real Klipper motion queues with your geometry/gearing, input shaping
and an active bed mesh. Pressure/heater/probe signals are simulated, not a 1:1
physical model. Includes full 12-cell export, failed-cell rejection and state
restoration. Export is round-tripped through Orca **2.5.3's actual C++ parser**.
Reference revisions/results: [experiments/VALIDATION.md](experiments/VALIDATION.md).
