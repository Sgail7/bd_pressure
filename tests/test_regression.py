# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import random
import subprocess

from klipper.bdp_transport import frame_request, parse_reply

ROOT = Path(__file__).resolve().parents[1]


def compile_control(tmp, source, modified):
    core = source / 'Core'
    # Extract actual register/probe/load-check/legacy PA paths, not ports/HAL.
    code = (core / 'Src/main.c').read_text(errors='replace')
    prefix = code[code.index('#define PA_OSR'):code.index('void USART2_printf(char *fmt,...)\n{')]
    suffix = code[code.index('int get_ix('):]
    suffix = suffix[:suffix.index('uint8_t bdp_stream_mode_flags(' if modified else '/* No application code writes flash')]
    (tmp / 'control.inc').write_text('uint8_t *ram_i2c;\n' + prefix + suffix)
    (tmp / 'stm32c0xx_hal.h').write_text('/* PA helpers use no HAL types. */\n')
    name = tmp / 'registers.so'
    flags = ['-DBDP_ENABLE_STREAM'] if modified else []
    extra = [ROOT / 'firmware' / f'bdp_stream{s}.c' for s in ('', '_wire')] if modified else []
    if modified:
        # Register fixture lacks hardware DRDY and actual ADC mode state.
        with (tmp / 'control.inc').open('a') as dest:
            dest.write('\nuint8_t bdp_stream_mode_flags(void) { return R_CMD.status_clk == 7 ? 4 : 0; }\n')
    subprocess.run(['cc', '-shared', '-fPIC', '-Os', '-funsigned-char', '-I'+str(tmp),
                    '-I'+str(core / 'Inc'), '-I'+str(ROOT / 'firmware'), *flags,
                    str(ROOT / 'tests/regression_hooks.c'),
                    *(str(core / f'Src/{s}.c') for s in ('bdp_usb', 'bdp_format', 'pa')),
                    *map(str, extra), '-o', str(name)], check=True)
    lib = C.CDLL(str(name))
    lib.process.argtypes = C.c_uint32, C.c_uint32
    lib.command.argtypes = C.c_char_p, C.c_void_p
    lib.command.restype = C.c_uint
    lib.begin()
    return lib


def test_baseline_probing_checks_and_legacy_pa(tmp_path):
    dirs = [tmp_path / name for name in ('before', 'after')]
    for d in dirs:
        d.mkdir()
    libs = [compile_control(d, ROOT / 'build' / version / 'firmware_src', bool(i))
            for i, (d, version) in enumerate(zip(dirs, ('firmware-baseline', 'firmware')))]
    rng = random.Random(83021)
    ident = 0

    def both(op, addr=0, size=0, payload=b'', expect=0):
        nonlocal ident
        ident += 1
        cmd = frame_request(ident, op, addr, size, payload)
        results = []
        for lib in libs:
            buf = C.create_string_buffer(128)
            n = lib.command(cmd, buf)
            results.append(parse_reply(buf.raw[:n-1]))
        assert all(row[1] == expect for row in results)
        if op == 'V':
            assert results[0][4] == b'bdp-usb-1.0.0' and results[1][4] == b'bdp-usb-1.1.0'
        else:
            assert results[0] == results[1]
        return results[0][4]

    both('R', 0, 13, expect=5)
    both('V')
    both('R', 0, 16)
    both('W', 10, 1, b'\0', expect=2)
    both('W', 56, 1, b'\1', expect=4)
    triggered, released = False, False
    for i in range(9200):
        if i == 255:
            both('W', 52, 1, b'\1')
        if i == 450:
            both('W', 56, 1, b'\1')
            both('W', 48, 1, b'\7', expect=3)
            both('W', 50, 1, b'\3', expect=1)
        if i == 900:
            both('W', 56, 1, b'\0')
            counters = both('R', 56, 10)
            assert int.from_bytes(counters[2:4], 'little') > 4
            assert int.from_bytes(counters[4:6], 'little') > 0
        if i == 6000:
            both('W', 48, 1, b'\7')
        if i == 8999:
            both('W', 48, 1, b'\2')
        if 6000 < i < 8999:
            # Finite fall/rise profiles through the unmodified firmware PA path.
            x = i % 180
            valley = max(0, 25-abs(x-90)) if 60 < x < 119 else 0
            raw = 10_000 - 1000*valley
        else:
            raw = 15_000 + (8500 if 17 < i % 197 < 49 and i > 300 else 0) + rng.randrange(-800, 800)
        for lib in libs:
            lib.process(raw & 0xffffff, i*1000//1200)
        a, b = libs
        assert a.baseline() == b.baseline() and a.triggered() == b.triggered()
        if a.triggered():
            triggered = True
        elif triggered:
            released = True
        if i % 87 == 0:
            both('R', 48, 24)
            both('R', 72, 16)
    pa_seq = int.from_bytes(both('R', 84, 4), 'little')
    assert pa_seq > 0
    assert triggered and released
