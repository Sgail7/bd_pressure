#!/usr/bin/env python3
"""Paced PTY stream soak against actual C parser/stream encoder."""
# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import json
from pathlib import Path
import resource
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from klipper.bdp_transport import Acquisition, Transport, RATES, open_port
from virtual.sensor import Sensor


def soak(rate, seconds):
    with Sensor(epoch=0xffe00000) as sensor, open_port(sensor.path) as port:
        io = Transport(port)
        io.handshake()
        if rate == 600:
            io.set_baud(115200)
        io.request('S', RATES[rate])
        a = Acquisition(io, rate)
        warming = time.monotonic() + 3.
        count, maxsize, last, latency, errors = 0, 0, None, [], []
        sync = diag = 0.
        start = process = status_at_start = None
        while True:
            now = time.monotonic()
            if now > warming and start is None:
                if not a.status()['healthy']:
                    raise RuntimeError('stream not healthy after warm-up')
                start, process = now, time.process_time()
                status_at_start = a.status()
            if start is not None and now >= start + seconds:
                break
            if now >= sync:
                a.sync()
                sync = now + .271
            elif now >= diag:
                io.diagnostics()
                diag = now + 1.7
            io.pump()
            a.check_stale(now)
            maxsize = max(maxsize, len(a.samples))
            rows = a.drain()
            if start is not None:
                for row in rows:
                    assert last is None or row.host_time > last
                    last = row.host_time
                    count += 1
                if rows:
                    latency.append(1000. * (time.monotonic() - rows[-1].host_time))
                    elapsed = ((rows[-1].tick - sensor.epoch) & 0xffffffff) * 1.e-6 / sensor.rate
                    errors.append(1000. * (rows[-1].host_time - sensor.origin - elapsed))
            time.sleep(.004)
        duration = time.monotonic() - start
        cpu = time.process_time() - process
        status = a.status()
        sensors = io.diagnostics()
        io.request('S', 0)
        import numpy as np
        return dict(rate=rate, seconds=duration, rows=count, sample_delivery_rate=count/duration,
                    peak_queue=maxsize, peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    desktop_sim_and_transport_cpu_percent=100.*cpu/duration,
                    errors=status['errors'] - status_at_start['errors'], overflows=status['overflows'] - status_at_start['overflows'],
                    last_fault=status['last_fault'], firmware_drops=sensors['firmware_drops'],
                    adc_gaps=sensors['adc_gaps'], drift_ppm=status['clock_drift_ppm'],
                    clock_mean_bias_ms=float(np.mean(errors)), clock_rms_ms=float(np.sqrt(np.mean(np.square(errors)))),
                    clock_p95_abs_ms=float(np.percentile(np.abs(errors), 95)), clock_max_abs_ms=float(max(map(abs, errors))),
                    latest_sample_p95_age_ms=float(np.percentile(latency, 95)))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rate', type=int, choices=RATES, required=True)
    p.add_argument('--seconds', type=float, default=90)
    args = p.parse_args()
    results = soak(args.rate, args.seconds)
    print(json.dumps(results, indent=2))
    raise SystemExit(bool(results['errors'] or results['overflows']))
