#!/usr/bin/env python3
"""Real Klippy/file-output MCU with simulated USB pressure sensor and heater.
No hardware/serial devices are opened. Profiles go through real Klipper queues.
"""
import binascii
import os
import pathlib
import struct
import sys

ROOT = next((p for p in pathlib.Path(__file__).resolve().parents if (p/'vendor/klipper').exists()),pathlib.Path.cwd())
KLIPPER = pathlib.Path(os.environ.get('BDP_KLIPPER_DIR',str(ROOT/'vendor/klipper')))
force_n = 0.
virtual_flow = None
pressure_scale = 1.
sys.path.insert(0, str(KLIPPER / 'klippy'))
import serial
import klippy
from extras import heaters

printer = None
original_init = klippy.Printer.__init__
def printer_init(self, *args, **kwargs):
    global printer
    original_init(self, *args, **kwargs)
    printer = self
    self.register_event_handler('klippy:ready',virtual_ready)

def virtual_ready():
    gcode = printer.lookup_object('gcode')
    def assert_state(gcmd):
        toolhead = printer.lookup_object('toolhead')
        assert toolhead.get_position()[:3] == [166.,65.,10.]
        assert all(s.get_mcu_position() == 0 for s in toolhead.get_kinematics().get_steppers())
        state = printer.lookup_object('gcode_move').get_status(0)
        if gcmd.get_int('OVERRIDES',0):
            assert abs(state['speed_factor']-1.5)<1e-8
            assert abs(state['extrude_factor']-.8)<1e-8
            assert abs(state['gcode_position'].e-123.)<1e-6
            assert state['absolute_coordinates'] and not state['absolute_extrude']
            assert toolhead.get_extruder().get_heater().target_temp == 0
        pa = toolhead.get_extruder().get_status(0)['pressure_advance']
        assert abs(pa-gcmd.get_float('PA',.042))<1e-6
        gcmd.respond_info('Virtual state assertions passed')
    def set_force(gcmd):
        global force_n
        force_n = gcmd.get_float('FORCE_N',0.)
    def monitor_tick(gcmd):
        global virtual_flow,pressure_scale
        virtual_flow = gcmd.get_float('FLOW',8.)
        pressure_scale = gcmd.get_float('PRESSURE_SCALE',1.)
        report = printer.lookup_object('motion_report')
        original = report.get_status
        def live(t):
            data = dict(original(t)); data['live_extruder_velocity'] = virtual_flow/(3.141592653589793*1.75**2/4)
            return data
        report.get_status = live
        exp = printer.lookup_object('bdpressure_experiments')
        now = printer.get_reactor().monotonic()
        for n in range(gcmd.get_int('COUNT',25)): exp._monitor_poll(now+n*.1)
        report.get_status = original; virtual_flow = None; pressure_scale = 1.
    real_probe = printer.lookup_object('probe',None)
    class VirtualProbe:
        def __init__(self): self.index = 0; self.z = 0.
        def get_status(self,t): return {'last_probe_position':(166.,65.,self.z)}
        def probe(self,gcmd):
            self.z = [.001,.002,0.,.001,.1][self.index%5]; self.index += 1
            if real_probe is not None:
                real_probe.cmd_helper.last_probe_position = gcode.Coord((166.,65.,self.z))
                real_probe.cmd_helper.last_z_result = self.z
    probe = VirtualProbe()
    if real_probe is None: printer.add_object('probe',probe)
    else: gcode.register_command('PROBE',None)
    gcode.register_command('PROBE',probe.probe)
    gcode.register_command('VIRTUAL_ASSERT_STATE',assert_state)
    gcode.register_command('VIRTUAL_FORCE',set_force)
    gcode.register_command('VIRTUAL_MONITOR_TICK',monitor_tick)

klippy.Printer.__init__ = printer_init
# File-output MCU has no analog samples: supply deterministic temperature.
heaters.Heater.get_temp = lambda self, eventtime: (self.target_temp or 25., self.target_temp)

class SensorSerial:
    def __init__(self, *args, **kwargs):
        self.buffer = b''; self.reg = bytearray(140); self.reg[48] = 2
        self.reg[50] = 3; self.reg[54:56] = b'\xbd\x02'
        self.seq = 1000; self.ident = 0; self.is_open = True
    def reset_input_buffer(self): self.buffer = b''
    def reset_output_buffer(self): pass
    def close(self): self.is_open = False
    def read(self, n):
        out, self.buffer = self.buffer[:n], self.buffer[n:]; return out
    def write(self, packet):
        body, crc = packet[1:-1].split(b'*')
        assert int(crc, 16) == binascii.crc_hqx(body, 0xffff)
        req = int(body[:4], 16); op = chr(body[4]); addr = int(body[5:7], 16); count = int(body[7:9], 16)
        data = b''; self.seq += 100
        if op == 'V': data = b'bdp-usb-1.1.0'
        elif op == 'W':
            value = int(body[9:11], 16); self.reg[addr] = value
            if addr == 108: self.ident = (self.ident & 0xff00) | value
            if addr == 109: self.ident = (self.ident & 255) | value << 8
            if addr == 110 and value == 2:
                advance = printer.lookup_object('toolhead').get_extruder().get_status(0)['pressure_advance']
                if os.getenv('BDP_VIRTUAL_BAD_WINDOW'): count_events = 0
                else: count_events = 1
                target = .046
                if os.getenv('BDP_VIRTUAL_ADAPTIVE_CURVE'):
                    plan = printer.lookup_object('bdpressure_calibrate').result['plan']
                    import math
                    target = .02+.025*math.exp(-plan['shape']['volumetric']/8)+.008*math.sqrt(1000/plan['accel'])
                score = round(20 + 100000 * (advance - target)**2)
                self.reg[108:140] = struct.pack('<HBBIiiiiiI', self.ident, 2, count_events, self.seq, score, 1, 1, 0, 0, self.seq)
        elif op == 'R':
            exp = printer.lookup_object('bdpressure_experiments',None) if printer else None
            flow = virtual_flow if virtual_flow is not None else (exp.current_flow if exp else 0.)
            pressure = round(5*flow*(1+max(0.,flow-12.)/10)*pressure_scale)
            raw = 6000+round(force_n*100)+pressure+(self.seq//100)%2
            struct.pack_into('<h',self.reg,64,pressure)
            struct.pack_into('<IIiI',self.reg,72,self.seq,self.seq,raw,0)
            if addr == 57: self.reg[57] = bool(self.reg[56])
            else: self.reg[57] = bool(self.reg[56])
            data = bytes(self.reg[addr:addr + count])
        response = ('%04X00%02X%08X%08X' % (req, len(data), self.seq, self.seq)).encode() + data.hex().upper().encode()
        self.buffer += b'@' + response + ('*%04X\n' % binascii.crc_hqx(response, 0xffff)).encode()
        return len(packet)
serial.Serial = SensorSerial
if __name__ == '__main__': klippy.main()
