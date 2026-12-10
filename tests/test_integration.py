# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time
from urllib.error import HTTPError

import numpy as np
import pytest
from tornado.websocket import websocket_connect

from virtual.printer import Printer, ROOT

SWEEP = ('KAPAT_SWEEP VFR=5 VFR_LOW=1 TSLOW=.22 TFAST=.18 CYCLES=3 WARMUP=1 '
         'KSTART=.02 KEND=.06 KSTEP=.005')
pytestmark = pytest.mark.skipif(not (ROOT / 'build/live-klipper/out/klipper.elf').is_file(),
                                reason='run scripts/build-virtual.sh')


def query(v, name):
    return v.get(f'/printer/objects/query?{name}')['status'][name]


def error(v, script, text):
    with pytest.raises(HTTPError) as raised:
        v.gcode(script)
    assert text in json.load(raised.value)['error']['message']


def until(pred, seconds=5.):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if val := pred():
            return val
        time.sleep(.04)
    raise AssertionError('condition did not become true')


async def bridge(v, method, params=None, samples=False):
    client = await websocket_connect(v.url.replace('http:', 'ws:') + '/klippysocket')
    try:
        client.write_message(json.dumps({'id': 1, 'method': method, 'params': params or {}}))
        while True:
            msg = json.loads(await asyncio.wait_for(client.read_message(), 5.))
            assert not msg.get('error'), msg
            if samples:
                if msg.get('method') == 'sample' and msg['params']['data']:
                    return msg['params']['data']
            elif msg.get('id') == 1:
                return msg['result']
    finally:
        client.close()


def test_native_klipper_kapat_and_quality(tmp_path):
    with Printer(tmp_path / 'printer', rate=400) as v:
        assert query(v, 'kapat')['sensor_type'] == 'bdpressure_usb'
        assert v.gcode('BDP_USB_INIT') == 'ok'
        assert v.gcode('LOAD_CELL_TARE') == 'ok'
        report = query(v, 'load_cell')
        assert -90100 < report['tare_counts'] < -89900
        rows = asyncio.run(bridge(v, 'load_cell/dump_force',
                           {'load_cell': 'load_cell', 'response_template': {'method': 'sample'}}, True))
        assert all(abs(f - (tare-raw)/150.) < 1.e-8 for _, f, raw, tare in rows)
        assert len(rows) > 5 and np.all(np.diff(np.array(rows)[:, 0]) > 0.)
        assert v.gcode('LOAD_CELL_CALIBRATE\nTARE') == 'ok'
        v.pressure.external_counts = -100000
        time.sleep(.20)  # allow the applied reference load and queued traffic to settle
        assert v.gcode('CALIBRATE GRAMS=500\nACCEPT') == 'ok'
        v.pressure.external_counts = 0
        assert query(v, 'load_cell')['counts_per_gram'] == pytest.approx(200., abs=.5)
        assert query(v, 'configfile')['save_config_pending']

        assert v.gcode('G91\nM82') == 'ok'
        for mode, tolerance in [('GRID', .012), ('BISECT', .004), ('BISECT_SECANT', .004)]:
            assert v.gcode(f'{SWEEP} MODE={mode}') == 'ok'
            last = query(v, 'kapat')['last']
            assert last['k_opt'] == pytest.approx(.040, abs=tolerance)
            assert last['integral_area_k_opt'] == pytest.approx(.040, abs=.004)
            assert last['quality']['integral_bracketed']
            assert last['quality']['min_robust_snr'] > 20.
            assert not last['applied'] and query(v, 'extruder')['pressure_advance'] == .013
            assert query(v, 'gcode_move')['absolute_extrude']
            assert not query(v, 'gcode_move')['absolute_coordinates']
            cap = v.path / 'printer_data/kapat/captures' / (last['capture_id'] + '.npz')
            with np.load(cap) as data:
                # Bisection stitches windows and preserves acquisition time within each window.
                assert len(data['t']) > 900 and np.all(np.isfinite(data['force']))
        assert v.gcode('KAPAT_APPLY') == 'ok'
        assert query(v, 'extruder')['pressure_advance'] == pytest.approx(last['k_opt'], abs=1.e-6)

        def sweeping():
            return query(v, 'kapat')['activity']['state'] == 'sweep'

        old = query(v, 'extruder')['pressure_advance']
        with ThreadPoolExecutor() as pool:
            task = pool.submit(error, v, SWEEP, 'invalid capture')
            until(sweeping)
            time.sleep(.75)
            v.sensor.saturate = 24
            task.result(30)
            assert not query(v, 'kapat')['last']
            assert query(v, 'extruder')['pressure_advance'] == old
            v.wait_healthy()
            task = pool.submit(error, v, SWEEP, 'cancelled')
            until(sweeping)
            asyncio.run(bridge(v, 'kapat/cancel_sweep'))
            task.result(15)
        assert query(v, 'kapat')['activity']['state'] == 'idle'
        assert query(v, 'extruder')['pressure_advance'] == old
        v.pressure.flat = True
        error(v, SWEEP + ' KSTEP=.04', 'response too small')
        assert not query(v, 'kapat')['last']


def test_guard_priority_shared_owner_and_reset_shutdown(tmp_path):
    with Printer(tmp_path / 'printer', rate=600) as v:
        assert v.gcode('BDP_CHECK_START') == 'ok'
        error(v, SWEEP, 'guard/load check active')
        assert v.gcode('BDP_CHECK_STOP') == 'ok'
        assert v.gcode('BDP_GUARD_ARM MODE=stop') == 'ok'
        assert until(lambda: query(v, 'bdp_guard')['reads'] >= 5)
        assert query(v, 'bdp_guard')['errors'] == 0
        assert not query(v, 'load_cell')['healthy']
        error(v, SWEEP, 'guard armed')
        error(v, 'BDP_CHECK_START', 'guard is armed')
        error(v, 'SET_BDPRESSURE NAME=bd_pa COMMAND=START', 'guard is armed')
        assert v.gcode('BDP_GUARD_DISARM') == 'ok'
        assert v.wait_healthy()['actual_sps'] == pytest.approx(600., abs=2.)
        assert v.gcode('BDP_GUARD_ARM MODE=stop') == 'ok'
        v.sensor.reset = True
        until(lambda: v.get('/printer/info')['state'] == 'shutdown')
        assert 'sensor unavailable or stale' in v.get('/printer/info')['state_message']
