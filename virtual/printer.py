"""Isolated Linux MCU + actual Klippy and Moonraker + C-backed PTY sensor."""
# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import random
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import Request, urlopen

from .sensor import Sensor

ROOT = Path(__file__).resolve().parents[1]


class Pressure:
    """Step flow through first-order lag with PA feed-forward; synthetic only."""
    def __init__(self, path, tau=.04, seed=38):
        self.file = path.open()
        self.tau = tau
        self.rng = random.Random(seed)
        self.flow = self.pressure = 0.
        self.last = self.origin = self.poll = time.monotonic()
        self.pending = []
        self.external_counts = 0
        self.flat = False

    def evolve(self, t):
        self.pressure = self.flow + (self.pressure - self.flow) * math.exp(-(t - self.last) / self.tau)
        self.last = t

    def __call__(self, t):
        if t >= self.poll:
            self.poll = t + .009
            self.pending.extend(tuple(map(float, line.split(','))) for line in self.file.readlines())
        while self.pending:
            start, end, flow, pa = self.pending[0]
            if start > t:
                break
            if self.last < start:
                self.evolve(start)
                self.pressure += (flow - self.flow) * pa / self.tau
                self.flow = flow
            if end > t:
                break
            self.evolve(max(self.last, end))
            self.pending.pop(0)
            # Seamless adjacent moves transition at next move's start.
            if not self.pending or self.pending[0][0] > end + .0002:
                self.pressure -= self.flow * pa / self.tau
                self.flow = 0.
            else:
                start, new_end, new_flow, new_pa = self.pending[0]
                self.pressure += (new_flow - self.flow) * new_pa / self.tau
                self.flow = new_flow
        self.evolve(max(self.last, t))
        age = t - self.origin
        if self.flat:
            return int(-90000 + self.rng.gauss(0, 90))
        return int(-90000 + self.external_counts - 15000*self.pressure + self.rng.gauss(0, 90)
                   + 85*math.sin(age*math.tau*37.) + 4*age)


class Printer:
    def __init__(self, directory, rate=400, seed=38):
        self.path = Path(directory).resolve()
        self.rate = rate
        self.seed = seed

    def __enter__(self):
        stack = self.stack = ExitStack()
        try:
            self.launch(stack)
        except BaseException:
            stack.close()
            raise
        return self

    def __exit__(self, *args):
        return self.stack.__exit__(*args)

    def spawn(self, args, name, **kw):
        out = self.stack.enter_context((self.path / f'{name}.stdout').open('wb'))
        p = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT, **kw)
        self.stack.callback(self.stop, p)
        return p

    @staticmethod
    def stop(p):
        if p.poll() is None:
            p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(2)

    def launch(self, stack):
        template = ROOT / 'build/live-klipper'
        elf = template / 'out/klipper.elf'
        if not elf.is_file():
            raise RuntimeError('run scripts/build-virtual.sh first')
        self.path.mkdir(parents=True, exist_ok=True)
        klip = self.path / 'klipper'
        shutil.copytree(template / 'klippy', klip / 'klippy', symlinks=True)
        for name in ('scripts', 'config'):
            (klip / name).symlink_to(template / name)
        static = self.path / 'web'
        subprocess.run([sys.executable, str(ROOT / 'scripts/install.py'), 'install',
                        '--klipper-dir', str(klip), '--web-dir', str(static)], check=True)
        shutil.copyfile(ROOT / 'virtual/bdp_virtual.py', klip / 'klippy/extras/bdp_virtual.py')
        self.processes = []
        data = self.path / 'printer_data'
        config = data / 'config'
        config.mkdir(parents=True)
        gcode = data / 'gcodes'
        gcode.mkdir()
        timeline = self.path / 'timeline.csv'
        timeline.touch()
        self.pressure = Pressure(timeline, seed=self.seed)
        stack.callback(self.pressure.file.close)
        self.sensor = stack.enter_context(Sensor(seed=self.seed, model=self.pressure))
        # Linux MCU console path must be short enough for host/UDS limits.
        mcu_tty = self.path / 'mcu.tty'
        ksock = self.path / 'k.sock'
        self.processes.append(self.spawn([str(elf), '-I', str(mcu_tty)], 'mcu'))
        cfg = config / 'printer.cfg'
        cfg.write_text(f'''[mcu]
serial: {mcu_tty}

[printer]
kinematics: none
max_velocity: 200
max_accel: 1000

[virtual_sdcard]
path: {gcode}

[pause_resume]
[display_status]

[load_cell]
sensor_type: bdpressure_usb
sample_rate: {self.rate}
counts_per_gram: 150
reference_tare_counts: -90000
sensor_orientation: inverted

[bdpressure bd_pa]
port: usb
usb_protocol: 1
serial: {self.sensor.path}
baud: 38400
thrhold: 4

[bdp_guard]
mode: stop

[bdpressure_check]

[kapat]
apply: false

[bdp_virtual]
timeline: {timeline}
''')
        self.processes.append(self.spawn([sys.executable, str(klip / 'klippy/klippy.py'), str(cfg),
                               '-a', str(ksock), '-l', str(self.path / 'klippy.log')], 'klippy'))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        moon = config / 'moonraker.conf'
        moon.write_text(f'''[server]
host: 127.0.0.1
port: {port}
klippy_uds_address: {ksock}

[machine]
provider: none
validate_service: False
validate_config: False

[authorization]
trusted_clients:
    127.0.0.1

[announcements]
subscriptions:
''')
        self.url = f'http://127.0.0.1:{port}'
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'upstream/moonraker'), BDP_TEST_WEB=str(static))
        self.processes.append(self.spawn([sys.executable, str(ROOT / 'virtual/moon.py'),
                               '-d', str(data), '-c', str(moon), '-n'], 'moonraker', env=env))
        self.wait_healthy()

    def wait_healthy(self, timeout=20):
        end = time.monotonic() + timeout
        last = None
        while time.monotonic() < end and not any(p.poll() is not None for p in self.processes):
            try:
                last = self.get('/printer/objects/query?load_cell')['status']['load_cell']
                if last['healthy']:
                    return last
            except Exception as e:
                last = e
            time.sleep(.10)
        raise RuntimeError(f'Virtual printer not healthy: {last}; see logs in {self.path}')

    def get(self, path):
        with urlopen(self.url + path, timeout=30) as response:
            return json.load(response)['result']

    def gcode(self, script):
        payload = json.dumps({'script': script}).encode()
        request = Request(self.url + '/printer/gcode/script', data=payload,
                          headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=90) as response:
            return json.load(response)['result']


if __name__ == '__main__':
    with Printer(sys.argv[1]) as v:
        print('SIMULATION ONLY:', v.url + '/bdpressure/', v.url + '/kapat/', flush=True)
        while True:
            time.sleep(1.)
