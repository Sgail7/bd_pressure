"""TEST ONLY. Fake motion and hotend; no Linux MCU pins are configured."""
# SPDX-License-Identifier: GPL-3.0-or-later
import math
import time


class VirtualMotion:
    filament_area = math.pi * (1.75 / 2.) ** 2
    max_extrude_ratio = 1000.

    def __init__(self, cfg):
        self.printer = cfg.get_printer()
        self.reactor = self.printer.get_reactor()
        self.path = cfg.get('timeline')
        self.pa = .013
        self.temp = self.target = 220.
        self.pt = 0.
        self.pos = [0., 0., 10., 0.]
        self.speed = 0.
        self.printer.add_object('extruder', self)
        self.printer.register_event_handler('klippy:connect', self.connect)

    def connect(self):
        self.toolhead = th = self.printer.lookup_object('toolhead')
        self.mcu = self.printer.lookup_object('mcu')
        self.get_real_status = th.get_status
        # Leave actual Klippy/MCU clock, webhooks, gcode dispatcher and
        # LoadCell/collector intact. Only substitute simulation motion.
        th.move = self.move
        th.get_position = lambda: list(self.pos)
        th.get_extruder = lambda: self
        th.get_last_move_time = self.get_last_move_time
        th.get_status = self.toolhead_status
        th.dwell = self.dwell
        th.register_lookahead_callback = lambda cb: cb(self.get_last_move_time())
        th.wait_moves = lambda: self.reactor.pause(self.reactor.monotonic() +
                                                   max(0., self.pt - self.now_pt()))
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('SET_PRESSURE_ADVANCE', self.set_pa)
        gcode.register_command('M104', lambda gcmd: setattr(self, 'target', gcmd.get_float('S')))
        gcode.register_command('M109', self.set_temp)

    def now_pt(self):
        return self.mcu.estimated_print_time(self.reactor.monotonic())

    def get_last_move_time(self):
        self.pt = max(self.pt, self.now_pt() + .10)
        return self.pt

    def dwell(self, delay):
        self.pt = self.get_last_move_time() + delay

    def move(self, pos, rate):
        e = pos[3] - self.pos[3]
        xyz = math.dist(pos[:3], self.pos[:3])
        dur = (xyz or abs(e)) / rate
        start = self.get_last_move_time()
        if dur and e:
            now = self.reactor.monotonic()
            # Timeline consumed by Python's CLOCK_MONOTONIC, not Klipper's
            # CLOCK_MONOTONIC_RAW. Translate by a local simultaneous pair.
            host = time.monotonic() + start - self.mcu.estimated_print_time(now)
            self.speed = e / dur
            with open(self.path, 'a', encoding='ascii') as handle:
                handle.write(f'{host:.9f},{host+dur:.9f},{self.speed:.9f},{self.pa:.6f}\n')
        self.pt = start + dur
        self.pos = list(pos)
        ahead = self.pt - self.now_pt()
        if ahead > .55:
            self.reactor.pause(self.reactor.monotonic() + ahead - .35)

    def set_pa(self, gcmd):
        self.pa = gcmd.get_float('ADVANCE', minval=0.)

    def set_temp(self, gcmd):
        self.target = self.temp = gcmd.get_float('S')

    def get_status(self, eventtime):
        return dict(pressure_advance=self.pa, temperature=self.temp,
                    target=self.target, can_extrude=self.temp >= 170., simulation=True)

    def toolhead_status(self, eventtime):
        status = self.get_real_status(eventtime)
        status.update(homed_axes='xyz', position=self.pos, simulation=True)
        return status


def load_config(cfg):
    return VirtualMotion(cfg)
