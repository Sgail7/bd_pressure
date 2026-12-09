"""Pure profile/scoring helpers; independent of Klipper and hardware."""
import math
import statistics


def finite(value, name, low=None, high=None):
    value = float(value)
    if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
        raise ValueError('%s outside allowed range' % name)
    return value


def grid(start, end, step):
    start = finite(start, 'START', 0, 1)
    end = finite(end, 'END', start, 1)
    step = finite(step, 'STEP', .0001, 1)
    count = int(round((end - start) / step))
    if count < 4 or count > 100 or abs(start + count * step - end) > step * .001:
        raise ValueError('PA range needs 5..101 points and must be divisible by STEP')
    return [round(start + i * step, 8) for i in range(count + 1)]


def profile(nozzle, flow, volumetric, fraction, max_velocity, span, accel, filament_diameter=1.75):
    nozzle = finite(nozzle, 'NOZZLE', .1, 2)
    flow = finite(flow, 'FLOW', .1, 3)
    volumetric = finite(volumetric, 'MAX_VOLUMETRIC', .1, 200)
    fraction = finite(fraction, 'FLOW_FRACTION', .1, 1)
    area = .92643 * (math.pi * 1.75**2 / 4) / 20 * (nozzle / .4)**2 * flow
    # 1 s low, .25 s high, 1 s low. Preserve temporal shape across nozzle sizes.
    # Clamp to actual virtual travel and reachable acceleration, not just feedrate.
    high = min(volumetric * fraction / area, max_velocity, span / .45, .75 * accel * .25 / .99)
    if high < 5:
        raise ValueError('requested flow/geometry produces too little speed contrast')
    low = high * .1
    filament_diameter = finite(filament_diameter, 'filament_diameter', 1, 4)
    e_per_mm = area / (math.pi * filament_diameter**2 / 4)
    lengths = (low, high * .25, low)
    return {'high': high, 'low': low, 'lengths': lengths,
            'extrusion': tuple(x * e_per_mm for x in lengths),
            'volumetric': high * area, 'e_per_mm': e_per_mm}


def choose(records, repetitions, max_relative_mad=.25):
    """Robust measured-grid selection, not a physical-model fit or confidence CI.

    Require full coverage, reject noisy/flat/endpoint minima, center a contiguous
    near-best plateau instead of letting one lucky single waveform win.
    """
    rows = []
    for pa, samples in sorted(records.items()):
        if len(samples) != repetitions or any(not math.isfinite(x) or x < 0 for x in samples):
            raise ValueError('incomplete or invalid measurements at PA %.6f' % pa)
        med = statistics.median(samples)
        mad = statistics.median(abs(x - med) for x in samples)
        if mad > max(1., med) * max_relative_mad:
            raise ValueError('inconsistent repeats at PA %.6f (median %.2f MAD %.2f)' % (pa, med, mad))
        rows.append({'pa': pa, 'median': med, 'mad': mad})
    if len(rows) < 5:
        raise ValueError('insufficient candidate coverage')
    best = min(range(len(rows)), key=lambda i: rows[i]['median'])
    if best in (0, len(rows) - 1):
        raise ValueError('minimum at sweep boundary; widen/recenter PA range')
    minimum = rows[best]['median']
    noise = max(1., 3 * statistics.median(r['mad'] for r in rows), .02 * max(1., minimum))
    if min(rows[0]['median'], rows[-1]['median']) - minimum <= noise:
        raise ValueError('curve flat or minimum not bracketed above measurement noise')
    left = right = best
    while left > 0 and rows[left - 1]['median'] <= minimum + noise: left -= 1
    while right + 1 < len(rows) and rows[right + 1]['median'] <= minimum + noise: right += 1
    if left == 0 or right == len(rows) - 1:
        raise ValueError('near-best plateau reaches sweep boundary')
    # Reject separated equally good basins instead of silently choosing one.
    if any(r['median'] <= minimum + noise for r in rows[:left] + rows[right + 1:]):
        raise ValueError('multiple separated minima; calibration ambiguous')
    center = (rows[left]['pa'] + rows[right]['pa']) / 2
    selected = min(rows[left:right + 1], key=lambda r: abs(r['pa'] - center))
    return {'advance': selected['pa'], 'score': selected['median'],
            'mad': selected['mad'], 'plateau': [rows[left]['pa'], rows[right]['pa']],
            'noise_band': noise, 'rows': rows}
