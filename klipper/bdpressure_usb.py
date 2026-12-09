"""USB register transport v1 for custom bdpressureE firmware.

Single serial owner. All request/reply transactions share a reactor mutex.
Implements the small i2c_read/i2c_write interface consumed by upstream modules;
it does NOT instantiate a physical MCU I2C device. No raw stream reader races.
"""
import binascii
import logging
import struct

BUILD_PREFIX = b'bdp-usb-1.'
MAX_DATA = 32


def frame_request(request_id, op, addr=0, length=0, data=b''):
    if op not in ('R', 'W', 'V') or not 0 <= addr <= 255:
        raise ValueError('invalid USB request')
    if ((op == 'R' and (not 1 <= length <= MAX_DATA or data))
            or (op == 'W' and (length != 1 or len(data) != 1))
            or (op == 'V' and (addr or length or data))):
        raise ValueError('invalid USB request length')
    body = ('%04X%s%02X%02X' % (request_id, op, addr, length)).encode()
    body += binascii.hexlify(data).upper()
    return b'@' + body + ('*%04X;' % binascii.crc_hqx(body, 0xffff)).encode()


def parse_reply(line):
    """Strict framing/CRC/length validation. Return None for legacy/log lines."""
    if not line.startswith(b'@'):
        return None
    try:
        body, crc = line[1:].split(b'*')
        if len(crc) != 4 or binascii.crc_hqx(body, 0xffff) != int(crc, 16):
            raise ValueError('USB reply CRC mismatch')
        if len(body) < 24:
            raise ValueError('short USB reply')
        request_id, status, length = int(body[:4], 16), int(body[4:6], 16), int(body[6:8], 16)
        if length > MAX_DATA or len(body) != 24 + length * 2:
            raise ValueError('USB reply length mismatch')
        seq, tick = int(body[8:16], 16), int(body[16:24], 16)
        data = binascii.unhexlify(body[24:])
        return request_id, status, seq, tick, data
    except (ValueError, binascii.Error) as exc:
        raise ValueError('invalid bdpressure USB reply: %s' % exc)


class USBRegisterBus:
    is_usb = True

    def __init__(self, printer, serial_port, timeout=0.25):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.serial = serial_port
        self.serial.timeout = 0
        self.serial.write_timeout = timeout
        self.timeout = timeout
        self.mutex = self.reactor.mutex()
        self.buffer = b''
        self.request_id = 0
        self.sample_seq = self.sample_tick = None
        self.last_guard_seq = self.last_guard_tick = None
        self.build = ''
        self.bad_frames = self.stray_frames = 0
        self.ready = False
        printer.register_event_handler('klippy:connect', self.connect)
        printer.register_event_handler('klippy:disconnect', self.close)

    def close(self):
        self.ready = False
        self.serial.close()

    def connect(self):
        with self.mutex:
            data = self._exchange('V')
            if not data.startswith(BUILD_PREFIX):
                raise self.printer.command_error('Unsupported bdpressure USB firmware: %r' % data)
            self.build = data.decode('ascii')
            self.ready = True
        logging.info('bdpressure USB register bridge: %s', self.build)

    def _exchange(self, op, addr=0, length=0, data=b''):
        self.request_id = (self.request_id + 1) & 0xffff
        request_id = self.request_id
        # No automatic retry: a lost write ACK leaves its outcome uncertain.
        packet = frame_request(request_id, op, addr, length, data)
        if self.serial.write(packet) != len(packet):
            raise self.printer.command_error('bdpressure USB short write')
        deadline = self.reactor.monotonic() + self.timeout
        while self.reactor.monotonic() < deadline:
            chunk = self.serial.read(1024)
            if chunk:
                self.buffer += chunk
                if len(self.buffer) > 4096:
                    self.buffer = b''
                    raise self.printer.command_error('bdpressure USB receive overflow')
                while b'\n' in self.buffer:
                    line, self.buffer = self.buffer.split(b'\n', 1)
                    # Resync if a cable replug left a partial legacy line.
                    start = line.rfind(b'@')
                    if start >= 0:
                        line = line[start:]
                    try:
                        reply = parse_reply(line.rstrip(b'\r'))
                    except ValueError:
                        self.bad_frames += 1
                        continue
                    if reply is None:
                        continue
                    ident, status, seq, tick, result = reply
                    if ident != request_id:
                        self.stray_frames += 1
                        continue
                    if status:
                        raise self.printer.command_error(
                            'bdpressure USB command rejected (status %d, op %s, reg %d)' % (status, op, addr))
                    if len(result) != (length if op == 'R' else 0) and op != 'V':
                        raise self.printer.command_error('bdpressure USB unexpected response size')
                    self.sample_seq, self.sample_tick = seq, tick
                    return result
            self.reactor.pause(min(deadline, self.reactor.monotonic() + 0.001))
        raise self.printer.command_error(
            'bdpressure USB timeout: firmware/protocol/cable? Write outcome may be unknown; inspect state before retrying.')

    def _request(self, op, addr=0, length=0, data=b''):
        with self.mutex:
            if not self.ready:
                raise self.printer.command_error('bdpressure USB bridge is not connected')
            return self._exchange(op, addr, length, data)

    def i2c_read(self, write, read_len):
        if len(write) != 1:
            raise self.printer.command_error('USB bridge requires one register address')
        return {'response': self._request('R', write[0], read_len)}

    def i2c_write(self, write):
        if len(write) != 2:
            raise self.printer.command_error('USB bridge permits single-register writes only')
        self._request('W', write[0], 1, bytes([write[1]]))

    def reset_guard_freshness(self):
        self.last_guard_seq = self.last_guard_tick = None

    def check_guard_freshness(self):
        seq, tick = self.sample_seq, self.sample_tick
        if seq is None:
            raise self.printer.command_error('No bdpressure USB ADC sample metadata')
        if self.last_guard_seq is not None:
            ds = (seq - self.last_guard_seq) & 0xffffffff
            dt = (tick - self.last_guard_tick) & 0xffffffff
            if not 0 < ds < 0x80000000 or not 0 < dt < 0x80000000:
                raise self.printer.command_error('bdpressure USB ADC data stale or sensor restarted')
        self.last_guard_seq, self.last_guard_tick = seq, tick

    def query(self):
        data = self._request('R', 72, 32)
        errors = self._request('R', 104, 4)
        seq, tick, raw, pa_seq = struct.unpack('<IIiI', data[:16])
        uart_errors, tx_drops = struct.unpack('<HH', errors)
        return ('build=%s sample=%d sensor_ms=%d scaled_raw=%d pa_sequence=%d '
                'uart_errors=%d tx_drops=%d bad_frames=%d stray_frames=%d' %
                (self.build, seq, tick, raw, pa_seq, uart_errors, tx_drops,
                 self.bad_frames, self.stray_frames))
