# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import subprocess
import sys
import time

import pytest

from klipper.bdp_transport import Acquisition, CommandRejected, RATES, Transport, TransportError, open_port
from virtual.sensor import Sensor


def gather(io, acq, seconds, *, sync=True):
    now = time.monotonic()
    end = now + seconds
    next_sync = now
    out = []
    while (now := time.monotonic()) < end:
        if sync and now >= next_sync:
            acq.sync()
            next_sync = now + .271
        io.pump()
        acq.check_stale(now)
        out.extend(acq.drain())
        time.sleep(.003)
    return out


@pytest.mark.parametrize('rate', [400, 600])
def test_c_sensor_transport_real_uart_pacing(rate):
    with Sensor(epoch=0xffff0000) as sensor, open_port(sensor.path) as port:
        with pytest.raises(OSError):
            open_port(sensor.path)
        io = Transport(port)
        assert io.handshake() == 'bdp-usb-1.1.0'
        assert io.request('R', 0, 13).startswith(b'pandapi3dv1')
        if rate == 600:
            with pytest.raises(CommandRejected):
                io.request('S', 2)
            io.set_baud(115200)
        acq = Acquisition(io, rate)
        io.request('S', RATES[rate])
        rows = gather(io, acq, 3.6)
        diag = io.diagnostics()
        assert len(rows) > rate * 1.9
        assert diag['configured_sps'] == rate and diag['adc_sps'] == 1200
        assert diag['gain'] == 128
        assert acq.missing == 0
        assert acq.status()['actual_sps'] == pytest.approx(rate, abs=2)
        assert all(a.tick < b.tick and a.host_time < b.host_time for a, b in zip(rows, rows[1:]))
        assert all(s.counts < 0 for s in rows)
        # First clock ping is after wrap; normalize ground truth to its epoch.
        d = (rows[0].tick - sensor.epoch) * 1.e-6 / sensor.rate
        if d < -1.:
            d += 2**32 * 1.e-6 / sensor.rate
        truth = sensor.origin + d
        assert abs(rows[0].host_time - truth) <= rows[0].uncertainty + .0005
        io.request('S', 0)
        io.set_baud(38400)
        assert not io.diagnostics()['stream_mode']


def test_legacy_modes_load_check_and_lease():
    with Sensor() as sensor, open_port(sensor.path) as port:
        io = Transport(port)
        io.handshake()
        io.request('S', 1)
        acq = Acquisition(io, 400)
        gather(io, acq, 2.3)
        io.request('W', 56, 1, b'\1')
        assert io.diagnostics()['load_check_active']
        with pytest.raises(CommandRejected):
            io.request('W', 48, 1, b'\7')
        assert io.diagnostics()['configured_sps'] == 400
        io.request('W', 56, 1, b'\0')
        io.request('W', 48, 1, b'\7')
        changed_at = io.now()
        # Already queued telemetry may precede the mode ACK. No new ADC
        # samples should be published in legacy PA mode.
        assert all(row.host_time < changed_at for row in gather(io, acq, .40))
        assert io.diagnostics()['adc_sps'] == 90
        assert not acq.status()['healthy']
        io.request('W', 48, 1, b'\2')
        assert len(gather(io, acq, .70)) > 100
        io.request('S', 0)
        io.set_baud(115200)
        assert io.diagnostics()['baud'] == 115200
        time.sleep(4.2)
        port.baudrate = 38400
        assert io.handshake()
        assert io.diagnostics()['baud'] == 38400


def test_corruption_overflow_saturation_reset_and_disconnect():
    with Sensor() as sensor, open_port(sensor.path) as port:
        io = Transport(port)
        io.handshake()
        io.request('S', 1)
        acq = Acquisition(io, 400)
        gather(io, acq, 2.4)
        before = acq.errors
        sensor.corrupt = sensor.drop = 2
        gather(io, acq, .42)
        assert acq.missing >= 32 and io.framer.bad_stream >= 2
        sensor.saturate = 8
        gather(io, acq, .32)
        assert acq.errors > before
        assert io.diagnostics()['saturation'] == 8
        sensor.tx_stall_until = time.monotonic() + .31
        gather(io, acq, .55, sync=False)
        assert io.diagnostics()['firmware_drops'] >= 8
        assert acq.missing >= 40
        sensor.clock_shift += 200_000
        gather(io, acq, .6)
        assert acq.clock.jumps or (acq.last_fault and 'interval' in acq.last_fault)
        sensor.reset = True
        time.sleep(.08)
        with pytest.raises(CommandRejected) as error:
            acq.sync()
        assert error.value.status == 5
        sensor.disconnected = True
        time.sleep(.04)
        with pytest.raises(TransportError):
            io.request('V')


def test_cli_npz_and_diagnostics(tmp_path):
    exe = [sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts/bdpressure.py')]
    with Sensor() as sensor:
        out = subprocess.run(exe + ['--port', sensor.path, 'diagnostics'], check=True, capture_output=True)
        assert b'"gain": 128' in out.stdout
        file = tmp_path / 'capture.npz'
        out = subprocess.run(exe + ['--port', sensor.path, 'record', '--seconds', '1', '--output', str(file)],
                             check=True, capture_output=True)
        assert b'"psd_valid": true' in out.stdout
        import numpy as np
        with np.load(file) as data:
            assert len(data['counts']) >= 360
            assert len(data['hz']) > 10
