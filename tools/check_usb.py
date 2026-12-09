#!/usr/bin/env python3
"""Read-only commissioning check. Stop Klipper before opening this port."""
import argparse
import importlib.util
import pathlib
import struct
import time
import serial

root = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('bdpressure_usb', root / 'klipper/bdpressure_usb.py')
usb = importlib.util.module_from_spec(spec); spec.loader.exec_module(usb)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('port', help='Actual sensor /dev/serial/by-path/... port')
parser.add_argument('--count', type=int, default=10)
args = parser.parse_args()
if not 1 <= args.count <= 10000: parser.error('count must be 1..10000')
request_id = 0
with serial.Serial(args.port, 38400, timeout=.05, write_timeout=.25, exclusive=True) as port:
    port.reset_input_buffer()
    def exchange(op, addr=0, length=0):
        global request_id
        request_id = (request_id + 1) & 0xffff
        port.write(usb.frame_request(request_id, op, addr, length))
        deadline, buf = time.monotonic() + 1, b''
        while time.monotonic() < deadline:
            buf += port.read(256)
            if len(buf) > 4096: raise SystemExit('Receive overflow')
            while b'\n' in buf:
                line, buf = buf.split(b'\n', 1)
                start = line.rfind(b'@')
                if start >= 0: line = line[start:]
                reply = usb.parse_reply(line.rstrip(b'\r'))
                if reply and reply[0] == request_id:
                    if reply[1]: raise SystemExit('Sensor rejected command: status %d' % reply[1])
                    return reply[4]
        raise SystemExit('No valid USB v1 reply. Do not home or enable guard.')
    version = exchange('V')
    if not version.startswith(usb.BUILD_PREFIX): raise SystemExit('Unsupported firmware: %r' % version)
    print('Firmware:', version.decode())
    previous = None
    for _ in range(args.count):
        ext = exchange('R', 54, 18)
        seq, tick, raw, pa_seq = struct.unpack('<IIiI', exchange('R', 72, 16))
        errors, drops = struct.unpack('<HH', exchange('R', 104, 4))
        if ext[:2] != b'\xbd\x02': raise SystemExit('Extension marker mismatch')
        if previous is not None and not 0 < ((seq - previous) & 0xffffffff) < 0x80000000:
            raise SystemExit('ADC sample sequence failed to advance')
        previous = seq
        delta = struct.unpack('<h', ext[10:12])[0]
        print('sample=%d tick=%d raw=%d delta=%d pa_seq=%d UART_errors=%d TX_drops=%d' %
              (seq, tick, raw, delta, pa_seq, errors, drops))
        time.sleep(.1)
