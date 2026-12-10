#!/usr/bin/env python3
"""Standalone bench capture; never run while Klipper owns the serial port."""
# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import csv
import json
from pathlib import Path
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from klipper.bdp_transport import Acquisition, CommandRejected, RATES, Transport, TransportError, open_port


def metrics(arr, clean):
    import numpy as np
    if len(arr) < 3:
        return {}, np.empty(0), np.empty(0)
    t, raw = arr[:, 0], arr[:, 3]
    interval = np.diff(t)
    freq = (len(t)-1) / (t[-1] - t[0])
    hist, edges = np.histogram(interval*1.e3, bins=20)
    result = dict(samples=len(t), sps=freq, mean_counts=float(np.mean(raw)),
                  std_counts=float(np.std(raw)), peak_to_peak_counts=float(np.ptp(raw)),
                  interval_histogram=dict(counts=hist.tolist(), edges_ms=edges.tolist()),
                  psd_valid=bool(clean and len(t) >= 64))
    if not result['psd_valid']:
        return result, np.empty(0), np.empty(0)
    # Welch spectrum on a uniform grid interpolated from acquisition times.
    y = np.interp(np.linspace(t[0], t[-1], len(t)), t, raw)
    n = min(512, 2**int(np.log2(len(y))))
    w = np.hanning(n)
    chunks = (y[i:i+n] for i in range(0, len(y)-n+1, n//2))
    psd = np.mean([abs(np.fft.rfft((v-v.mean())*w))**2 for v in chunks], axis=0)
    psd *= 1. / (freq * (w*w).sum())
    psd[1:-1] *= 2
    return result, np.fft.rfftfreq(n, d=1./freq), psd


def record(io, rate, seconds):
    started = False
    try:
        if rate == 600:
            io.set_baud(115200)
        io.request('S', RATES[rate])
        started = True
        acq = Acquisition(io, rate)
        rows = []
        start = None
        next_sync = 0.
        deadline = time.monotonic() + 6.
        status_at_start = None
        interrupted = False
        try:
            while time.monotonic() < deadline:
                now = time.monotonic()
                if now >= next_sync:
                    acq.sync()
                    next_sync = now + .271
                io.pump()
                acq.check_stale(now)
                if acq.fatal:
                    raise TransportError(acq.fatal)
                if acq.reason is None and start is None:
                    start = now
                    deadline = now + seconds
                    status_at_start = acq.status()
                batch = acq.drain()
                if start is not None:
                    rows.extend((s.host_time, s.tick, s.seq, s.counts, s.uncertainty)
                                for s in batch)
                time.sleep(.003)
        except (TransportError, KeyboardInterrupt) as e:
            interrupted = True
            acq.fail(str(e) or 'interrupted')
        if not rows:
            raise TransportError(acq.reason or 'no valid samples')
        status = acq.status()
        clean = (status['healthy'] and not interrupted and
                 all(status[x] == status_at_start[x] for x in ('errors', 'overflows')))
        return rows, status, clean
    finally:
        try:
            if started:
                io.request('S', 0)
            if io.port.baudrate != 38400:
                io.set_baud(38400)
        except TransportError:
            print('Cleanup ACK unavailable; firmware lease expires in ~4 seconds.', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, help='explicit sensor tty, e.g. /dev/serial/by-id/...')
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('diagnostics')
    capture = sub.add_parser('record')
    capture.add_argument('--seconds', type=float, default=5.)
    capture.add_argument('--sample-rate', type=int, choices=RATES, default=400)
    capture.add_argument('--output', type=Path, required=True, help='new .csv or .npz file')
    args = parser.parse_args()
    if args.cmd == 'record' and (not .5 <= args.seconds <= 600 or
            args.output.suffix not in ('.csv', '.npz') or args.output.exists()):
        parser.error('require 0.5–600 seconds and a new .csv or .npz output path')
    try:
        with open_port(args.port) as port:
            io = Transport(port)
            io.handshake()
            if args.cmd == 'diagnostics':
                try:
                    info = io.diagnostics()
                except CommandRejected as e:
                    if e.status != 1:
                        raise
                    info = {'build': io.build, 'stream': 'not supported'}
                seq, tick, scaled, pa = struct.unpack('<IIiI', io.request('R', 72, 16))
                uart, tx = struct.unpack('<HH', io.request('R', 104, 4))
                reset = io.request('R', 66, 1)[0]
                info.update(legacy_sample_seq=seq, legacy_tick_ms=tick, scaled_raw=scaled,
                            legacy_pa_seq=pa, uart_errors=uart, uart_tx_drops=tx, reset_cause=reset)
                print(json.dumps(info, indent=2))
                return 0
            rows, status, clean = record(io, args.sample_rate, args.seconds)
        import numpy as np
        arr = np.asarray(rows)
        summary, hz, psd = metrics(arr, clean)
        summary.update(status, clean=clean)
        labels = ('host_monotonic_s', 'sensor_tick_us', 'sequence', 'counts', 'uncertainty_s')
        if args.output.suffix == '.csv':
            with args.output.open('x', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(labels)
                writer.writerows(rows)
        else:
            fields = dict(zip(labels, arr.T))
            for label, dtype in (('sensor_tick_us', np.int64), ('sequence', np.uint32), ('counts', np.int32)):
                fields[label] = fields[label].astype(dtype)
            with args.output.open('xb') as handle:
                np.savez_compressed(handle, **fields, hz=hz, psd_counts2_per_hz=psd,
                                    metadata=json.dumps(summary))
        print(json.dumps(summary, indent=2))
        return 0 if clean else 2
    except (TransportError, OSError, ImportError) as e:
        print(f'bdpressure: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
