"""Candidate-tagged PA sweep; XY motors stay held, their motion queues detached.

The planner still creates kinematic extrusion (so Klipper applies PA), but
physical XY steppers receive no virtual-profile steps. Restore real coordinates
BEFORE reconnecting their queues. No fake homing or automatic G28 needed.
"""
import json
import logging
import math
import struct
from .bdpressure_pa_math import finite, grid, profile, choose


class BDPressureCalibrate:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.sensor_name = 'bdpressure ' + config.get('sensor', 'bd_pa')
        self.min_z = config.getfloat('min_z', 10., above=0.)
        self.max_filament_speed = config.getfloat('max_filament_speed', 30., above=0.)
        self.max_extrusion = config.getfloat('max_total_extrusion', 1000., above=0.)
        self.gcode = self.printer.lookup_object('gcode')
        self.running = False
        self.result = {'state': 'idle', 'accepted': False}
        self.window_id = 0
        for name, cb in [('BDP_PA_CALIBRATE', self.cmd_CALIBRATE), ('BDP_PA_QUERY', self.cmd_QUERY)]:
            self.gcode.register_command(name, cb)

    def get_status(self, eventtime):
        summary = {k: v for k, v in self.result.items() if k in
                   ('state', 'accepted', 'applied', 'advance', 'smooth_time', 'error', 'cleanup_errors')}
        return dict(summary, running=self.running, points=len(self.result.get('measurements', [])))

    def cmd_QUERY(self, gcmd):
        detail = gcmd.get_int('DETAIL', 0, minval=0, maxval=1)
        gcmd.respond_info('BDP_PA: ' + json.dumps(self.result if detail else
                           self.get_status(self.reactor.monotonic()), sort_keys=True))

    def _run(self, command):
        self.gcode.run_script_from_command(command)

    def _plan(self, params, status, cfg):
        supported = {'CONFIRM', 'START', 'END', 'STEP', 'FINE_STEP', 'REPEATS',
            'MAX_REL_MAD', 'NOZZLE_TEMP', 'NOZZLE', 'FLOW', 'MAX_VOLUMETRIC',
            'FLOW_FRACTION', 'ACC_WALL', 'SETTLE', 'TAIL', 'SOAK',
            'WARMUPS', 'TEMP_TOLERANCE', 'SMOOTH_TIME', 'MAX_SECONDS', 'APPLY'}
        unknown = set(params) - supported
        if unknown: raise ValueError('unsupported PA arguments: ' + ', '.join(sorted(unknown)))
        if params.get('CONFIRM') != '1':
            raise ValueError('park over purge area, home XYZ, raise Z >= %.1f, then use CONFIRM=1' % self.min_z)
        p = lambda name, default, lo, hi: finite(params.get(name, default), name, lo, hi)
        coarse = grid(params.get('START', 0), params.get('END', .1), params.get('STEP', .01))
        step = coarse[1] - coarse[0]
        fine = p('FINE_STEP', .002, .0001, step)
        if abs(round(step / fine) * fine - step) > fine * .001:
            raise ValueError('STEP must be divisible by FINE_STEP')
        if 2 * int(round(step / fine)) + 1 > 101:
            raise ValueError('fine sweep would exceed 101 points')
        repeats = p('REPEATS', 3, 3, 9)
        warmups = p('WARMUPS', 2, 1, 10)
        if repeats != int(repeats) or warmups != int(warmups): raise ValueError('REPEATS/WARMUPS must be integers')
        accel = p('ACC_WALL', min(4000., status['max_accel']), 1, status['max_accel'])
        x0 = status['axis_minimum'][0] + 5
        span = status['axis_maximum'][0] - 5 - x0
        if span < 10: raise ValueError('insufficient X planner range')
        shape = profile(p('NOZZLE', cfg['nozzle_diameter'], .1, 2), p('FLOW', 1., .1, 3),
                        p('MAX_VOLUMETRIC', 20., .1, 200), p('FLOW_FRACTION', .8, .1, 1),
                        status['max_velocity'], span, accel, cfg.get('filament_diameter', 1.75))
        max_pa = max(coarse)
        if (shape['high'] + max_pa * accel) * shape['e_per_mm'] > self.max_filament_speed:
            raise ValueError('PA/acceleration profile exceeds conservative filament-speed bound; reduce ACC_WALL or END')
        total_profiles = int(warmups) + int(repeats) * (len(coarse) + 2 * int(round(step / fine)) + 1)
        total_e = total_profiles * sum(shape['extrusion'])
        if total_e > self.max_extrusion: raise ValueError('planned filament %.1f exceeds max_total_extrusion' % total_e)
        if total_profiles > 1000: raise ValueError('too many profiles')
        apply = p('APPLY', 1, 0, 1)
        if apply != int(apply): raise ValueError('APPLY must be 0 or 1')
        return dict(coarse=coarse, step=step, fine=fine, repeats=int(repeats), warmups=int(warmups), apply=bool(apply),
            accel=accel, shape=shape, x0=x0, total_e_bound=total_e,
            settle=p('SETTLE', 1., .25, 10), tail=p('TAIL', .6, .4, 5),
            soak=p('SOAK', 10., 0, 120), temperature=p('NOZZLE_TEMP', cfg['target'], cfg['min_extrude_temp'], cfg['max_temp'] - 1),
            temp_tolerance=p('TEMP_TOLERANCE', 2., .1, 10),
            smooth=p('SMOOTH_TIME', cfg['smooth_time'], .001, .2),
            max_relative_mad=p('MAX_REL_MAD', .25, 0, 1),
            max_seconds=p('MAX_SECONDS', 900., 30, 3600))

    def _write(self, addr, value): self.sensor.i2c.i2c_write([addr, value])
    def _read(self, addr, length): return bytes(self.sensor.i2c.i2c_read([addr], length)['response'])

    def _deadline(self):
        if self.printer.is_shutdown(): raise RuntimeError('printer shutdown')
        if self.reactor.monotonic() > self.deadline: raise RuntimeError('PA calibration time budget exceeded')

    def _profile(self, advance, plan, capture=True):
        self._deadline()
        self._run('SET_PRESSURE_ADVANCE ADVANCE=%.8f SMOOTH_TIME=%.6f' % (advance, plan['smooth']))
        self.toolhead.dwell(plan['settle']); self.toolhead.wait_moves()
        start_seq = 0
        if capture:
            self.window_id = (self.window_id + 1) & 65535
            self._write(108, self.window_id & 255); self._write(109, self.window_id >> 8)
            self._write(110, 1)
            start_seq = self.sensor.i2c.sample_seq
        # Preserve actual stationary Y/Z; only virtual X and physical E change.
        pos = self.toolhead.get_position(); pos[0] = plan['x0']
        self.toolhead.set_position(pos)
        for length, amount, speed in zip(plan['shape']['lengths'], plan['shape']['extrusion'],
                (plan['shape']['low'], plan['shape']['high'], plan['shape']['low'])):
            pos = list(pos); pos[0] += length; pos[3] += amount
            self.toolhead.move(pos, speed)
        self.toolhead.wait_moves()
        self.toolhead.dwell(plan['tail']); self.toolhead.wait_moves()
        if not capture: return None
        self._write(110, 2)
        data = self._read(108, 32)
        ident, state, count, tick, res, lk, rk, hk, ha, seq = struct.unpack('<HBBIiiiiiI', data)
        if ident != self.window_id or state != 2 or count != 1:
            raise ValueError('PA %.6f window %d: expected one waveform, got id=%d state=%d events=%d' %
                             (advance, self.window_id, ident, state, count))
        if not 0 < ((seq - start_seq) & 0xffffffff) < 0x80000000:
            raise ValueError('waveform predates measurement window')
        if res < 0 or lk <= 0 or rk <= 0: raise ValueError('invalid waveform features')
        temp, _ = self.heater.get_temp(self.reactor.monotonic())
        if abs(temp - plan['temperature']) > plan['temp_tolerance']:
            raise ValueError('nozzle temperature drift during measurement')
        point = dict(id=ident, advance=advance, metrics=[res, lk, rk, hk, ha],
                     score=res + abs(ha), tick=tick, sample=seq, temperature=temp)
        logging.info('bdp_pa_point %s', json.dumps(point, sort_keys=True))
        self.result['measurements'].append(point)
        self._deadline()
        return point['score']

    def _sweep(self, candidates, plan, gcmd):
        records = {pa: [] for pa in candidates}
        # Alternate sweep direction so each PA is sampled at different times.
        for repeat in range(plan['repeats']):
            for pa in (candidates if repeat % 2 == 0 else list(reversed(candidates))):
                records[pa].append(self._profile(pa, plan))
            gcmd.respond_info('PA sweep %d/%d complete' % (repeat + 1, plan['repeats']))
        return choose(records, plan['repeats'], plan['max_relative_mad'])

    def cmd_CALIBRATE(self, gcmd):
        if self.running: raise gcmd.error('PA calibration already running')
        self.result = dict(state='preflight', accepted=False, measurements=[])
        self.toolhead = self.printer.lookup_object('toolhead')
        self.sensor = self.printer.lookup_object(self.sensor_name)
        self.heater = self.toolhead.get_extruder().get_heater()
        status = self.toolhead.get_status(self.reactor.monotonic())
        settings = self.printer.lookup_object('configfile').get_status(self.reactor.monotonic())['settings']
        try:
            if not self.sensor.usb_protocol or self.sensor.allow_legacy_pa:
                raise ValueError('requires USB register transport with legacy_pa: False')
            if getattr(self.sensor.i2c, 'build', '') != 'bdp-usb-1.1.0':
                raise ValueError('candidate-tagged PA requires sensor firmware bdp-usb-1.1.0')
            if settings['printer']['kinematics'] not in ('corexy', 'cartesian'):
                raise ValueError('PA queue isolation supports CoreXY/Cartesian only')
            if len(self.toolhead.get_position()) != 4:
                raise ValueError('PA requires a single Cartesian extruder axis')
            if set(status['homed_axes']) != set('xyz') or self.toolhead.get_position()[2] < self.min_z:
                raise ValueError('home XYZ and raise nozzle to Z >= %.1f first' % self.min_z)
            if self.sensor.last_state: raise ValueError('sensor already in calibration')
            guard = self.printer.lookup_object('bdp_guard', None)
            if guard and guard.get_status(self.reactor.monotonic())['armed']: raise ValueError('disarm nozzle guard first')
            if self._read(57, 1)[0] & 1: raise ValueError('stop active load check first')
            stats = self.printer.lookup_object('print_stats', None)
            if stats and stats.get_status(self.reactor.monotonic())['state'] in ('printing', 'paused'):
                raise ValueError('run PA calibration between prints')
            kin = self.toolhead.get_kinematics()
            if not hasattr(kin, 'clear_homing_state'): raise ValueError('Klipper lacks required homing-state API')
            xy = [s for s in kin.get_steppers() if s.is_active_axis('x') or s.is_active_axis('y')]
            if len(xy) < 2: raise ValueError('could not identify XY steppers')
            if any(s.is_active_axis('z') or not hasattr(s, 'set_trapq') or not hasattr(s, 'get_mcu_position') for s in xy):
                raise ValueError('unsupported coupled XYZ motion queues')
            enable = self.printer.lookup_object('stepper_enable')
            if any(not enable.lookup_enable(s.get_name()).is_motor_enabled() for s in xy):
                raise ValueError('XY motors must already be enabled; home again first')
            cfg = dict(settings['extruder'])
            if self.toolhead.get_extruder().get_name() != 'extruder': raise ValueError('select primary extruder')
            old_pa = self.toolhead.get_extruder().get_status(self.reactor.monotonic())
            cfg.update(target=self.heater.get_temp(self.reactor.monotonic())[1], smooth_time=old_pa['smooth_time'])
            plan = self._plan(gcmd.get_command_parameters(), status, cfg)
            if 'minimum_cruise_ratio' not in status: raise ValueError('requires minimum_cruise_ratio Klipper API')
        except (ValueError, KeyError) as exc:
            self.result.update(state='failed', error=str(exc))
            raise gcmd.error(str(exc))
        self.running = True
        self.result = dict(state='running', accepted=False, measurements=[], plan=plan)
        self.deadline = self.reactor.monotonic() + plan['max_seconds']
        saved_position = self.toolhead.get_position()
        detached = []; saved_counts = {}; saved_gcode = False; selected = None; failure = None; cleanup_errors = []
        self.sensor.last_state = 1
        try:
            self.toolhead.wait_moves()
            saved_position = self.toolhead.get_position()
            self._run('SAVE_GCODE_STATE NAME=_bdp_pa_controller'); saved_gcode = True
            self.printer.lookup_object('heaters').set_temperature(self.heater, plan['temperature'], wait=True)
            if not self.heater.can_extrude: raise ValueError('nozzle not ready to extrude')
            self.toolhead.dwell(plan['soak']); self.toolhead.wait_moves(); self._deadline()
            self._run('SET_VELOCITY_LIMIT ACCEL=%.6f MINIMUM_CRUISE_RATIO=0' % plan['accel'])
            enable = self.printer.lookup_object('stepper_enable')
            self.toolhead.flush_step_generation()
            for stepper in xy:
                tracking = enable.lookup_enable(stepper.get_name())
                tracking.motor_enable(self.toolhead.get_last_move_time())
                saved_counts[stepper] = stepper.get_mcu_position()
                detached.append((stepper, stepper.set_trapq(None)))
            self.toolhead.dwell(.1); self.toolhead.wait_moves()
            self._write(110, 0); self._write(48, 7); self._write(49, 0)
            gcmd.respond_info('PA: %d repeats; %.2f mm3/s; filament budget <= %.1f mm; XY held stationary' %
                             (plan['repeats'], plan['shape']['volumetric'], plan['total_e_bound']))
            for _ in range(plan['warmups']): self._profile((plan['coarse'][0] + plan['coarse'][-1]) / 2, plan, False)
            coarse = self._sweep(plan['coarse'], plan, gcmd)
            start = max(plan['coarse'][0], coarse['advance'] - plan['step'])
            end = min(plan['coarse'][-1], coarse['advance'] + plan['step'])
            fine = self._sweep(grid(start, end, plan['fine']), plan, gcmd)
            self.result.update(coarse=coarse, fine=fine)
            selected = fine['advance']
        except Exception as exc:
            logging.exception('bdpressure PA failed'); failure = str(exc)
        finally:
            # Each restoration is independent: one failed USB command must never
            # prevent reconnecting XY queues or restoring prior PA/motion limits.
            def attempt(name, callback):
                try: callback()
                except Exception as exc: cleanup_errors.append('%s: %s' % (name, exc))
            if not self.printer.is_shutdown():
                attempt('drain', self.toolhead.wait_moves)
                attempt('window', lambda: self._write(110, 0))
                attempt('probe mode', lambda: self._write(48, 2))
                attempt('probe threshold', lambda: self._write(50, self.sensor.thrhold))
                if detached:
                    def restore_xyz():
                        pos = self.toolhead.get_position()
                        pos[:3] = saved_position[:3]  # preserve physical extrusion progress
                        self.toolhead.set_position(pos)
                    attempt('real coordinates', restore_xyz)
                    def verify_counts():
                        for stepper, count in saved_counts.items():
                            if stepper.get_mcu_position() != count:
                                raise RuntimeError('unexpected generated XY steps on ' + stepper.get_name())
                    attempt('XY step counts', verify_counts)
                if any(e.startswith(('drain:', 'real coordinates:', 'XY step counts:')) for e in cleanup_errors):
                    self.printer.invoke_shutdown('PA cleanup could not drain/restore virtual motion')
            for stepper, trapq in detached:
                attempt('XY queue ' + stepper.get_name(), lambda s=stepper, q=trapq: s.set_trapq(q))
            if any(e.startswith('XY queue ') for e in cleanup_errors):
                self.printer.invoke_shutdown('PA cleanup could not reconnect XY motion queues')
            if cleanup_errors or self.printer.is_shutdown():
                attempt('invalidate XY', lambda: self.toolhead.get_kinematics().clear_homing_state('xy'))
            self.sensor.last_state = 0
            if not self.printer.is_shutdown():
                attempt('PA restore', lambda: self._run('SET_PRESSURE_ADVANCE ADVANCE=%.8f SMOOTH_TIME=%.6f' %
                                                       (old_pa['pressure_advance'], old_pa['smooth_time'])))
                attempt('limits', lambda: self._run('SET_VELOCITY_LIMIT VELOCITY=%.6f ACCEL=%.6f MINIMUM_CRUISE_RATIO=%.6f SQUARE_CORNER_VELOCITY=%.6f' %
                    (status['max_velocity'], status['max_accel'], status['minimum_cruise_ratio'], status['square_corner_velocity'])))
                attempt('heater target', lambda: self.printer.lookup_object('heaters').set_temperature(self.heater, cfg['target']))
                if saved_gcode:
                    attempt('G-code coordinates', self.printer.lookup_object('gcode_move').reset_last_position)
                    attempt('G-code state', lambda: self._run('RESTORE_GCODE_STATE NAME=_bdp_pa_controller MOVE=0'))
            self.running = False
        if failure or cleanup_errors or selected is None or self.printer.is_shutdown():
            self.result.update(state='failed', accepted=False, error=failure, cleanup_errors=cleanup_errors)
            raise gcmd.error('PA not accepted; previous PA retained when recovery succeeded. %s %s' % (failure or '', '; '.join(cleanup_errors)))
        # Apply only AFTER every cleanup step has succeeded.
        try:
            if plan['apply']:
                self._run('SET_PRESSURE_ADVANCE ADVANCE=%.8f SMOOTH_TIME=%.6f' % (selected, plan['smooth']))
        except Exception:
            self.result.update(state='failed', accepted=False, error='could not apply selected PA')
            self._run('SET_PRESSURE_ADVANCE ADVANCE=%.8f SMOOTH_TIME=%.6f' %
                      (old_pa['pressure_advance'], old_pa['smooth_time']))
            raise
        self.result.update(state='complete', accepted=True, applied=plan['apply'], advance=selected, smooth_time=plan['smooth'])
        logging.info('bdp_pa_result %s', json.dumps(self.result, sort_keys=True))
        gcmd.respond_info('PA accepted: %.6f (median score %.2f, MAD %.2f, near-best band %.6f..%.6f)' %
            (selected, fine['score'], fine['mad'], fine['plateau'][0], fine['plateau'][1]) +
            ('' if plan['apply'] else ' [measured only; previous PA retained]'))


def load_config(config): return BDPressureCalibrate(config)
