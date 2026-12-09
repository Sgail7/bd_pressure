import binascii
import contextlib
import ctypes
import importlib.util
import pathlib
import os
import random
import struct
import subprocess
import sys
import types
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj
usb = module('bdpressure_usb', ROOT / 'klipper/bdpressure_usb.py')
guard_mod = module('bdp_guard', ROOT / 'klipper/bdp_guard.py')
check_mod = module('bdpressure_check', ROOT / 'klipper/bdpressure_check.py')
# Load actual main driver with only unrelated Klipper imports stubbed.
pkg = types.ModuleType('bdp_test'); pkg.__path__ = []
sys.modules['bdp_test'] = pkg
sys.modules['bdp_test.bus'] = types.ModuleType('bus')
sys.modules['bdp_test.filament_switch_sensor'] = types.ModuleType('filament_switch_sensor')
sys.modules['bdp_test.bdpressure_usb'] = usb
driver_mod = module('bdp_test.bdpressure', ROOT / 'klipper/bdpressure.py')

class Firmware:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        so = pathlib.Path(self.tmp.name) / 'parser.so'
        subprocess.run(['gcc', '-shared', '-fPIC', '-std=c11', '-Wall', '-Wextra', '-Werror',
                        '-I' + str(ROOT / 'firmware_src/Core/Inc'),
                        str(ROOT / 'firmware_src/Core/Src/bdp_usb.c'),
                        str(ROOT / 'firmware_src/Core/Src/bdp_format.c'),
                        str(ROOT / 'tests/protocol_harness.c'), '-o', str(so)], check=True)
        self.lib = ctypes.CDLL(str(so))
        self.lib.feed.argtypes = [ctypes.c_char_p]
        self.lib.feed.restype = ctypes.c_char_p
    def feed(self, data): return self.lib.feed(data)

class Reactor:
    NEVER = 1e30
    def __init__(self): self.now = 0.; self.timers = []
    def mutex(self): return contextlib.nullcontext()
    def monotonic(self): return self.now
    def pause(self, until): self.now = until
    def register_timer(self, cb, when):
        self.timers.append(cb); return cb
    def unregister_timer(self, cb): self.timers.remove(cb)
class Printer:
    command_error = RuntimeError
    def __init__(self):
        self.reactor = Reactor(); self.events = {}; self.shutdown = None
    def get_reactor(self): return self.reactor
    def register_event_handler(self, event, cb): self.events[event] = cb
    def is_shutdown(self): return self.shutdown is not None
    def invoke_shutdown(self, msg): self.shutdown = msg
class Serial:
    def __init__(self, fw):
        self.fw = fw; self.pending = b''; self.closed = False; self.silent = False
        self.corrupt = False; self.fragment = 3; self.inject = b''; self.writes = []
    def write(self, data):
        self.writes.append(data)
        if not self.silent:
            reply = self.fw.feed(data)
            if self.corrupt: reply = reply.replace(b'*', b'*0', 1)
            self.pending += self.inject + reply
            self.inject = b''
        return len(data)
    def read(self, n):
        data, self.pending = self.pending[:self.fragment], self.pending[self.fragment:]
        return data
    def close(self): self.closed = True
class Config:
    def __init__(self, printer): self.printer = printer
    def get_printer(self): return self.printer
    def get(self, key, default=None): return default
    def getchoice(self, key, choices, default): return choices[default]
    def getint(self, key, default, **kw): return default
    def getfloat(self, key, default, **kw): return default
class GCode:
    def register_command(self, *args, **kw): pass
class Command:
    error = RuntimeError
    def __init__(self, **params): self.params = params; self.messages = []
    def get(self, key, default=None): return self.params.get(key, default)
    def respond_info(self, msg): self.messages.append(msg)

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fw = Firmware()
        cls.fw.feed(usb.frame_request(0, 'V'))
    @classmethod
    def tearDownClass(cls): cls.fw.tmp.cleanup()
    def bridge(self):
        printer = Printer(); ser = Serial(self.fw)
        bus = usb.USBRegisterBus(printer, ser, timeout=.05)
        bus.connect()
        return printer, ser, bus
    def test_reset_requires_new_handshake(self):
        fresh = Firmware()
        reply = usb.parse_reply(fresh.feed(usb.frame_request(1, 'R', 54, 2)).strip())
        self.assertEqual(reply[1], 5)
        fresh.feed(usb.frame_request(2, 'V'))
        reply = usb.parse_reply(fresh.feed(usb.frame_request(3, 'R', 54, 2)).strip())
        self.assertEqual(reply[1], 0)
        fresh.tmp.cleanup()
    def test_installer_backup_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            home = pathlib.Path(temp); extras = home / 'klipper/klippy/extras'; extras.mkdir(parents=True)
            (extras / 'bdpressure.py').write_text('original driver')
            target = home / 'original_guard.py'; target.write_text('original guard')
            (extras / 'bdp_guard.py').symlink_to(target)
            fakebin = home / 'bin'; fakebin.mkdir()
            systemctl = fakebin / 'systemctl'; systemctl.write_text('#!/bin/sh\nexit 3\n'); systemctl.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=str(fakebin) + ':' + os.environ['PATH'])
            subprocess.run(['bash', str(ROOT / 'klipper/install-usb.sh'), str(home / 'klipper')], env=env, check=True, capture_output=True)
            self.assertTrue((extras / 'bdpressure_usb.py').is_symlink())
            backup = next((home / 'bdp_usb_driver_backups').iterdir())
            self.assertEqual((backup / 'bdp_guard.py.content').read_text(), 'original guard')
            subprocess.run(['bash', str(ROOT / 'klipper/restore-usb.sh'), str(home / 'klipper'), str(backup)], env=env, check=True, capture_output=True)
            self.assertEqual((extras / 'bdpressure.py').read_text(), 'original driver')
            self.assertEqual((extras / 'bdp_guard.py').resolve(), target)
            self.assertFalse((extras / 'bdpressure_usb.py').exists())
            systemctl.write_text('#!/bin/sh\nexit 0\n')
            result = subprocess.run(['bash', str(ROOT / 'klipper/install-usb.sh'), str(home / 'klipper')], env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
    def test_native_uart_rings_and_baseline_clock(self):
        with tempfile.TemporaryDirectory() as temp:
            executable = pathlib.Path(temp) / 'uart-test'
            subprocess.run(['gcc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                '-I' + str(ROOT / 'tests/uart_stubs'), '-I' + str(ROOT / 'firmware_src/Core/Inc'),
                str(ROOT / 'tests/test_uart_native.c'), str(ROOT / 'firmware_src/Core/Src/iousart.c'),
                '-o', str(executable)], check=True)
            subprocess.run([str(executable)], check=True)
    def test_crc_known_vector(self):
        self.fw.lib.bdp_crc16.restype = ctypes.c_uint16
        self.assertEqual(self.fw.lib.bdp_crc16(b'123456789', 9), 0x29b1)
    def test_real_parser_roundtrip(self):
        for length in range(1, 33):
            packet = usb.frame_request(0x1234, 'R', 54, length)
            reply = usb.parse_reply(self.fw.feed(packet).strip())
            self.assertEqual(reply[:4], (0x1234, 0, 1234, 5678))
            self.assertEqual(len(reply[4]), length)
        reply = usb.parse_reply(self.fw.feed(usb.frame_request(1, 'V')).strip())
        self.assertEqual(reply[4], b'bdp-usb-1.1.0')
    def test_crc_corruption_never_writes(self):
        packet = usb.frame_request(1, 'W', 56, 1, b'\1')
        before = self.fw.lib.write_count()
        for pos in range(1, len(packet) - 1):
            corrupt = bytearray(packet); corrupt[pos] ^= 1
            self.fw.feed(bytes(corrupt))
        self.assertEqual(self.fw.lib.write_count(), before)
    def test_bad_shape_with_valid_crc(self):
        before = self.fw.lib.write_count()
        for body in (b'0001W3802FF', b'0001R0021', b'0001X0000', b'0001W3801GG'):
            packet = b'@' + body + ('*%04X;' % binascii.crc_hqx(body, 0xffff)).encode()
            reply = usb.parse_reply(self.fw.feed(packet).strip())
            self.assertEqual(reply[1], 1)
        self.assertEqual(self.fw.lib.write_count(), before)
    def test_fragmentation_and_overflow_resync(self):
        packet = usb.frame_request(3, 'R', 54, 2)
        output = b''.join(self.fw.feed(bytes([c])) for c in packet)
        self.assertEqual(usb.parse_reply(output.strip())[0], 3)
        self.assertEqual(self.fw.feed(b'@' + b'A' * 100 + b';'), b'')
        self.assertIsNotNone(usb.parse_reply(self.fw.feed(packet).strip()))
        rng = random.Random(31)
        before = self.fw.lib.write_count()
        for _ in range(500):
            junk = bytes(rng.choice(b'xyzXYZ0123@*') for i in range(rng.randrange(1, 120))) + b';'
            self.fw.feed(junk)
        self.assertEqual(self.fw.lib.write_count(), before)
    def test_write_and_denied_write(self):
        reply = usb.parse_reply(self.fw.feed(usb.frame_request(4, 'W', 56, 1, b'\1')).strip())
        self.assertEqual(reply[1], 0)
        reply = usb.parse_reply(self.fw.feed(usb.frame_request(4, 'W', 0, 1, b'\1')).strip())
        self.assertEqual(reply[1], 2)
    def test_bounded_formatter(self):
        for n in (0, 1, -1, 2147483647, -2147483648):
            out = ctypes.create_string_buffer(16)
            self.fw.lib.format_int(out, 16, n)
            self.assertEqual(out.value, str(n).encode())
        out = ctypes.create_string_buffer(2)
        self.assertEqual(self.fw.lib.format_int(out, 2, 100), -1)
    def test_driver_fragmented_legacy_and_stray(self):
        p, ser, bus = self.bridge()
        stale = self.fw.feed(usb.frame_request(999, 'R', 54, 2))
        ser.inject = b'Endstop mode\n6000;\n' + stale
        self.assertEqual(len(bus.i2c_read([54], 18)['response']), 18)
        self.assertEqual(bus.stray_frames, 1)
    def test_timeout_no_write_retry(self):
        p, ser, bus = self.bridge(); ser.silent = True
        count = len(ser.writes)
        with self.assertRaisesRegex(RuntimeError, 'timeout'): bus.i2c_write([56, 1])
        self.assertEqual(len(ser.writes), count + 1)
    def test_corrupt_reply_rejected(self):
        p, ser, bus = self.bridge(); ser.corrupt = True
        with self.assertRaisesRegex(RuntimeError, 'timeout'): bus.i2c_read([54], 2)
        self.assertGreater(bus.bad_frames, 0)
    def test_freshness_reset_and_wrap(self):
        p, ser, bus = self.bridge()
        bus.check_guard_freshness()
        with self.assertRaisesRegex(RuntimeError, 'stale'): bus.check_guard_freshness()
        bus.reset_guard_freshness(); bus.sample_seq = 0xfffffffe; bus.sample_tick = 0xfffffffe
        bus.check_guard_freshness(); bus.sample_seq = bus.sample_tick = 2
        bus.check_guard_freshness()
        bus.sample_seq = bus.sample_tick = 1
        with self.assertRaisesRegex(RuntimeError, 'restarted'): bus.check_guard_freshness()
    def make_guard(self, bus, p):
        p.lookup_object = lambda name, default=None: GCode() if name == 'gcode' else None
        guard = guard_mod.BDPGuard(Config(p))
        guard.i2c = bus; guard.sensor = type('Sensor', (), {'last_state': 0})()
        guard.phase_mode = 'stop'; guard.phase = 'test'; guard.armed_until = 100
        return guard
    def test_guard_sensor_loss_shutdown(self):
        p, ser, bus = self.bridge(); guard = self.make_guard(bus, p)
        ser.silent = True
        with self.assertLogs(level='ERROR'): guard._poll(0)
        self.assertIn('unavailable or stale', p.shutdown)
    def test_guard_stale_data_shutdown(self):
        p, ser, bus = self.bridge(); guard = self.make_guard(bus, p)
        guard._poll(0); self.assertIsNone(p.shutdown)
        with self.assertLogs(level='ERROR'): guard._poll(.02)
        self.assertIn('unavailable or stale', p.shutdown)
    def test_guard_contact_shutdown(self):
        p, ser, bus = self.bridge(); guard = self.make_guard(bus, p)
        self.fw.lib.set_register(64, 40)
        guard.samples = 1; guard._poll(0)
        self.assertIn('nozzle touched', p.shutdown)
        self.fw.lib.set_register(64, 0)
    def test_guard_unavailable_arm_aborts(self):
        p, ser, bus = self.bridge(); guard = self.make_guard(bus, p)
        guard.i2c = None
        with self.assertRaisesRegex(RuntimeError, 'NOT armed'): guard.cmd_ARM(Command())
    def test_check_module_over_usb(self):
        p, ser, bus = self.bridge()
        p.lookup_object = lambda name, default=None: GCode() if name == 'gcode' else None
        check = check_mod.BDPressureCheck(Config(p))
        check.sensor = type('Sensor', (), {'i2c': bus})()
        self.fw.lib.set_register(54, 0xbd); self.fw.lib.set_register(55, 2)
        check.cmd_START(Command()); self.assertTrue(check.status['running'])
        check.cmd_STOP(Command()); self.assertTrue(check.status['available'])
        check.cmd_QUERY(Command())
        self.fw.lib.set_register(54, 0); self.fw.lib.set_register(55, 0)
    def test_ready_callback_never_touches_usb(self):
        sensor = driver_mod.BD_Pressure_Advance.__new__(driver_mod.BD_Pressure_Advance)
        sensor.usb_protocol = True
        sensor.printer = type('P', (), {'lookup_object': lambda self, name: object()})()
        sensor.read_register_address = lambda *a: (_ for _ in ()).throw(AssertionError('USB read during ready'))
        sensor.write_register = lambda *a: (_ for _ in ()).throw(AssertionError('USB write during ready'))
        sensor._handle_ready()
    def test_main_driver_register_routes(self):
        p, ser, bus = self.bridge()
        sensor = driver_mod.BD_Pressure_Advance.__new__(driver_mod.BD_Pressure_Advance)
        sensor.port = 'usb'; sensor.usb_protocol = True; sensor.i2c = bus; sensor.thrhold = 3
        sensor.printer = p; p.lookup_object = lambda name: object()
        sensor.last_state = 0
        # USB object has no usable legacy write/read path for these methods.
        sensor.set_probe_mode()
        self.assertEqual(bus.i2c_read([50], 1)['response'], bytes([3]))
        command = Command(); sensor.cmd_USB_INIT(command)
        self.assertIn('threshold=3', command.messages[0])
        sensor.cmd_reset_probe(Command())
        self.assertTrue(any(b'W3401' in packet for packet in ser.writes))
    def test_main_driver_stale_pa_rejected(self):
        sensor = driver_mod.BD_Pressure_Advance.__new__(driver_mod.BD_Pressure_Advance)
        sensor.port = 'usb'; sensor.usb_protocol = True; sensor.pa_sequence = 7
        sensor.gcode = Command(); sensor.PA_data = []
        sensor.read_register_address = lambda addr, count: struct.pack('<I', 7)
        sensor.read_register = lambda name, count: b'R:1,2,3,4,5\n'
        self.assertFalse(sensor.cmd_read(Command(VALUE='0.04')))
        self.assertEqual(sensor.PA_data, [])
    def test_main_driver_warmup_short_run(self):
        sensor = driver_mod.BD_Pressure_Advance.__new__(driver_mod.BD_Pressure_Advance)
        sensor.gcode = Command(); sensor.stop_pa = lambda gcmd: None
        for count in range(10):
            sensor.PA_data = [[i * .002, 1, 2, 3, 4, 5] for i in range(count)]
            sensor.cmd_stop(Command())
            self.assertEqual(len(sensor.PA_data), count)
    def test_physical_i2c_lock_api_preserved(self):
        class I2C:
            def i2c_read(self, *a): return {'response': b'\0\0'}
            def i2c_write(self, *a): return None
        wrapped = guard_mod.LockedI2C(I2C(), contextlib.nullcontext())
        self.assertEqual(wrapped.i2c_read([64], 2)['response'], b'\0\0')
        wrapped.i2c_write([52, 1])

if __name__ == '__main__': unittest.main(verbosity=2)
