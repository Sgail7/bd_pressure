"""Single-reader register and stream protocol, usable without Klipper."""
# SPDX-License-Identifier: GPL-3.0-or-later
import binascii
from collections import deque
from dataclasses import dataclass
import struct
import time

MASK = 0xffffffff
BAUDS = (38400, 115200)
RATES = {400: 1, 600: 2}
DIAG = struct.Struct('<8BHHIIIIi')
PACKET = struct.Struct('<BBBII')


class TransportError(Exception):
    pass


class CommandRejected(TransportError):
    def __init__(self, op, addr, status):
        super().__init__(f'bdpressure USB rejected {op} {addr}: status {status}')
        self.status = status


def crc(data):
    return binascii.crc_hqx(data, 0xffff)


def frame_request(ident, op, addr=0, length=0, data=b''):
    if op not in ('R', 'W', 'V', 'S', 'B', 'D', 'T') or not 0 <= addr <= 255:
        raise ValueError('invalid bdpressure request')
    valid = (0 < length <= 32 and not data if op == 'R' else
             length == 1 and len(data) == 1 if op == 'W' else
             not length and not data and (not addr or op in ('S', 'B')))
    if not valid:
        raise ValueError('invalid bdpressure request size')
    body = f'{ident:04X}{op}{addr:02X}{length:02X}'.encode() + data.hex().upper().encode()
    return b'@' + body + f'*{crc(body):04X};'.encode()


def parse_reply(line):
    """Decode an ASCII reply (without terminator)."""
    if not line.startswith(b'@'):
        raise ValueError('missing register reply marker')
    body, checksum = line[1:].split(b'*')
    if (len(checksum) != 4 or crc(body) != int(checksum, 16)
            or len(body) < 24 or any(c not in b'0123456789ABCDEF' for c in body + checksum)):
        raise ValueError('bad register reply CRC or hex')
    size = int(body[6:8], 16)
    if size > 32 or len(body) != 24 + 2 * size:
        raise ValueError('bad register reply length')
    return (int(body[:4], 16), int(body[4:6], 16), int(body[8:16], 16),
            int(body[16:24], 16), bytes.fromhex(body[24:].decode()))


def cobs_decode(raw):
    out = bytearray()
    i = 0
    while i < len(raw):
        code = raw[i]
        if not code or i + code > len(raw):
            raise ValueError('bad COBS block')
        out.extend(raw[i + 1:i + code])
        i += code
        if i < len(raw) and code != 255:
            out.append(0)
    return out


def decode_stream(encoded):
    body = cobs_decode(encoded)
    if len(body) < 18 or crc(body[:-2]) != int.from_bytes(body[-2:], 'little'):
        raise ValueError('bad stream CRC or length')
    ver, n, flags, seq, tick = PACKET.unpack_from(body)
    if ver != 0x11 or n not in range(1, 9) or len(body) != 13 + 5*n or flags & ~7:
        raise ValueError('unsupported stream header')
    rows = []
    for i in range(n):
        off = 11 + 5*i
        raw = int.from_bytes(body[off:off + 3], 'little', signed=True)
        dt = int.from_bytes(body[off + 3:off + 5], 'little')
        if bool(dt) != bool(i):
            raise ValueError('invalid sample delta')
        tick = (tick + dt) & MASK
        rows.append(((seq + i) & MASK, tick, raw))
    return flags, rows


class Framer:
    """Bounded mixed ASCII/COBS decoder. Logs are ignored, not stored."""
    def __init__(self):
        self.mode = None
        self.buffer = bytearray()
        self.bad_stream = self.bad_reply = 0

    def feed(self, data):
        for c in data:
            if c == 0:
                if self.mode == 'stream':
                    if self.buffer:
                        try:
                            yield 'stream', decode_stream(self.buffer), len(self.buffer) + 2
                        except ValueError:
                            self.bad_stream += 1
                        self.mode = None
                    # Empty delimiter can be next frame's prefix after a
                    # missing delimiter; keep hunting for non-empty COBS.
                elif self.mode == 'skip_stream':
                    self.mode = None
                else:
                    if self.mode == 'reply':
                        self.bad_reply += 1
                    self.mode = 'stream'
                self.buffer.clear()
            elif self.mode == 'stream':
                if len(self.buffer) < 54:
                    self.buffer.append(c)
                else:
                    self.bad_stream += 1
                    self.mode = 'skip_stream'
                    self.buffer.clear()
            elif self.mode == 'skip_stream':
                continue
            elif c == 64:
                self.mode = 'reply'
                self.buffer[:] = b'@'
            elif self.mode == 'reply':
                if c == 10:
                    try:
                        yield 'reply', parse_reply(bytes(self.buffer)), len(self.buffer) + 1
                    except ValueError:
                        self.bad_reply += 1
                    self.mode = None
                    self.buffer.clear()
                elif len(self.buffer) < 94:
                    self.buffer.append(c)
                else:
                    self.bad_reply += 1
                    self.mode = None
                    self.buffer.clear()


def open_port(path, baud=38400):
    import serial
    # On Linux pyserial uses flock: aliases of the same tty share the lock.
    return serial.Serial(path, baud, timeout=0, write_timeout=0, exclusive=True)


def wait_until(wake):
    time.sleep(max(0., wake - time.monotonic()))


class Transport:
    def __init__(self, port, now=time.monotonic, wait=wait_until, timeout=.25):
        self.port, self.now, self.wait, self.timeout = port, now, wait, timeout
        self.port.timeout = self.port.write_timeout = 0
        self.framer = Framer()
        self.ident = 0
        self.pending = self.reply = None
        self.on_stream = None
        self.stray = 0
        self.build = ''
        self.sample_seq = self.sample_tick = None

    def pump(self):
        try:
            chunk = self.port.read(4096)
        except OSError as e:
            raise TransportError(f'bdpressure USB read failed: {e}') from e
        if not chunk:
            return
        received = self.now()
        for kind, packet, size in self.framer.feed(chunk):
            if kind == 'stream':
                if self.on_stream is not None:
                    self.on_stream(packet, received)
            elif packet[0] != self.pending or self.reply is not None:
                self.stray += 1
            else:
                self.reply = packet, received, size

    def exchange(self, op, addr=0, length=0, data=b''):
        if self.pending is not None:
            raise TransportError('concurrent bdpressure register request')
        self.ident = (self.ident + 1) & 0xffff
        packet = frame_request(self.ident, op, addr, length, data)
        self.pending = self.ident
        self.reply = None
        try:
            sent = self.now()
            try:
                if self.port.write(packet) != len(packet):
                    raise TransportError('bdpressure USB short write (outcome unknown)')
            except OSError as e:
                raise TransportError(f'bdpressure USB write failed: {e}') from e
            deadline = sent + self.timeout
            while self.now() < deadline:
                self.pump()
                if self.reply is not None:
                    break
                self.wait(min(deadline, self.now() + .001))
            if self.reply is None:
                raise TransportError('bdpressure USB timeout (write outcome may be unknown)')
            (_, status, seq, tick, result), received, size = self.reply
            if status:
                raise CommandRejected(op, addr, status)
            expected = {'R': length, 'V': len(result), 'D': DIAG.size, 'T': 4}.get(op, 0)
            if len(result) != expected:
                raise TransportError('bdpressure USB unexpected reply length')
            self.sample_seq, self.sample_tick = seq, tick
            # Timer captured after entire request arrived and before ACK TX.
            # Deduct conservative UART serialization minima, not USB latency.
            bit = .96 * 10. / self.port.baudrate
            return result, sent + (len(packet) - .2) * bit, received - (size - .2) * bit
        finally:
            self.pending = self.reply = None

    def request(self, *args):
        return self.exchange(*args)[0]

    def handshake(self):
        build = self.request('V')
        if not build.startswith(b'bdp-usb-1.'):
            raise TransportError(f'unsupported bdpressure firmware: {build!r}')
        self.build = build.decode('ascii', errors='replace')
        return self.build

    def set_baud(self, target):
        if target not in BAUDS:
            raise ValueError('unsupported baud')
        if self.port.baudrate != target:
            self.request('B', BAUDS.index(target))
            self.wait(self.now() + .04)  # drain old ACK; timer parks after TC
            self.port.baudrate = target
            self.handshake()

    def diagnostics(self):
        (version, mode, baud, flags, a, b, c, d, adc_rate, stream_rate,
         sat, dropped, gaps, tick, raw) = DIAG.unpack(self.request('D'))
        if version != 1 or baud not in (0, 1):
            raise TransportError('unsupported diagnostic version or baud')
        return dict(build=self.build, protocol=version, stream_mode=mode,
                    baud=BAUDS[baud], probe_triggered=bool(flags & 1),
                    load_check_active=bool(flags & 2), legacy_pa=bool(flags & 4),
                    legacy_raw=bool(flags & 8), adc_config=[a, b, c, d],
                    gain=1 << ((a >> 1) & 7), pga_bypassed=bool(a & 1),
                    adc_sps=adc_rate, configured_sps=stream_rate, saturation=sat,
                    firmware_drops=dropped, adc_gaps=gaps, acquisition_tick=tick,
                    adc_sequence=self.sample_seq, raw=raw)


def signed_delta(new, old):
    return ((new - old + 0x80000000) & MASK) - 0x80000000


class ClockModel:
    """Bounded affine sensor-US -> host-monotonic map using ping intervals.

    Brackets account for asymmetric latency without assuming equal USB delays.
    Aged fits are rejected; incompatible observations invalidate the old epoch.
    """
    def __init__(self):
        self.anchors = deque(maxlen=32)
        self.tick = None
        self.fit = None
        self.rtt = None
        self.jumps = 0

    def project_tick(self, tick):
        return tick if self.tick is None else self.tick + signed_delta(tick, self.tick)

    def add(self, raw_tick, low, high):
        self.rtt = high - low  # USB/scheduling bracket after UART minimum
        if not 0. <= self.rtt <= .060:
            return
        tick = self.project_tick(raw_tick)
        if self.tick is not None and (tick <= self.tick or low - self.anchors[-1][2] > 12.):
            self.anchors.clear()
            self.jumps += 1
        self.tick = tick
        self.anchors.append((tick * 1.e-6, low, high))
        self._fit()

    def _fit(self):
        self.fit = None
        points = list(self.anchors)
        lo, hi = .97, 1.03  # oscillator tolerance + margin
        for i, (x, a, b) in enumerate(points):
            for y, c, d in points[i + 1:]:
                lo = max(lo, (c - b) / (y - x))
                hi = min(hi, (d - a) / (y - x))
        if lo > hi:
            newest = self.anchors[-1]
            self.anchors.clear()
            self.anchors.append(newest)
            self.jumps += 1
            return
        if len(points) < 4 or points[-1][0] - points[0][0] < .5:
            return
        x0 = points[-1][0]
        rate = .5 * (lo + hi)
        base_lo = max(a + (x0 - x) * rate for x, a, b in points)
        base_hi = min(b + (x0 - x) * rate for x, a, b in points)
        self.fit = x0, (base_lo + base_hi) * .5, rate, lo, hi, points

    def convert(self, extended_tick, now):
        if self.fit is None or now - self.anchors[-1][2] > 1.5:
            return None
        x0, host, rate, lo, hi, points = self.fit
        t = extended_tick * 1.e-6
        estimate = host + (t - x0) * rate
        lower = max(a + min((t - x)*lo, (t - x)*hi) for x, a, b in points)
        upper = min(b + max((t - x)*lo, (t - x)*hi) for x, a, b in points)
        return estimate, max(estimate - lower, upper - estimate)

    def ppm(self):
        return (1. / self.fit[2] - 1.) * 1.e6 if self.fit else None


@dataclass(frozen=True)
class Sample:
    host_time: float
    tick: int
    seq: int
    counts: int
    uncertainty: float


class Acquisition:
    """Quality gate and bounded queue. All counters monotonically increase."""
    def __init__(self, transport, rate, uncertainty=.008):
        self.io = transport
        self.rate = rate
        self.limit = uncertainty
        self.clock = ClockModel()
        self.samples = deque(maxlen=rate * 2)
        self.io.on_stream = self.feed
        self.errors = self.missing = self.host_drops = 0
        self.last_raw = self.last_host = self.last_packet = self.last_sample = None
        self.started_at = self.io.now()
        self.uncertainty = None
        self.reason = 'waiting for stream and clock sync'
        self.fatal = self.last_fault = None
        self.intervals = deque(maxlen=rate)

    def invalidate(self, reason, count=True):
        if count:
            self.errors += 1
            self.last_fault = reason
        self.reason = reason
        self.last_host = None
        self.samples.clear()

    def fail(self, reason):
        if self.fatal is None:
            self.fatal = str(reason)
            self.invalidate(self.fatal)

    def sync(self):
        data, low, high = self.io.exchange('T')
        jumps = self.clock.jumps
        self.clock.add(int.from_bytes(data, 'little'), low, high)
        if jumps != self.clock.jumps:
            self.invalidate('sensor clock discontinuity')

    def feed(self, frame, received):
        if self.fatal is not None:
            return
        flags, rows = frame
        self.last_packet = received
        reasons = []
        if flags:
            reasons.append('firmware reported ' + ', '.join(label for bit, label in
                           ((1, 'ADC timing gap'), (2, 'ADC saturation'),
                            (4, 'ADC mode interruption')) if flags & bit))
        output = []
        last_mapped = self.last_host
        for seq, raw_tick, counts in rows:
            tick = self.clock.project_tick(raw_tick)
            if self.last_raw is not None and self.clock.tick is None:
                tick = self.last_raw[1] + signed_delta(raw_tick, self.last_raw[1])
            if self.last_raw is not None:
                old_seq, old_tick = self.last_raw
                # Project near prior sample, even when the first ping crosses rollover.
                dt = signed_delta(raw_tick, old_tick)
                ds = signed_delta(seq, old_seq)
                if ds <= 0 or dt <= 0:
                    self.fail('sensor reset or nonmonotonic sequence/timestamp; restart required')
                    return
                if ds > 1:
                    self.missing += ds - 1
                    reasons.append('missing stream samples')
                elif not .60e6 / self.rate <= dt <= 1.40e6 / self.rate:
                    reasons.append('irregular acquisition interval')
                else:
                    self.intervals.append(dt)
            else:
                dt = 0
            self.last_raw = seq, tick
            if counts in (-8388608, 8388607):
                reasons.append('ADC saturated')
            model = self.clock.convert(tick, received)
            if model is None:
                continue
            mapped, uncertainty = model
            if last_mapped is not None:
                # Bound fit updates so emitted times cannot slew backwards.
                predicted = last_mapped + dt * 1.e-6 * self.clock.fit[2]
                max_step = .08e-6 * dt
                smooth = predicted + min(max_step, max(-max_step, mapped - predicted))
                uncertainty += abs(smooth - mapped)
                mapped = smooth
            uncertainty += .0001  # observation/quantization margin, not Klipper MCU error
            self.uncertainty = uncertainty
            if uncertainty > self.limit or not received - .25 < mapped < received + uncertainty:
                reasons.append('clock uncertainty or delivery latency exceeds limit')
            last_mapped = mapped
            output.append(Sample(mapped, tick, seq, counts, uncertainty))
        if reasons:
            self.invalidate(reasons[0])
        elif len(output) != len(rows):
            self.invalidate('waiting for bounded clock sync', self.reason is None)
        elif len(self.samples) + len(output) > self.samples.maxlen:
            self.host_drops += len(self.samples) + len(output)
            self.invalidate('host sample buffer overflow')
        else:
            self.reason = None
            self.last_host = last_mapped
            self.last_sample = output[-1]
            self.samples.extend(output)

    def drain(self):
        out = list(self.samples)
        self.samples.clear()
        return out

    def check_stale(self, now):
        if self.fatal is None and now - (self.last_packet or self.started_at) > .2:
            self.invalidate('stale stream (legacy mode, reset or link lost)',
                            self.reason != 'stale stream (legacy mode, reset or link lost)')

    def status(self):
        return dict(errors=self.errors + self.io.framer.bad_stream + self.io.framer.bad_reply,
                    overflows=self.missing + self.host_drops,
                    missing_samples=self.missing, host_drops=self.host_drops,
                    bad_stream_packets=self.io.framer.bad_stream,
                    bad_replies=self.io.framer.bad_reply, stray_replies=self.io.stray,
                    clock_error_ms=None if self.uncertainty is None else self.uncertainty * 1000.,
                    clock_drift_ppm=self.clock.ppm(), clock_jumps=self.clock.jumps,
                    clock_bracket_ms=None if self.clock.rtt is None else 1000.*self.clock.rtt,
                    actual_sps=(1.e6 * len(self.intervals) / sum(self.intervals) / self.clock.fit[2]
                                if self.intervals and self.clock.fit else None),
                    sample_age_ms=(1000. * (self.io.now() - self.last_sample.host_time)
                                   if self.last_sample is not None else None),
                    healthy=self.reason is None and self.fatal is None,
                    error=self.fatal or self.reason, last_fault=self.last_fault)
