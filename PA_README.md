# Tagged automatic PA

USB 1.0 has preliminary hardware verification on Evan's printer. This PA update
passes native tests and real Klipper file-output integration; physical PA testing
is next. No live printer files were changed by development.

## Changes
- Candidate IDs and isolated capture windows; reject missing/multiple events.
- Repeated, alternating-direction coarse/fine sweeps. Median/MAD scoring;
  reject flat curves, boundary minima, noisy repeats and ambiguous valleys.
- XY stays energized. Disconnect XY motion queues during synthetic profiles,
  restore real coordinates before reconnecting, and verify generated step counts.
  No fake homing, enable-pin takeover or automatic G28.
- Restore prior PA on failure, plus motion limits, heater target and G-code state.
  Apply selected PA only after cleanup. `APPLY=0` measures without changing PA.
- Flow accounts for nozzle/flow/filament diameter; temporal profile adapts to
  geometry and acceleration. M220/M221 cannot multiply these direct moves.
- Fix waveform buffer bounds, signed samples and truncated edge indices.

## Install
1. Back up current sensor image/config/drivers as before.
2. Flash `firmware_src/release_hex/BDpressureE_usb_1.1.0_pa.hex`, verify, power-cycle.
3. Stop Klipper; run `bash klipper/install-usb.sh ~/klipper` from this checkout.
4. Remove old `PA_CALIBRATE` and `PA_E` macro sections; keep sensor/probe/PA_RESET.
5. Copy `klipper/pa_calibrate.cfg` into live config and include it in printer.cfg.
6. Keep `usb_protocol: 1`; `legacy_pa: False` is now its default. Restart Klipper,
   then `BDP_USB_INIT`. Keep your normal USB commissioning checks.

Home XYZ, park over purge area at Z >= 10, with guard disarmed, then:

```
PA_CALIBRATE CONFIRM=1 NOZZLE_TEMP=210 MAX_VOLUMETRIC=20 ACC_WALL=4000
BDP_PA_QUERY
```

Defaults: PA 0..0.1, coarse STEP=.01, FINE_STEP=.002, REPEATS=3,
FLOW_FRACTION=.8, two warmups, 10 s soak. Typical run uses a few hundred mm
of filament. Set START/END/STEP/FINE_STEP/REPEATS as needed. STEP must divide
range and be divisible by FINE_STEP. `SMOOTH_TIME` defaults to current setting;
when explicitly changed, accepted PA is applied with that smoothing time.

No XY/Y_STEP/PASSES/TRAVEL_SPEED parameters: no physical XY pattern or return
travel exists. Run between prints. Data/cleanup failures abort instead of
accepting the last tested number. Raw measurements are in klippy.log as
`bdp_pa_point`; `BDP_PA_QUERY DETAIL=1` prints full run data.

Score retains upstream waveform heuristic, not a physical pressure model.
Near-best bands describe measured score tolerance, not statistical confidence
intervals. Confirm output against a printed PA pattern for each material.

## Checks
`python3 -m unittest discover -s tests -v`

Real Klipper file-output run: physical XY step counts remain 0, final XYZ stays
166/65/10, extrusion progresses, and synthetic optimum .046 is selected. Failure
injection restores previous PA .042. Analog input/pressure are simulated there.
