# SPDX-License-Identifier: GPL-3.0-or-later
"""Held-out first-order waveforms; analysis and secant/midpoint from KAPAT."""
import importlib
import json
import sys

import numpy as np
import pytest

from virtual.printer import ROOT


@pytest.fixture(scope='module')
def error_summary():
    sys.path.insert(0, str(ROOT / 'upstream/KAPAT/klipper_extras'))
    try:
        app = importlib.import_module('kapat')
    finally:
        sys.path.pop(0)
    pac = app.pac
    rng = np.random.default_rng(873625)
    errors = {name: [] for name in ('GRID', 'BISECT', 'BISECT_SECANT')}
    for _ in range(32):
        tau = rng.uniform(.028, .051)
        rate = rng.choice([400, 600])
        gain, offset = rng.uniform(7000., 17000.), rng.uniform(-1.e5, 1.e5)
        floor, ceiling = rng.uniform(.3, .9), rng.uniform(2.2, 4.2)
        amplitude = ceiling - floor
        slow, fast = .34, .24
        period = slow + fast
        rising = np.arange(6) * period + slow
        falling = rising + fast
        end = period * 6 + slow
        phase = rng.uniform(0., 1./rate)
        x = np.arange(phase, end, 1./rate)
        x += rng.uniform(-.00012, .00012, len(x))
        latency = rng.uniform(-.0012, .0012)
        noise = rng.normal(0., rng.uniform(45., 200.), len(x))
        noise += np.sin(x * rng.uniform(28., 47.)*2*np.pi) * rng.uniform(30., 175.)
        noise += rng.uniform(-90., 90.) * x
        cache = {}

        def response(setting):
            if setting not in cache:
                force = np.full_like(x, floor)
                for times, sign in ((rising, 1.), (falling, -1.)):
                    for event in times:
                        delta = x - (event + latency)
                        valid = delta >= 0.
                        force[valid] += sign * amplitude * (1. + (setting/tau - 1.) * np.exp(-delta[valid]/tau))
                values = np.round(force * gain + offset + noise)
                result = pac.analyse_sweep_segments(x, values, [setting], [(0., end)], [(rising, falling)],
                    slow_v=floor, fast_v=ceiling, slow_half_s=slow, fast_half_s=fast, cycle_period_s=period)
                cache[setting] = result.per_k[0].integral_area
            return cache[setting]

        grid = [.015 + i*.005 for i in range(11)]
        for mode, results in errors.items():
            if mode == 'GRID':
                visited = grid
            else:
                lo, hi = grid[0], grid[-1]
                assert response(lo) < 0 < response(hi)
                visited = [lo, hi]
                while hi - lo > .005:
                    next_k = app._next_bisect_probe(mode, lo, response(lo), hi, response(hi))
                    if not lo < next_k < hi:
                        break
                    visited.append(next_k)
                    if response(next_k) < 0.:
                        lo = next_k
                    else:
                        hi = next_k
            fit = pac.linear_fit_zero_crossing(np.asarray(visited), np.asarray(list(map(response, visited))), 'integral')
            assert fit is not None
            results.append(fit.k_opt - tau)
    summary = {}
    for mode, results in errors.items():
        a = np.asarray(results)
        summary[mode] = dict(n=len(a), bias_s=float(a.mean()), rms_s=float(np.sqrt(np.mean(a*a))),
                             p95_abs_s=float(np.percentile(np.abs(a), 95)), max_abs_s=float(max(abs(a))))
    print(json.dumps(summary, indent=2))
    return summary


def test_seeded_first_order_reference(error_summary):
    # Initial release objective: within one 5 ms search step. The stricter
    # half-step target remains tracked separately and is not met.
    for metrics in error_summary.values():
        assert metrics['max_abs_s'] < .005


@pytest.mark.xfail(strict=True, reason='Pinned upstream integral estimator has sub-sample alignment bias')
def test_half_step_accuracy_target(error_summary):
    for metrics in error_summary.values():
        assert metrics['p95_abs_s'] < .0025
        assert metrics['max_abs_s'] < .004
