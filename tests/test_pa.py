import importlib.util
import math
import pathlib
import subprocess
import tempfile
import re
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
pkg = types.ModuleType('pa_test'); pkg.__path__ = []
sys.modules['pa_test'] = pkg

def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'klipper' / file)
    obj = importlib.util.module_from_spec(spec); sys.modules[name] = obj
    spec.loader.exec_module(obj); return obj

maths = load('pa_test.bdpressure_pa_math', 'bdpressure_pa_math.py')
controller = load('pa_test.bdpressure_calibrate', 'bdpressure_calibrate.py')

class MathTests(unittest.TestCase):
    def test_native_waveforms_windows_and_bounds(self):
        with tempfile.TemporaryDirectory() as temp:
            executable = pathlib.Path(temp) / 'pa-native'
            subprocess.run(['gcc', '-O1', '-std=c11', '-Wall', '-Wextra', '-Werror',
                '-I' + str(ROOT / 'tests/pa_stubs'), '-I' + str(ROOT / 'firmware_src/Core/Inc'),
                str(ROOT / 'tests/test_pa_native.c'), str(ROOT / 'firmware_src/Core/Src/pa.c'),
                str(ROOT / 'firmware_src/Core/Src/bdp_pa_window.c'), str(ROOT / 'firmware_src/Core/Src/bdp_format.c'),
                '-o', str(executable)], check=True)
            subprocess.run([str(executable)], check=True)
    def test_grid(self):
        self.assertEqual(len(maths.grid(0, .1, .01)), 11)
        for args in ((0, .1, 0), (0, .1, .03), (0, float('nan'), .01), (0, .1, .1)):
            with self.assertRaises(ValueError): maths.grid(*args)
    def test_flow_scaling_and_travel(self):
        for nozzle in (.2, .4, .8, 1.2):
            for filament in (1.75, 2.85):
                p = maths.profile(nozzle, 1.1, 25, .8, 650, 110, 4000, filament)
                self.assertLessEqual(p['volumetric'], 20.00001)
                self.assertLessEqual(sum(p['lengths']), 110.00001)
                volume = sum(p['extrusion']) * math.pi * filament**2 / 4
                self.assertAlmostEqual(volume, p['e_per_mm'] * sum(p['lengths']) * math.pi * filament**2 / 4)
    def curve(self):
        return {round(i * .01, 2): [20 + 10000 * (i * .01 - .05)**2] * 3 for i in range(11)}
    def test_robust_choice(self):
        records = self.curve(); records[.05] = [20, 20, 500]
        result = maths.choose(records, 3)
        self.assertEqual(result['advance'], .05)
    def test_reject_flat_boundary_missing_and_noisy(self):
        for records in (
            {p: [10] * 3 for p in self.curve()},
            {p: [100 * p] * 3 for p in self.curve()},
            {p: [score[0], score[0] * 2, score[0] * 3] for p, score in self.curve().items()},
            {p: values[:2] for p, values in self.curve().items()}):
            with self.assertRaises(ValueError): maths.choose(records, 3)
    def test_separate_minima_rejected(self):
        records = {i / 100: [100] * 3 for i in range(11)}
        records[.03] = records[.07] = [10] * 3
        with self.assertRaisesRegex(ValueError, 'separated'): maths.choose(records, 3)

class Reactor:
    def __init__(self): self.now = 0
    def monotonic(self): return self.now
class Stepper:
    def __init__(self, world, name): self.world = world; self.name = name; self.queue = object()
    def get_name(self): return self.name
    def get_mcu_position(self): return 1 if self.world.inject_count and self.queue is None else 0
    def is_active_axis(self, axis): return axis in 'xy'
    def set_trapq(self, q):
        if q is not None and self.world.fail_queue: raise RuntimeError('queue restore injected failure')
        old, self.queue = self.queue, q
        self.world.events.append(('queue', self.name, q is not None)); return old
class Kin:
    def __init__(self, world):
        self.world = world; self.steppers = [Stepper(world, 'stepper_x'), Stepper(world, 'stepper_y')]
    def get_steppers(self): return self.steppers
    def clear_homing_state(self, axes): self.world.cleared = axes
class Heater:
    can_extrude = True
    def __init__(self): self.target = 200.; self.temp = 210.
    def get_temp(self, t): return self.temp, self.target
class Extruder:
    def __init__(self, world): self.world = world
    def get_heater(self): return self.world.heater
    def get_status(self, t): return {'pressure_advance': self.world.pa, 'smooth_time': self.world.smooth}
    def get_name(self): return 'extruder'
class Toolhead:
    def __init__(self, world): self.world = world; self.pos = [166., 65., 10., 0.]
    def get_status(self, t):
        return dict(self.world.limits, homed_axes='xyz', axis_minimum=[0, 0, 0], axis_maximum=[327, 145, 158])
    def get_position(self): return list(self.pos)
    def set_position(self, pos):
        if self.world.fail_coordinates and pos[:3] == [166, 65, 10]: raise RuntimeError('coordinate restore injected failure')
        self.pos = list(pos); self.world.events.append(('position', list(pos)))
    def get_extruder(self): return Extruder(self.world)
    def get_kinematics(self): return self.world.kin
    def get_last_move_time(self): return self.world.reactor.now
    def flush_step_generation(self): pass
    def wait_moves(self):
        if self.world.fail_drain: raise RuntimeError('drain injected failure')
    def dwell(self, delay): self.world.reactor.now += delay
    def move(self, pos, speed):
        if any(s.queue is not None for s in self.world.kin.steppers): self.world.physical_xy_moves += 1
        distance = abs(pos[0] - self.pos[0]); self.world.reactor.now += distance / speed
        self.pos = list(pos)
class Bus:
    build = 'bdp-usb-1.1.0'
    def __init__(self, world):
        self.world = world; self.sample_seq = 100; self.ident = 0; self.mode = 2
        self.window = b''; self.point = 0
    def i2c_write(self, data):
        addr, value = data; self.sample_seq += 100
        if addr == 48: self.mode = value
        if addr == 108: self.ident = (self.ident & 0xff00) | value
        if addr == 109: self.ident = (self.ident & 255) | (value << 8)
        if addr == 110 and value == 2:
            self.point += 1
            if self.world.fail_capture:
                self.world.fail_drain = self.world.inject_drain
                raise RuntimeError('capture injected failure')
            score = round(20 + 100000 * (self.world.pa - .046)**2)
            count = self.world.event_count
            seq = self.sample_seq if not self.world.stale else 0
            import struct
            self.window = struct.pack('<HBBIiiiiiI', self.ident, 2, count, 1000, score, 1, 1, 0, 0, seq)
    def i2c_read(self, write, length):
        if write[0] == 57: return {'response': b'\0'}
        return {'response': self.window}
class Tracking:
    def __init__(self, world): self.world = world
    def motor_enable(self, when): self.world.events.append(('enable',))
    def is_motor_enabled(self): return True
class World:
    command_error = RuntimeError
    def __init__(self):
        self.reactor = Reactor(); self.heater = Heater(); self.pa = .042; self.smooth = .04
        self.limits = dict(max_velocity=650., max_accel=10000., minimum_cruise_ratio=.5, square_corner_velocity=5.)
        self.original_limits = dict(self.limits)
        self.events = []; self.shutdown = None; self.cleared = None; self.physical_xy_moves = 0
        self.fail_capture = self.fail_drain = self.inject_drain = self.fail_coordinates = self.fail_queue = self.stale = False
        self.event_count = 1; self.inject_count = False
        self.kin = Kin(self); self.toolhead = Toolhead(self); self.bus = Bus(self)
        self.sensor = types.SimpleNamespace(usb_protocol=True, allow_legacy_pa=False, last_state=0, i2c=self.bus, thrhold=3)
        self.commands = []
    def get_reactor(self): return self.reactor
    def is_shutdown(self): return self.shutdown is not None
    def invoke_shutdown(self, msg): self.shutdown = msg
    def lookup_object(self, name, default=None):
        cfg = dict(nozzle_diameter=.4, filament_diameter=1.75, min_extrude_temp=170, max_temp=300)
        objects = {
            'gcode': self, 'toolhead': self.toolhead, 'bdpressure bd_pa': self.sensor,
            'configfile': types.SimpleNamespace(get_status=lambda t: {'settings': {'printer': {'kinematics': 'corexy'}, 'extruder': cfg}}),
            'heaters': types.SimpleNamespace(set_temperature=self.set_temperature),
            'gcode_move': types.SimpleNamespace(reset_last_position=lambda: None),
            'stepper_enable': types.SimpleNamespace(lookup_enable=lambda name: Tracking(self)),
        }
        return objects.get(name, default)
    def set_temperature(self, heater, target, wait=False):
        heater.target = target
        if wait: heater.temp = target
    def register_command(self, *args): pass
    def run_script_from_command(self, command):
        self.commands.append(command)
        values = {key: float(value) for key, value in re.findall(r'(\w+)=([-+0-9.]+)', command)}
        if command.startswith('SET_PRESSURE_ADVANCE'):
            self.pa = values['ADVANCE']; self.smooth = values['SMOOTH_TIME']
        if command.startswith('SET_VELOCITY_LIMIT'):
            mapping = {'ACCEL': 'max_accel', 'VELOCITY': 'max_velocity', 'MINIMUM_CRUISE_RATIO': 'minimum_cruise_ratio', 'SQUARE_CORNER_VELOCITY': 'square_corner_velocity'}
            for key, value in values.items(): self.limits[mapping[key]] = value
class Config:
    def __init__(self, world): self.world = world
    def get_printer(self): return self.world
    def get(self, key, default): return default
    def getfloat(self, key, default, **kw): return default
class Command:
    error = RuntimeError
    def __init__(self, **params):
        self.params = dict(CONFIRM='1', NOZZLE_TEMP='210'); self.params.update(params)
        self.messages = []
    def get_command_parameters(self): return self.params
    def respond_info(self, message): self.messages.append(message)

class ControllerTests(unittest.TestCase):
    def make(self):
        w = World(); c = controller.BDPressureCalibrate(Config(w)); return w, c
    def test_full_success_stationary_xy_and_restoration(self):
        w, c = self.make(); c.cmd_CALIBRATE(Command())
        self.assertTrue(c.result['accepted']); self.assertAlmostEqual(w.pa, .046)
        self.assertEqual(w.physical_xy_moves, 0)
        self.assertEqual(w.toolhead.pos[:3], [166, 65, 10]); self.assertGreater(w.toolhead.pos[3], 0)
        self.assertEqual(w.limits, w.original_limits); self.assertEqual(w.heater.target, 200)
        self.assertEqual(w.bus.mode, 2); self.assertFalse(w.sensor.last_state)
        self.assertTrue(all(s.queue is not None for s in w.kin.steppers))
        self.assertTrue(w.commands[-1].startswith('SET_PRESSURE_ADVANCE'))
        self.assertFalse(any('G28' in x or 'SET_KINEMATIC_POSITION' in x for x in w.commands))
    def test_capture_failure_restores_previous_pa(self):
        w, c = self.make(); w.fail_capture = True
        with self.assertRaisesRegex(RuntimeError, 'not accepted'): c.cmd_CALIBRATE(Command())
        self.assertEqual(w.pa, .042); self.assertFalse(c.result['accepted'])
        self.assertEqual(w.toolhead.pos[:3], [166, 65, 10]); self.assertEqual(w.physical_xy_moves, 0)
        self.assertTrue(all(s.queue is not None for s in w.kin.steppers)); self.assertFalse(c.running)
        self.assertEqual(w.limits, w.original_limits); self.assertEqual(w.heater.target, 200)
    def test_multiple_missing_and_stale_events_fail(self):
        for count, stale in ((0, False), (2, False), (1, True)):
            w, c = self.make(); w.event_count = count; w.stale = stale
            with self.assertRaises(RuntimeError): c.cmd_CALIBRATE(Command())
            self.assertEqual(w.pa, .042); self.assertFalse(c.result['accepted'])
    def test_drain_failure_shutdown_before_reconnect(self):
        w, c = self.make(); w.fail_capture = True; w.inject_drain = True
        with self.assertRaises(RuntimeError): c.cmd_CALIBRATE(Command())
        self.assertIn('drain/restore', w.shutdown); self.assertEqual(w.cleared, 'xy')
    def test_coordinate_failure_shutdown(self):
        w, c = self.make(); w.fail_capture = True; w.fail_coordinates = True
        with self.assertRaises(RuntimeError): c.cmd_CALIBRATE(Command())
        self.assertIn('drain/restore', w.shutdown)
    def test_queue_reconnect_failure_shutdown(self):
        w, c = self.make(); w.fail_capture = True; w.fail_queue = True
        with self.assertRaises(RuntimeError): c.cmd_CALIBRATE(Command())
        self.assertIn('reconnect', w.shutdown)
    def test_preflight_changes_nothing(self):
        for params in ({'STEP': 'nan'}, {'REPEATS': '2'}, {'FINE_STEP': '.0001'}, {'NOZZLE_TEMP': '0'}, {'ACC_WALL': '100000'}, {'TRAVEL_SPEED': '300'}):
            w, c = self.make()
            with self.assertRaises(RuntimeError): c.cmd_CALIBRATE(Command(**params))
            self.assertEqual(w.pa, .042); self.assertFalse(w.commands)
            self.assertTrue(all(s.queue is not None for s in w.kin.steppers))
    def test_old_firmware_rejected_before_heating(self):
        w, c = self.make(); w.bus.build = 'bdp-usb-1.0.0'
        with self.assertRaisesRegex(RuntimeError, '1.1.0'): c.cmd_CALIBRATE(Command())
        self.assertEqual(w.heater.target, 200)
    def test_generated_xy_steps_force_shutdown(self):
        w, c = self.make(); w.fail_capture = True; w.inject_count = True
        with self.assertRaises(RuntimeError): c.cmd_CALIBRATE(Command())
        self.assertIn('drain/restore', w.shutdown)
        self.assertTrue(any('XY step counts' in x for x in c.result['cleanup_errors']))
    def test_success_preserves_requested_smoothing(self):
        w, c = self.make(); c.cmd_CALIBRATE(Command(SMOOTH_TIME='.02'))
        self.assertTrue(c.result['accepted']); self.assertEqual(w.smooth, .02)
    def test_time_budget_failure_restores_state(self):
        w, c = self.make()
        with self.assertRaisesRegex(RuntimeError, 'time budget'): c.cmd_CALIBRATE(Command(MAX_SECONDS='30'))
        self.assertEqual(w.pa, .042); self.assertEqual(w.limits, w.original_limits)
    def test_measure_only_does_not_apply_result(self):
        w, c = self.make(); c.cmd_CALIBRATE(Command(APPLY='0'))
        self.assertTrue(c.result['accepted']); self.assertFalse(c.result['applied'])
        self.assertEqual(w.pa, .042); self.assertEqual(w.smooth, .04)
    def test_low_clearance_rejected(self):
        w, c = self.make(); w.toolhead.pos[2] = 2
        with self.assertRaisesRegex(RuntimeError, 'raise nozzle'): c.cmd_CALIBRATE(Command())

if __name__ == '__main__': unittest.main(verbosity=2)
