# SPDX-License-Identifier: GPL-3.0-or-later
from types import SimpleNamespace
import random

from hypothesis import given, settings, strategies as st

from klipper.bdp_transport import Acquisition, ClockModel, MASK


@given(offset=st.floats(-7., 20000.), ppm=st.integers(-12000, 12000),
       first=st.integers(MASK-2000000, MASK), seed=st.integers(0, 1000000))
@settings(max_examples=200)
def test_interval_bounds_with_asymmetry_and_wrap(offset, ppm, first, seed):
    rng = random.Random(seed)
    rate = 1. + ppm*1.e-6
    predict = lambda x: offset + (x-first)*1.e-6/rate
    model = ClockModel()
    for i in range(28):
        tick = first + i*271000 + rng.randint(0, 3000)
        t = predict(tick)
        before = rng.uniform(.0001, .002) + (i % 4 == 2)*.020
        after = rng.uniform(.0005, .007) + (i % 7 == 5)*.013
        model.add(tick & MASK, t - before, t + after)
        if i > 6:
            x = tick - 50000
            estimate, uncertainty = model.convert(model.project_tick(x & MASK), t + .02)
            assert abs(estimate - predict(x)) <= uncertainty + 1.e-9
            assert uncertainty < .012
    assert model.jumps == 0
    assert abs(model.ppm() - ppm) < 2500


def test_rejects_stale_and_discontinuous_clock():
    model = ClockModel()
    for i in range(12):
        model.add(i*272000, i*.272-.001, i*.272+.002)
    assert model.convert(model.tick, 3.1)
    assert model.convert(model.tick, 5.) is None
    model.add(10_000_000, 3.4, 3.41)
    assert model.jumps == 1
    assert model.convert(model.tick, 3.42) is None
    for i in range(1, 10):
        model.add(10_000_000+i*272000, 3.4+i*.272, 3.41+i*.272)
    assert model.convert(model.tick, 6.)
    model.add(11, 6.2, 6.3)  # very high delay not accepted
    assert model.jumps == 1
    model.add(11, 6.2, 6.21)
    assert model.jumps == 2


def test_host_buffer_overflow_missing_and_reset_are_visible():
    io = SimpleNamespace(now=lambda: 4., framer=SimpleNamespace(bad_stream=0, bad_reply=0), stray=0)
    acq = Acquisition(io, 400)
    for i in range(12):
        t = .27*i
        acq.clock.add(round(t*1.e6), t-.0003, t+.0004)
    seq = 0xfffffffc
    for i in range(102):
        tick = 1000000 + i*20000
        rows = [((seq+j) & MASK, tick+2500*j, -13372+j) for j in range(8)]
        acq.feed((0, rows), tick*1.e-6 + .03)
        seq += 8
    assert acq.host_drops == 808 and acq.errors == 1
    acq.drain()
    acq.feed((0, [((seq+6) & MASK, 3_055_000, -100)]), 3.08)
    assert acq.missing == 6
    assert not acq.drain()
    acq.feed((0, [((seq+6) & MASK, 3_055_000, -100)]), 3.09)
    assert 'reset' in acq.fatal
    assert not acq.status()['healthy']
