"""Klipper register-bus adapter. Pressure driver and load cell share one port."""
# SPDX-License-Identifier: GPL-3.0-or-later
import logging
import struct

from .bdp_transport import Transport, TransportError


class USBRegisterBus:
    is_usb = True

    def __init__(self, printer, serial_port, timeout=.25):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.io = Transport(serial_port, self.reactor.monotonic,
                            self.reactor.pause, timeout)
        self.lock = self.reactor.mutex()
        self.freshness = None
        self.ready = False
        self.stream_owner = None
        printer.register_event_handler('klippy:connect', self.connect)
        printer.register_event_handler('klippy:disconnect', self.close)

    def connect(self):
        with self.lock:
            try:
                self.io.handshake()
            except TransportError:
                # Previous fast-baud owner may have exited without stopping.
                # Stay quiet for lease expiration; never replay writes.
                if self.io.port.baudrate == 38400:
                    self.reactor.pause(self.reactor.monotonic() + 4.2)
                    self.io.handshake()
                else:
                    raise
            self.ready = True
        logging.info('bdpressure USB register bridge: %s', self.io.build)

    def close(self):
        self.ready = False
        self.io.port.close()  # firmware leases recover after process exit

    def transaction(self, fun, *args):
        with self.lock:
            if not self.ready:
                raise TransportError('bdpressure register bus is not connected')
            return fun(*args)

    def _request(self, *args):
        try:
            return self.transaction(self.io.request, *args)
        except TransportError as e:
            raise self.printer.command_error(str(e)) from e

    def i2c_read(self, write, read_len):
        if len(write) != 1:
            raise self.printer.command_error('USB bridge requires one address')
        return {'response': self._request('R', write[0], read_len)}

    def i2c_write(self, write):
        if len(write) != 2:
            raise self.printer.command_error('USB bridge permits single-register writes only')
        self._request('W', write[0], 1, bytes([write[1]]))

    def reset_guard_freshness(self):
        self.freshness = None

    def check_guard_freshness(self):
        seq, tick = self.io.sample_seq, self.io.sample_tick
        if seq is None:
            raise self.printer.command_error('No bdpressure USB ADC sample metadata')
        if self.freshness is not None:
            ds = (seq - self.freshness[0]) & 0xffffffff
            dt = (tick - self.freshness[1]) & 0xffffffff
            if not 0 < ds < 0x80000000 or not 0 < dt < 0x80000000:
                raise self.printer.command_error('bdpressure USB ADC stale or sensor restarted')
        self.freshness = seq, tick

    def query(self):
        seq, tick, raw, pa_seq, _ = struct.unpack('<IIiI16s', self._request('R', 72, 32))
        uart_errors, tx_drops = struct.unpack('<HH', self._request('R', 104, 4))
        return (f'build={self.io.build} sample={seq} sensor_ms={tick} scaled_raw={raw} '
                f'pa_sequence={pa_seq} uart_errors={uart_errors} tx_drops={tx_drops} '
                f'bad_frames={self.io.framer.bad_reply} stray_frames={self.io.stray}')
