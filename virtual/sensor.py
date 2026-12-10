"""PTY bdpressureE with the actual portable firmware parser and stream code."""
# SPDX-License-Identifier: GPL-3.0-or-later
from collections import deque
import ctypes as C
import errno
import math
import os
from pathlib import Path
import random
import shutil
import tempfile
import termios
import threading
import time
import tty

LIB = Path(__file__).resolve().parents[1] / 'build/native/sensor.so'


class Sensor:
    def __init__(self, seed=42, epoch=0, ppm=1250., model=None):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        self.path = os.ttyname(self.slave)
        self.temp = tempfile.TemporaryDirectory(prefix='bdpe-')
        self.reboots = 0
        self.seed = random.Random(seed)
        self.rate = 1. + ppm * 1.e-6
        self.epoch = epoch
        self.clock_shift = 0
        self.model = model or self.wave
        self.corrupt = self.drop = self.saturate = 0
        self.rx_stall_until = self.tx_stall_until = 0.
        self.paused = False
        self.reset = self.disconnected = False
        self.stop = threading.Event()
        self.exception = None
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join(3)
        os.close(self.slave)
        self.temp.cleanup()
        if self.exception:
            raise self.exception

    def wave(self, t):
        return int(-90000 + 12000*math.sin(t*math.tau*2) +
                   600*math.sin(t*math.tau*37) + self.seed.gauss(0, 85))

    def boot(self):
        target = Path(self.temp.name) / f'sensor-{self.reboots}.so'
        self.reboots += 1
        shutil.copyfile(LIB, target)
        lib = C.CDLL(str(target))
        lib.sim_push.argtypes = C.c_char_p, C.c_uint
        lib.sim_step.argtypes = C.c_uint32, C.c_uint32, C.c_int32, C.c_uint, C.c_uint
        lib.sim_pull.argtypes = (C.c_void_p,)
        return lib

    def run(self):
        try:
            self.loop()
        except Exception as exc:
            self.exception = exc
        finally:
            os.close(self.master)

    def loop(self):
        lib = self.boot()
        fast = C.c_uint8.in_dll(lib, 'bdp_baud_fast')
        cfg = (C.c_uint8 * 4).in_dll(lib, 'Init_Config')
        self.origin = t0 = due = time.monotonic()
        epoch = self.epoch
        outgoing, incoming = deque(), deque()
        buf = C.create_string_buffer(256)
        while not self.stop.is_set() and not self.disconnected:
            now = time.monotonic()
            if self.reset:
                self.reset = False
                lib = self.boot()
                fast = C.c_uint8.in_dll(lib, 'bdp_baud_fast')
                cfg = (C.c_uint8 * 4).in_dll(lib, 'Init_Config')
                epoch = 0
                self.origin = t0 = due = now
                outgoing.clear()
                incoming.clear()
            baud = 115200 if fast.value else 38400
            try:
                data = os.read(self.master, 512)
            except OSError as e:
                if e.errno not in (errno.EAGAIN, errno.EIO):
                    raise
                data = b''
            speed = termios.B115200 if fast.value else termios.B38400
            if data and termios.tcgetattr(self.slave)[4] == speed:
                edge = max(now, incoming[-1][0] if incoming else 0)
                incoming.append((edge + len(data) * 10. / baud, data))
            while incoming and incoming[0][0] <= now and now >= self.rx_stall_until:
                _, data = incoming.popleft()
                lib.sim_push(data, len(data))
            while outgoing and outgoing[0][0] <= now and now >= self.tx_stall_until:
                _, data = outgoing.popleft()
                try:
                    if termios.tcgetattr(self.slave)[4] == speed:
                        os.write(self.master, data)
                except OSError as e:
                    if e.errno not in (errno.EAGAIN, errno.EIO):
                        raise
            if due > now or self.paused:
                time.sleep(.00025)
                continue
            dt = 1. / ((90 if cfg[1] == 0x34 else 1200) * self.rate)
            acq_t = due
            due += dt
            if due < now - dt * 5:
                due = now   # represent severe acquisition starvation as a gap
            counts = self.model(acq_t)
            if self.saturate:
                self.saturate -= 1
                counts = -8388608
            tick = lambda x: epoch + round((x - t0) * 1.e6 * self.rate) + self.clock_shift
            flight = sum(len(data) for _, data in outgoing)
            lib.sim_step(tick(now), tick(acq_t), counts, flight, 1)
            n = lib.sim_pull(buf)
            if n:
                data = buf.raw[:n]
                edge = max(now, outgoing[-1][0] if outgoing else 0)
                while data:
                    # C might enqueue an ASCII reply and then another reply in this step.
                    if data[0] == 0:
                        end = data.find(b'\0', 1) + 1
                    else:
                        end = data.find(b'\n') + 1
                    packet, data = data[:end] if end else data, data[end:] if end else b''
                    if packet[0] == 0 and self.drop:
                        self.drop -= 1
                        continue
                    if packet[0] == 0 and self.corrupt:
                        self.corrupt -= 1
                        packet = packet[:10] + bytes([packet[10] ^ 0x01]) + packet[11:]
                    edge += len(packet) * 10. / baud
                    outgoing.append((edge, packet))
