"""Pure analysis/export helpers for the sensor experiments."""
import math
import statistics
from .bdpressure_pa_math import finite


def numbers(text, name, low, high, minimum=2):
    values = [finite(x, name, low, high) for x in text.split(',')]
    if len(values) < minimum or len(values) != len(set(values)):
        raise ValueError('%s needs at least %d distinct values' % (name, minimum))
    return sorted(values)


def cells(flows, accelerations):
    flows = numbers(flows, 'FLOWS', .1, 200)
    accels = numbers(accelerations, 'ACCELS', 1, 50000)
    if len(flows) * len(accels) > 25: raise ValueError('limit adaptive grid to 25 cells')
    return [(q, a) for a in accels for q in flows]


def irregular_cells(text):
    result = []; seen = set()
    for group in text.split('|'):
        accel,flows = group.split(':')
        accel = finite(accel,'acceleration',1,50000)
        if accel in seen: raise ValueError('duplicate acceleration group')
        seen.add(accel)
        result.extend((q,accel) for q in numbers(flows,'flows',.1,200))
    if len(seen) < 2 or len(result) > 25: raise ValueError('need >=2 accelerations and <=25 cells')
    return sorted(result,key=lambda row:(row[1],row[0]))


def orca_csv(rows):
    grouped = {}; lines = []
    for row in sorted(rows, key=lambda x: (x['acceleration'], x['flow'])):
        if not row.get('accepted'): raise ValueError('cannot export unaccepted PA cell')
        pa = finite(row['advance'], 'PA', 0, 1)
        q = finite(row['flow'], 'flow', .001, 200)
        a = finite(row['acceleration'], 'acceleration', 1, 50000)
        key = ('%.6f' % a, '%.6f' % q)
        if key in grouped: raise ValueError('duplicate adaptive cell')
        grouped[key] = True
        lines.append('%.6f, %.6f, %.6f' % (pa, q, a))
    accels = {key[0] for key in grouped}
    if len(accels) < 2 or any(sum(key[0] == a for key in grouped) < 2 for a in accels):
        raise ValueError('adaptive export needs >=2 flows at each of >=2 accelerations')
    return '\n'.join(lines) + '\n'


def stats(samples):
    if len(samples) < 3 or any(not math.isfinite(x) for x in samples):
        raise ValueError('need >=3 finite sensor samples')
    median = statistics.median(samples)
    return {'median': median, 'mad': statistics.median(abs(x - median) for x in samples),
            'range': max(samples) - min(samples), 'min': min(samples), 'max': max(samples), 'count': len(samples)}


def force_fit(points):
    if len(points) < 3 or len(set(p['force'] for p in points)) < 3:
        raise ValueError('need unloaded zero plus >=2 distinct known forces')
    if min(p['force'] for p in points) != 0: raise ValueError('include zero-force reading')
    if max(p['temperature'] for p in points)-min(p['temperature'] for p in points) > 2:
        raise ValueError('keep force calibration at the same temperature')
    x = [p['force'] for p in points]; y = [p['raw'] for p in points]
    xm, ym = statistics.mean(x), statistics.mean(y)
    xx = sum((v - xm)**2 for v in x)
    slope = sum((a-xm)*(b-ym) for a,b in zip(x,y)) / xx
    if abs(slope) < 1: raise ValueError('known force produces insufficient signal')
    intercept = ym - slope * xm
    residual = sum((b - intercept - slope*a)**2 for a,b in zip(x,y))
    total = sum((b-ym)**2 for b in y)
    r2 = 1 - residual / total if total else 0
    if r2 < .98: raise ValueError('force calibration non-linear/noisy (R2 %.4f)' % r2)
    return dict(counts_per_newton=slope, zero=intercept, r2=r2, force_range=[min(x),max(x)],
                max_residual_newtons=max(abs((b-intercept)/slope-a) for a,b in zip(x,y)),
                temperature=statistics.mean(p['temperature'] for p in points))


def force_newtons(raw, calibration):
    return (raw - calibration['zero']) / calibration['counts_per_newton']


def probe_quality(heights, tolerance=.03):
    s = stats(heights)
    cutoff = max(tolerance, 3 * 1.4826 * s['mad'])
    accepted = [z for z in heights if abs(z-s['median']) <= cutoff]
    if len(accepted) < 3: raise ValueError('too few consistent probe contacts')
    return dict(s, accepted=accepted, rejected=len(heights)-len(accepted),
                estimate=statistics.median(accepted), accepted_range=max(accepted)-min(accepted),
                within_tolerance=max(accepted)-min(accepted) <= tolerance)


def capacity(rows, pressure_limit, ratio_limit=1.4, margin=.8):
    """Conservative onset test, not a measured slip/nozzle-flow guarantee."""
    if len(rows) < 3: raise ValueError('need >=3 flow steps')
    reference = statistics.median(r['pressure']/r['flow'] for r in rows[:2])
    if reference <= 0: raise ValueError('no usable extrusion pressure signal')
    last_good = None; onset = None
    for row in rows:
        if row['pressure'] >= pressure_limit or row['pressure']/row['flow'] > reference * ratio_limit:
            onset = row['flow']; break
        last_good = row['flow']
    return {'last_good_flow': last_good, 'onset_flow': onset,
            'suggested_flow': last_good * margin if last_good else None,
            'limit_observed': onset is not None}


class PressureModel:
    def __init__(self, rows):
        if len(rows) < 2: raise ValueError('need >=2 pressure/flow reference points')
        self.rows = sorted((finite(r['flow'], 'flow', .1, 200), finite(r['pressure'], 'pressure', 0, 65535)) for r in rows)
        if len({q for q,p in self.rows}) != len(rows): raise ValueError('duplicate reference flows')
    def predict(self, flow):
        if not self.rows[0][0] <= flow <= self.rows[-1][0]: return None
        for (q0,p0),(q1,p1) in zip(self.rows,self.rows[1:]):
            if flow <= q1: return p0 + (p1-p0)*(flow-q0)/(q1-q0)
        return self.rows[-1][1]


class AnomalyGate:
    def __init__(self, hold=1., settle=.5, high=1.5, low=.5, floor=3., min_flow=2.):
        self.hold, self.settle, self.high, self.low, self.floor, self.min_flow = hold, settle, high, low, floor, min_flow
        self.stable_since = self.suspect_since = None
        self.last_time = self.last_flow = None; self.kind = None
    def update(self, now, flow, measured, expected):
        stable = self.last_time is not None and now > self.last_time and abs(flow-self.last_flow)/(now-self.last_time) < .5
        self.last_time, self.last_flow = now, flow
        if not stable or flow < self.min_flow or expected is None or expected < self.floor:
            self.stable_since = self.suspect_since = None; self.kind = None; return None
        if self.stable_since is None: self.stable_since = now
        if now - self.stable_since < self.settle: return None
        kind = ('pressure_high_possible_clog' if measured > max(expected*self.high, expected+self.floor)
                else 'pressure_low_possible_runout_or_slip' if measured < min(expected*self.low, expected-self.floor) else None)
        if kind != self.kind: self.kind = kind; self.suspect_since = now
        if kind and now - self.suspect_since >= self.hold: return kind
        return None
