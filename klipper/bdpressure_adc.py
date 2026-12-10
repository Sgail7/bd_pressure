"""bdpressure USB backend for Klipper's native LoadCell."""
# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import contextmanager
import logging
import struct

from . import bulk_sensor
from .bdp_transport import Acquisition, CommandRejected, RATES, TransportError, open_port
from .bdpressure_usb import USBRegisterBus
import mcu


class BDPressureADC:
    sensor_type = 'bdpressure_usb'

    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.mcu = mcu.get_printer_mcu(self.printer, 'mcu')
        self.rate = config.getchoice('sample_rate', {400: 400, 600: 600}, 400)
        self.baud = 38400 if self.rate == 400 else 115200
        owners = config.get_prefix_sections('bdpressure ')
        if owners:
            name = config.get('bdpressure_section', owners[0].get_name())
            if len(owners) != 1 or name != owners[0].get_name():
                raise config.error('bdpressure USB load cell needs exactly one [bdpressure NAME] owner')
            owner = self.printer.load_object(config, name)
            self.bus = owner.i2c
            if not isinstance(self.bus, USBRegisterBus) or self.bus.io.port.baudrate != 38400:
                raise config.error('bdpressure USB load cell needs port: usb, usb_protocol: 1, baud: 38400')
        else:
            # No probing driver configured. Useful for a dedicated test bench.
            path = config.get('serial')
            try:
                self.bus = USBRegisterBus(self.printer, open_port(path))
            except OSError as e:
                raise config.error(f'Cannot open bdpressure USB port: {e}') from e
        if self.bus.stream_owner is not None:
            raise config.error('bdpressure USB port already assigned to a load cell')
        self.bus.stream_owner = self
        self.io = self.bus.io
        uncertainty = config.getfloat('max_clock_error_ms', 8., minval=1., maxval=12.) * .001
        self.acq = Acquisition(self.io, self.rate, uncertainty)
        self.diag, self.legacy_diag = {}, {}
        self.diag_alt = False
        self.next_legacy = self.reactor.monotonic() + 5.
        self.timer = None
        self.streaming = False
        self.guard_pending = False
        self.next_sync = self.next_diag = 0.
        self.last_print_time = self.last_print_host = None
        self.helper = bulk_sensor.BatchBulkHelper(self.printer, self._batch, batch_interval=.050)
        self.printer.register_event_handler('klippy:connect', self._connect)
        self.printer.register_event_handler('klippy:disconnect', self._stop)
        self.printer.register_event_handler('klippy:shutdown', self._stop)

    def _connect(self):
        self.timer = self.reactor.register_timer(self._service, self.reactor.monotonic() + .05)

    def _stop(self, *args):
        if self.timer is not None:
            self.reactor.unregister_timer(self.timer)
            self.timer = None
        self.acq.fail('Klipper shutdown/disconnect')

    def _service(self, eventtime):
        if self.acq.fatal is not None or not self.bus.ready:
            return self.reactor.NEVER
        if self.guard_pending or self._guard_armed(eventtime):
            return eventtime + .050
        if self.io.pending is not None:
            return eventtime + .005
        try:
            self.io.pump()
            if not self.streaming and eventtime >= self.next_diag:
                self.next_diag = eventtime + .5
                self.diag = self.bus.transaction(self.io.diagnostics)
                if not (self.guard_pending or self.diag['legacy_pa'] or self.diag['legacy_raw']):
                    if self.baud != self.io.port.baudrate:
                        # Never change register bus speed during an active protection run.
                        if self._guard_armed(eventtime) or self.diag['load_check_active']:
                            self.acq.invalidate('baud change blocked by active guard/load check', False)
                            return self.reactor.monotonic() + .05
                        if self.diag['stream_mode']:
                            # Previous 38400 service still leased; let it expire without traffic.
                            self.next_diag = self.reactor.monotonic() + 4.2
                            return self.next_diag
                        self.bus.transaction(self.io.set_baud, self.baud)
                    if not self.guard_pending:
                        self.bus.transaction(self.io.request, 'S', RATES[self.rate])
                        self.acq.started_at = self.reactor.monotonic()
                        self.acq.last_packet = None
                        self.streaming = True
            elif self.streaming and eventtime >= self.next_sync:
                self.next_sync = eventtime + .271
                self.bus.transaction(self.acq.sync)
            elif self.streaming and eventtime >= self.next_diag:
                self.next_diag = eventtime + 1.7
                self.diag = self.bus.transaction(self.io.diagnostics)
                if not self.diag['stream_mode']:
                    raise TransportError('firmware stream lease expired; restart Klipper')
            elif self.streaming and eventtime >= self.next_legacy:
                self.next_legacy = eventtime + 3.5
                if self.diag_alt:
                    uart, tx = struct.unpack('<HH', self.bus.transaction(self.io.request, 'R', 104, 4))
                    self.legacy_diag.update(uart_errors=uart, uart_tx_drops=tx)
                else:
                    fields = self.bus.transaction(self.io.request, 'R', 66, 18)
                    self.legacy_diag.update(reset_cause=fields[0], uptime_s=int.from_bytes(fields[4:6], 'little'),
                                            scaled_raw=int.from_bytes(fields[14:18], 'little', signed=True))
                self.diag_alt = not self.diag_alt
            if self.streaming:
                self.acq.check_stale(self.reactor.monotonic())
        except CommandRejected as e:
            if not self.streaming and e.status == 3:
                self.acq.invalidate(str(e), False)
            else:
                self.acq.fail(e)
        except TransportError as e:
            self.acq.fail(e)
        if self.acq.fatal:
            logging.error('bdpressure USB capture stopped: %s', self.acq.fatal)
            return self.reactor.NEVER
        return self.reactor.monotonic() + .005

    def _guard_armed(self, now):
        guard = self.printer.lookup_object('bdp_guard', None)
        return bool(guard and guard.get_status(now).get('armed'))

    @contextmanager
    def guard_priority(self):
        """Do not contend for UART bandwidth during a host guard run."""
        self.guard_pending = True
        try:
            with self.bus.lock:
                if self.streaming or self.diag.get('protocol') == 1:
                    self.io.request('S', 0)
                self.streaming = False
                self.next_diag = 0.
                self.acq.invalidate('stream paused for legacy collision guard')
            yield
        except TransportError as e:
            raise self.printer.command_error(f'BDP_GUARD_ARM: cannot pause telemetry: {e}') from e
        finally:
            self.guard_pending = False

    def require_sweep_ready(self, fresh=False):
        """Fail without altering guard/legacy probe mode or resetting hardware."""
        now = self.reactor.monotonic()
        if self.guard_pending or self._guard_armed(now):
            raise self.printer.command_error('KAPAT blocked: bdpressure guard armed (not changed)')
        self.acq.check_stale(now)
        if self.acq.reason is not None or self.acq.fatal:
            raise self.printer.command_error(f'bdpressure capture unavailable: {self.acq.reason}')
        if fresh:
            try:
                self.diag = self.bus.transaction(self.io.diagnostics)
            except TransportError as e:
                raise self.printer.command_error(str(e)) from e
        if self.diag.get('load_check_active') or self._guard_armed(now):
            raise self.printer.command_error('KAPAT blocked: bdpressure guard/load check active (not changed)')
        if self.diag.get('configured_sps') != self.rate:
            raise self.printer.command_error('KAPAT blocked: bdpressure not streaming at configured sample rate')

    def get_mcu(self):
        return self.mcu

    def get_samples_per_second(self):
        return self.rate

    def get_range(self):
        return -8388608, 8388607

    def add_client(self, callback):
        self.helper.add_client(callback)

    def get_status(self, eventtime):
        status = self.diag.copy()
        status.update(self.legacy_diag)
        status.update(self.acq.status())
        status.update(sensor_type=self.sensor_type, sample_rate=self.rate,
                      guard_armed=self._guard_armed(eventtime))
        return status

    def _batch(self, eventtime):
        samples = self.acq.drain()
        data = []
        for sample in samples:
            pt = self.mcu.estimated_print_time(sample.host_time)
            if self.last_print_time is not None:
                dt, host_dt = pt - self.last_print_time, sample.host_time - self.last_print_host
                if dt <= 0. or abs(dt - host_dt) > .003 + .03 * abs(host_dt):
                    self.acq.invalidate('Klipper print clock discontinuity')
                    self.last_print_time = self.last_print_host = None
                    data.clear()
                    break
            self.last_print_time, self.last_print_host = pt, sample.host_time
            data.append((pt, sample.counts))
        status = self.acq.status()
        return {'data': data, 'errors': status['errors'], 'overflows': status['overflows']}
