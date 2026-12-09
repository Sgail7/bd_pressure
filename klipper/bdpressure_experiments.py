"""Adaptive PA export and pressure-sensor experiments. No unsolicited motion."""
import contextlib
import json
import logging
import math
import os
from pathlib import Path
import re
import statistics
import struct
import time
import uuid
from .bdpressure_pa_math import finite
from .bdpressure_experiment_math import (cells, irregular_cells, orca_csv, stats, force_fit,
    force_newtons, probe_quality, capacity, PressureModel, AnomalyGate)


def stop_on_extrusion_error(method):
    def run(self,*args,**kwargs):
        try: return method(self,*args,**kwargs)
        except Exception:
            if self.current_flow > 0 and not self.printer.is_shutdown():
                self.printer.invoke_shutdown('bdpressure: sensor/motion error during extrusion experiment')
            raise
    return run


class BDPressureExperiments:
    def __init__(self, config):
        self.printer = config.get_printer(); self.reactor = self.printer.get_reactor()
        self.sensor_name = 'bdpressure ' + config.get('sensor', 'bd_pa')
        self.output = Path(config.get('output_directory', '~/printer_data/config/bdpressure_results')).expanduser()
        self.max_flow = config.getfloat('max_test_flow', 25., above=0.)
        self.max_accel = config.getfloat('max_test_accel', 4000., above=0.)
        self.min_z = config.getfloat('min_z', 10., above=0.)
        self.adaptive_budget = config.getfloat('adaptive_filament_budget', 5000., above=0.)
        self.sample_interval = config.getfloat('sample_interval', .05, minval=.02)
        for value,name in ((self.max_flow,'max_test_flow'),(self.max_accel,'max_test_accel'),(self.min_z,'min_z'),
                           (self.adaptive_budget,'adaptive_filament_budget'),(self.sample_interval,'sample_interval')):
            finite(value,name,.001)
        self.gcode = self.printer.lookup_object('gcode')
        self.printer.load_object(config, 'motion_report')
        self.busy = False; self.monitor_timer = None; self.monitor = {}; self.current_flow = 0.
        self.force_points = []; self.force_calibration = None; self.result = {'state': 'idle'}
        commands = {'ADAPTIVE_PA': self.cmd_ADAPTIVE, 'SENSOR_RECORD': self.cmd_RECORD,
            'HEALTH_COMPARE': self.cmd_HEALTH, 'FORCE_ZERO': self.cmd_FORCE_ZERO,
            'FORCE_POINT': self.cmd_FORCE_POINT, 'FORCE_FIT': self.cmd_FORCE_FIT,
            'FORCE_QUERY': self.cmd_FORCE_QUERY, 'FLOW_TEST': self.cmd_FLOW,
            'PURGE_ADAPTIVE': self.cmd_PURGE, 'MONITOR_START': self.cmd_MONITOR_START,
            'MONITOR_STOP': self.cmd_MONITOR_STOP, 'MONITOR_QUERY': self.cmd_MONITOR_QUERY,
            'PROBE_QUALITY': self.cmd_PROBE, 'EXPERIMENT_QUERY': self.cmd_QUERY}
        for name, handler in commands.items():
            def command(gcmd, handler=handler):
                try:
                    text_fields = {'MATERIAL','MODEL','BASELINE','LABEL','CALIBRATION','MODE','FLOWS','ACCELS'}
                    for key,value in gcmd.get_command_parameters().items():
                        if key not in text_fields:
                            try: number = float(value)
                            except (ValueError,TypeError): continue
                            if not math.isfinite(number): raise ValueError(key+' must be finite')
                    return handler(gcmd)
                except (ValueError,KeyError,TypeError,OSError) as exc: raise gcmd.error(str(exc))
            self.gcode.register_command('BDP_' + name, command)
        self.printer.register_event_handler('klippy:shutdown', self._shutdown)

    @property
    def sensor(self): return self.printer.lookup_object(self.sensor_name)
    @property
    def bus(self): return self.sensor.i2c
    @property
    def toolhead(self): return self.printer.lookup_object('toolhead')
    @property
    def simulation(self): return bool(self.printer.get_start_args().get('debugoutput'))
    def get_status(self, eventtime):
        return dict(self.result, busy=self.busy, monitor_running=self.monitor_timer is not None)
    def cmd_QUERY(self, gcmd): gcmd.respond_info('BDP experiments: ' + json.dumps(self.get_status(0), sort_keys=True))
    def _write(self, addr, value): self.bus.i2c_write([addr, value])
    def _read(self, addr, size): return bytes(self.bus.i2c_read([addr], size)['response'])
    def _require(self, condition, text):
        if not condition: raise self.printer.command_error(text)

    def _base_check(self, gcmd, extrusion=False):
        self._require(gcmd.get_int('CONFIRM', 0) == 1, 'CONFIRM=1 required')
        self._require(not self.busy and self.monitor_timer is None, 'another sensor experiment/monitor is active')
        self._require(self.sensor.usb_protocol and not self.sensor.last_state, 'sensor must be idle in USB probe mode')
        guard = self.printer.lookup_object('bdp_guard', None)
        self._require(not guard or not guard.get_status(0)['armed'], 'disarm nozzle guard first')
        self._require(not self._read(57, 1)[0] & 1, 'stop active load check first')
        ps = self.printer.lookup_object('print_stats', None)
        self._require(not ps or ps.get_status(0)['state'] not in ('printing', 'paused'), 'run this experiment between prints')
        self.toolhead.wait_moves()
        if extrusion:
            s = self.toolhead.get_status(self.reactor.monotonic())
            self._require(set(s['homed_axes']) == set('xyz') and self.toolhead.get_position()[2] >= self.min_z,
                          'home XYZ and park over purge area at Z >= %.1f' % self.min_z)
            heater = self.toolhead.get_extruder().get_heater()
            self._require(heater.can_extrude, 'heat nozzle first')
            temperature,target = heater.get_temp(self.reactor.monotonic())
            self._require(target > 0 and abs(temperature-target) <= 2, 'wait for stable nozzle temperature first')
            self.extrusion_temperature = target

    @contextlib.contextmanager
    def _operation(self, gcmd, extrusion=False):
        self._base_check(gcmd, extrusion); self.busy = True
        try: yield
        finally: self.busy = False; self.current_flow = 0.

    def _slug(self, value, maximum=120):
        if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,%d}' % maximum, value): raise self.printer.command_error('use letters/numbers/_/- for labels')
        return value
    def _name(self, label):
        label = self._slug(label,60)
        return ('simulated_' if self.simulation else '') + label + '_' + time.strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:8]
    def _save(self, name, data, suffix='.json'):
        self.output.mkdir(parents=True, exist_ok=True)
        path = self.output / (self._slug(name) + suffix)
        # Generated names are unique; write via same-directory atomic replacement.
        tmp = self.output / ('.' + uuid.uuid4().hex + '.tmp')
        content = json.dumps(data, indent=2, sort_keys=True) if suffix == '.json' else data
        try:
            with tmp.open('x') as f: f.write(content); f.flush(); os.fsync(f.fileno())
            os.replace(str(tmp), str(path))
        finally:
            if tmp.exists(): tmp.unlink()
        return str(path)
    def _load(self, label):
        path = self.output / (self._slug(label) + '.json')
        return json.loads(path.read_text())
    def _sample(self):
        data = self._read(54, 32)
        self._require(data[:2] == b'\xbd\x02', 'sensor extension marker mismatch')
        delta = struct.unpack_from('<h',data,10)[0]
        reset,recoveries,errors,uptime = struct.unpack_from('<BBHH',data,12)
        seq,tick,raw = struct.unpack_from('<IIi',data,18)
        temp = self.toolhead.get_extruder().get_heater().get_temp(self.reactor.monotonic())[0]
        out = dict(delta=delta, raw=raw, sample=seq, sensor_ms=tick, temperature=temp,
                   reset_cause=reset, i2c_errors=errors, i2c_recoveries=recoveries, check_running=bool(data[3]&1))
        if self.force_calibration:
            out['force_newtons'] = force_newtons(raw, self.force_calibration)
            out['force_temperature_match'] = abs(temp-self.force_calibration['temperature']) <= 2
            low,high = self.force_calibration['force_range']
            out['force_in_calibrated_range'] = low <= out['force_newtons'] <= high
        return out
    def _collect(self, duration):
        count = max(3, int(duration / self.sample_interval)); rows = []; previous = None
        deadline = self.reactor.monotonic()+duration
        while (len(rows) < count if self.simulation else len(rows) < 3 or self.reactor.monotonic() < deadline):
            if self.printer.is_shutdown(): raise self.printer.command_error('printer shutdown')
            row = self._sample()
            self._require(previous is None or 0 < ((row['sample']-previous) & 0xffffffff) < 0x80000000, 'stale sensor samples')
            previous = row['sample']; rows.append(row)
            if not self.simulation: self.reactor.pause(self.reactor.monotonic() + self.sample_interval)
        return rows
    def _summary(self, rows):
        return dict(raw=stats([r['raw'] for r in rows]), delta=stats([r['delta'] for r in rows]),
                    temperature=statistics.mean(r['temperature'] for r in rows), simulation=self.simulation)

    def cmd_ADAPTIVE(self, gcmd):
        with self._operation(gcmd):
            cal = self.printer.lookup_object('bdpressure_calibrate')
            self._require(not cal.running, 'PA controller busy')
            explicit_cells = gcmd.get('CELLS',None)
            if explicit_cells:
                self._require('FLOWS' not in gcmd.get_command_parameters() and 'ACCELS' not in gcmd.get_command_parameters(), 'use CELLS or FLOWS/ACCELS, not both')
                pairs = irregular_cells(explicit_cells)
            else:
                pairs = cells(gcmd.get('FLOWS', '4,8,12,16'), gcmd.get('ACCELS', '1000,2000,4000'))
            self._require(max(q for q,a in pairs) <= self.max_flow, 'grid exceeds max_test_flow')
            self._require(max(a for q,a in pairs) <= self.max_accel, 'grid exceeds max_test_accel; use input-shaper recommendation')
            material = self._slug(gcmd.get('MATERIAL', 'material'),60)
            params = dict(gcmd.get_command_parameters())
            for key in ('FLOWS', 'ACCELS', 'MATERIAL', 'CELLS'): params.pop(key, None)
            params.update(CONFIRM='1', APPLY='0', FLOW_FRACTION='1')
            params.setdefault('FINE_STEP','.001')
            status = self.toolhead.get_status(self.reactor.monotonic())
            self._require(set(status['homed_axes']) == set('xyz') and self.toolhead.get_position()[2] >= self.min_z, 'home XYZ and park at Z >= %.1f first' % self.min_z)
            self._require(self.bus.build == 'bdp-usb-1.1.0', 'adaptive PA requires firmware 1.1.0')
            cfg = dict(self.printer.lookup_object('configfile').get_status(0)['settings']['extruder'])
            heater = self.toolhead.get_extruder().get_heater(); old_target = heater.get_temp(self.reactor.monotonic())[1]
            cfg.update(target=old_target, smooth_time=self.toolhead.get_extruder().get_status(0)['smooth_time'])
            planned = []; budget = 0.
            # Validate whole matrix before heating or extruding any cell.
            for q, accel in pairs:
                p = dict(params, MAX_VOLUMETRIC=str(q), ACC_WALL=str(accel))
                plan = cal._plan(p, status, cfg)
                self._require(abs(plan['shape']['volumetric']-q) <= q*.001,
                              'flow %.3f at acceleration %.0f is unreachable in profile; lower flow or raise acceleration' % (q,accel))
                planned.append((q,accel,p,plan)); budget += plan['total_e_bound']
            self._require(budget <= self.adaptive_budget, 'matrix exceeds adaptive_filament_budget')
            name = self._name('adaptive_' + material)
            report = dict(material=material, orca_version='2.5.3', simulation=self.simulation,
                          state='running', rows=[], planned_filament_mm=budget,
                          temperature=planned[0][3]['temperature'], smooth_time=planned[0][3]['smooth'])
            self.result = dict(state='adaptive_running', completed=0, cells=len(planned))
            try:
                self.printer.lookup_object('heaters').set_temperature(heater, report['temperature'], wait=True)
                for index,(q,accel,p,plan) in enumerate(planned):
                    gcmd.respond_info('Adaptive PA %d/%d: %.3f mm3/s, %.0f mm/s2' % (index+1,len(planned),q,accel))
                    command = self.gcode.create_gcode_command('BDP_PA_CALIBRATE', '', p)
                    cal.cmd_CALIBRATE(command)
                    self._require(cal.result.get('accepted') and not cal.result.get('applied'), 'cell not accepted in measure-only mode')
                    report['rows'].append(dict(accepted=True, advance=cal.result['advance'],
                        flow=cal.result['plan']['shape']['volumetric'], acceleration=accel,
                        mad=cal.result['fine']['mad'], score=cal.result['fine']['score'],
                        plateau=cal.result['fine']['plateau']))
                    self.result['completed'] = index+1
                    self._save(name, report)
                csv = orca_csv(report['rows'])
                report.update(state='complete', fallback_pa=statistics.median(r['advance'] for r in report['rows']))
                self._save(name, report)
                path = self._save(name, csv, '.txt')
                self.result = dict(state='adaptive_complete', file=path, cells=len(planned), fallback_pa=report['fallback_pa'])
                gcmd.respond_info('Orca adaptive PA table: %s; fallback PA %.6f' % (path,report['fallback_pa']))
            except Exception as exc:
                report.update(state='failed', error=str(exc)); self._save(name, report)
                self.result = dict(state='failed', error=str(exc)); raise
            finally:
                if not self.printer.is_shutdown(): self.printer.lookup_object('heaters').set_temperature(heater, old_target)

    def cmd_RECORD(self, gcmd):
        with self._operation(gcmd):
            rows = self._collect(gcmd.get_float('DURATION', 3., minval=.2, maxval=60))
            summary = self._summary(rows); name = self._name(gcmd.get('LABEL', 'sensor'))
            path = self._save(name, dict(summary, samples=rows, firmware=self.bus.build))
            self.result = dict(state='recorded', file=path, summary=summary)
            gcmd.respond_info('Sensor record: ' + path)
    def cmd_HEALTH(self, gcmd):
        with self._operation(gcmd):
            baseline = self._load(gcmd.get('BASELINE'))
            self._require(bool(baseline.get('simulation')) == self.simulation, 'baseline simulation/hardware mode differs')
            current = self._summary(self._collect(gcmd.get_float('DURATION', 3., minval=.2, maxval=30)))
            comparable = abs(current['temperature']-baseline['temperature']) <= 2
            drift = current['raw']['median']-baseline['raw']['median']
            noise_ratio = current['raw']['mad']/max(1.,baseline['raw']['mad'])
            self.result = dict(state='health', comparable_temperature=comparable, zero_drift=drift, noise_ratio=noise_ratio)
            path = self._save(self._name('health'), dict(self.result, baseline=baseline, current=current))
            gcmd.respond_info('Health: drift %.2f counts, noise x%.2f, temperature comparable=%s; %s' % (drift,noise_ratio,comparable,path))
    def cmd_FORCE_ZERO(self, gcmd):
        with self._operation(gcmd):
            rows = self._collect(1.)
            self.force_points = [dict(force=0., raw=statistics.median(r['raw'] for r in rows), temperature=rows[0]['temperature'])]
            self.force_calibration = None; gcmd.respond_info('Force zero recorded')
    def cmd_FORCE_POINT(self, gcmd):
        with self._operation(gcmd):
            self._require(bool(self.force_points), 'record unloaded BDP_FORCE_ZERO first')
            force = gcmd.get_float('FORCE_N', above=0., maxval=20.)
            rows = self._collect(1.)
            self.force_points.append(dict(force=force, raw=statistics.median(r['raw'] for r in rows), temperature=rows[0]['temperature']))
            self.force_calibration = None
            gcmd.respond_info('Known-force point recorded: %.4f N' % force)
    def cmd_FORCE_FIT(self, gcmd):
        fit = force_fit(self.force_points); self.force_calibration = fit
        path = self._save(self._name('force_calibration'), dict(calibration=fit, points=self.force_points, simulation=self.simulation))
        gcmd.respond_info('Force calibration R2 %.5f; %s' % (fit['r2'],path))
    def cmd_FORCE_QUERY(self, gcmd):
        saved = gcmd.get('CALIBRATION',None)
        if saved:
            record = self._load(saved)
            self._require(bool(record.get('simulation')) == self.simulation, 'calibration simulation/hardware mode differs')
            calibration = record['calibration']
            self._require(abs(finite(calibration['counts_per_newton'],'counts_per_newton')) >= 1, 'invalid saved force slope')
            finite(calibration['zero'],'force zero')
            self.force_calibration = calibration
        self._require(self.force_calibration is not None, 'record/fit known-force points first')
        row = self._sample()
        gcmd.respond_info('Axial force %.5f N, temperature %.1f C, T_match=%s in_range=%s' %
            (row['force_newtons'],row['temperature'],row['force_temperature_match'],row['force_in_calibrated_range']))

    @stop_on_extrusion_error
    def _flow_segment(self, flow, duration, limit):
        cfg = self.printer.lookup_object('configfile').get_status(0)['settings']['extruder']
        area = math.pi*cfg['filament_diameter']**2/4
        distance = flow*duration/area
        self._require(distance <= cfg.get('max_extrude_only_distance',50), 'segment exceeds E-only distance limit')
        start = self.toolhead.get_last_move_time()
        pos = self.toolhead.get_position(); pos[3] += distance
        self.current_flow = flow
        self.toolhead.move(pos, flow/area)
        end = self.toolhead.get_last_move_time()  # flush lookahead, start real move
        rows = []; previous = None; deadline = self.reactor.monotonic()+duration+5
        # File-output uses deterministic sample count, real printer uses MCU clock.
        iterations = max(3,int(duration/self.sample_interval))
        while True:
            if self.printer.is_shutdown(): raise self.printer.command_error('printer shutdown')
            if self.reactor.monotonic() > deadline: raise self.printer.command_error('flow sampling timeout')
            clock = self.printer.lookup_object('mcu').estimated_print_time(self.reactor.monotonic())
            if self.simulation or clock >= start+.2:
                sample = self._sample()
                self._require(previous is None or 0 < ((sample['sample']-previous)&0xffffffff) < 0x80000000, 'stale pressure during extrusion')
                previous = sample['sample']
                if abs(sample['delta']) >= limit:
                    self.printer.invoke_shutdown('bdpressure experiment pressure limit reached')
                    raise self.printer.command_error('pressure limit reached')
                rows.append(sample)
            if self.simulation:
                iterations -= 1
                if iterations <= 0: break
            elif clock >= end: break
            if not self.simulation: self.reactor.pause(self.reactor.monotonic()+self.sample_interval)
        self.toolhead.wait_moves(); self.current_flow = 0.
        self._require(len(rows) >= 3, 'segment too short for pressure sampling')
        self._require(all(abs(r['temperature']-self.extrusion_temperature)<=2 for r in rows), 'nozzle temperature drift during flow measurement')
        return rows

    @contextlib.contextmanager
    def _extrusion_state(self):
        self.gcode.run_script_from_command('SAVE_GCODE_STATE NAME=_bdp_experiment')
        check_started = False
        try:
            self._write(56,1); check_started = True
            yield
        finally:
            if not self.printer.is_shutdown():
                try:
                    if check_started: self._write(56,0)
                finally:
                    self.printer.lookup_object('gcode_move').reset_last_position()
                    self.gcode.run_script_from_command('RESTORE_GCODE_STATE NAME=_bdp_experiment MOVE=0')

    def cmd_FLOW(self, gcmd):
        from .bdpressure_experiment_math import numbers
        with self._operation(gcmd, True):
            flows = numbers(gcmd.get('FLOWS'), 'FLOWS', .1, self.max_flow, 3)
            limit = gcmd.get_float('PRESSURE_LIMIT', above=0., maxval=32767)
            duration = gcmd.get_float('DURATION', 3., minval=1., maxval=10.)
            rows = []
            with self._extrusion_state():
                for flow in flows:
                    samples = self._flow_segment(flow,duration,limit)
                    # Ignore early start/ramp samples; summarize second half.
                    pressure = statistics.median(abs(r['delta']) for r in samples[len(samples)//2:])
                    row = dict(flow=flow,pressure=pressure,noise=stats([abs(r['delta']) for r in samples])['mad'])
                    rows.append(row)
                    if len(rows) >= 3 and capacity(rows,limit)['limit_observed']: break
                    self.toolhead.dwell(.5); self.toolhead.wait_moves()
            settings = self.printer.lookup_object('configfile').get_status(0)['settings']['extruder']
            report = dict(rows=rows, capacity=capacity(rows,limit), simulation=self.simulation,
                          nozzle_diameter=settings['nozzle_diameter'],filament_diameter=settings['filament_diameter'],
                          temperature=self.toolhead.get_extruder().get_heater().get_temp(0)[0])
            path = self._save(self._name('flow'),report)
            self.result = dict(state='flow_complete',file=path,**report['capacity'])
            gcmd.respond_info('Flow test: ' + json.dumps(self.result,sort_keys=True))

    def cmd_PURGE(self, gcmd):
        with self._operation(gcmd, True):
            flow = gcmd.get_float('FLOW', 8., above=0., maxval=self.max_flow)
            minimum = gcmd.get_float('MIN_E', 10., minval=2., maxval=200.)
            maximum = gcmd.get_float('MAX_E', 60., minval=minimum, maxval=500.)
            chunk = gcmd.get_float('CHUNK_E', 2., minval=.5, maxval=10.)
            limit = gcmd.get_float('PRESSURE_LIMIT', above=0., maxval=32767)
            minimum_pressure = gcmd.get_float('MIN_PRESSURE', 3., above=0.)
            tolerance = gcmd.get_float('REL_MAD', .05, minval=.001, maxval=.5)
            area = math.pi*self.printer.lookup_object('configfile').get_status(0)['settings']['extruder']['filament_diameter']**2/4
            minimum_chunk = flow*.5/area  # enough active-flow time for >=3 USB samples
            chunk = max(chunk,minimum_chunk)
            self._require(maximum >= chunk, 'MAX_E too small for pressure sampling at requested FLOW')
            total = 0.; summaries = []; stable = 0; passed = False
            with self._extrusion_state():
                while total < maximum-.0001:
                    length = min(chunk,maximum-total)
                    if length < minimum_chunk-.0001: break
                    samples = self._flow_segment(flow,length*area/flow,limit)
                    pressure = [abs(r['delta']) for r in samples]
                    s = stats(pressure); summaries.append(s); total += length
                    stable = stable+1 if s['median'] >= minimum_pressure and s['mad'] <= max(1.,s['median'])*tolerance else 0
                    if total >= minimum and stable >= 3: passed = True; break
            self.result = dict(state='purge_complete' if passed else 'purge_failed',extruded_mm=total,stable_chunks=stable)
            self._save(self._name('purge'),dict(self.result,chunks=summaries,simulation=self.simulation))
            self._require(passed,'purge did not reach sustained stable pressure before MAX_E')
            gcmd.respond_info('Adaptive purge complete after %.2f mm filament' % total)

    def cmd_PROBE(self, gcmd):
        with self._operation(gcmd):
            self._require(set(self.toolhead.get_status(0)['homed_axes']) == set('xyz'), 'home XYZ first')
            probe = self.printer.lookup_object('probe')
            count = gcmd.get_int('SAMPLES',10,minval=3,maxval=30)
            tolerance = gcmd.get_float('TOLERANCE',.03,above=0.)
            max_noise = gcmd.get_float('MAX_NOISE_MAD',1.,minval=0.)
            start_z = self.toolhead.get_position()[2]; heights = []; noisy = 0
            self._require(start_z >= 2, 'start probe-quality test at Z >= 2 over bed')
            for i in range(count):
                noise = self._summary(self._collect(.25))
                if noise['delta']['mad'] > max_noise: noisy += 1; continue
                self.gcode.run_script_from_command('PROBE SAMPLES=1')
                ps = probe.get_status(self.reactor.monotonic())
                heights.append(ps['last_probe_position'][2] if 'last_probe_position' in ps else ps['last_z_result'])
                self.toolhead.manual_move([None,None,start_z,None],3.); self.toolhead.wait_moves()
            quality = probe_quality(heights,tolerance)
            self.result = dict(state='probe_quality',estimate=quality['estimate'],range=quality['range'],accepted_range=quality['accepted_range'],
                               rejected=quality['rejected'],noisy_skipped=noisy,within_tolerance=quality['within_tolerance'])
            path = self._save(self._name('probe_quality'),dict(self.result,contacts=heights,analysis=quality,simulation=self.simulation))
            gcmd.respond_info('Probe quality: ' + json.dumps(dict(self.result,file=path),sort_keys=True))
            self._require(quality['within_tolerance'], 'probe contacts exceed tolerance; no offset/mesh applied')

    def cmd_MONITOR_START(self, gcmd):
        self._base_check(gcmd)
        model_record = self._load(gcmd.get('MODEL'))
        self._require(bool(model_record.get('simulation')) == self.simulation, 'model simulation/hardware mode differs')
        geometry = self.printer.lookup_object('configfile').get_status(0)['settings']['extruder']
        self._require(all(abs(geometry[k]-model_record[k])<1e-6 for k in ('nozzle_diameter','filament_diameter')), 'model nozzle/filament geometry differs')
        temperature = self.toolhead.get_extruder().get_heater().get_temp(self.reactor.monotonic())[0]
        self._require(abs(temperature-model_record['temperature']) <= 5, 'reference temperature differs by >5 C')
        good = model_record.get('capacity',{}).get('last_good_flow')
        reference = [r for r in model_record['rows'] if good is None or r['flow'] <= good]
        self.model = PressureModel(reference)
        mode = gcmd.get('MODE','log')
        self._require(mode in ('log','pause'), 'MODE must be log or pause')
        if mode == 'pause': self._require(self.printer.lookup_object('pause_resume',None) is not None,'pause_resume required')
        noise_floor = max(3.,3*max(r.get('noise',1.) for r in reference))
        self.gate = AnomalyGate(hold=gcmd.get_float('HOLD',1.,minval=.2,maxval=10),
            settle=gcmd.get_float('GATE_SETTLE',.5,minval=.2,maxval=5),
            high=gcmd.get_float('HIGH_RATIO',1.5,minval=1.01,maxval=5),
            low=gcmd.get_float('LOW_RATIO',.5,minval=.01,maxval=.99),
            floor=gcmd.get_float('NOISE_FLOOR',noise_floor,above=0),
            min_flow=gcmd.get_float('MIN_FLOW',2.,above=0))
        self.toolhead.dwell(gcmd.get_float('SETTLE',1.,minval=.5,maxval=10.)); self.toolhead.wait_moves()
        self._write(56,1)  # keep baseline frozen during monitoring
        self.monitor = dict(mode=mode,reads=0,errors=0,events=0,last_event=None,reference_temperature=model_record['temperature'])
        self.monitor_timer = self.reactor.register_timer(self._monitor_poll,self.reactor.monotonic()+self.sample_interval)
        gcmd.respond_info('Pressure monitor started ('+mode+')')
    def _monitor_poll(self, eventtime):
        if self.printer.is_shutdown(): return self.reactor.NEVER
        try:
            motion = self.printer.lookup_object('motion_report').get_status(eventtime)
            cfg = self.printer.lookup_object('configfile').get_status(0)['settings']['extruder']
            flow = motion['live_extruder_velocity']*math.pi*cfg['filament_diameter']**2/4
            row = self._sample()
            previous = self.monitor.get('sample')
            self._require(previous is None or 0 < ((row['sample']-previous)&0xffffffff) < 0x80000000,'stale monitor sample')
            self._require(row['check_running'],'monitor baseline freeze was stopped')
            self._require(abs(row['temperature']-self.monitor['reference_temperature']) <= 5, 'monitor reference temperature changed')
            self.monitor.update(sample=row['sample'],reads=self.monitor['reads']+1,consecutive_errors=0)
            event = self.gate.update(eventtime,flow,abs(row['delta']),self.model.predict(flow))
            if event is None and self.gate.kind is None: self.monitor['last_event'] = None
            if event and event != self.monitor['last_event']:
                self.monitor.update(last_event=event,events=self.monitor['events']+1)
                logging.info('bdp_pressure_monitor %s',event)
                if self.monitor['mode'] == 'pause':
                    self.reactor.register_callback(lambda t:self.gcode.run_script('PAUSE'))
        except Exception:
            self.monitor['errors'] += 1
            self.monitor['consecutive_errors'] = self.monitor.get('consecutive_errors',0)+1
            if self.monitor['consecutive_errors'] == 1: logging.exception('bdp pressure monitor read failed')
            if self.monitor['mode'] == 'pause' and self.monitor['consecutive_errors'] == 1:
                self.reactor.register_callback(lambda t:self.gcode.run_script('PAUSE'))
        return self.reactor.monotonic()+self.sample_interval
    def cmd_MONITOR_QUERY(self,gcmd): gcmd.respond_info('Pressure monitor: '+json.dumps(self.monitor,sort_keys=True))
    def cmd_MONITOR_STOP(self,gcmd):
        if self.monitor_timer is not None:
            self.reactor.unregister_timer(self.monitor_timer); self.monitor_timer = None
            self._write(56,0)
        gcmd.respond_info('Pressure monitor stopped')
    def _shutdown(self):
        if self.monitor_timer is not None:
            self.reactor.unregister_timer(self.monitor_timer); self.monitor_timer = None


def load_config(config): return BDPressureExperiments(config)
