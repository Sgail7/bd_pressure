# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import random
import struct

from hypothesis import given, settings, strategies as st

from klipper.bdp_transport import Framer, crc, decode_stream, signed_delta
from virtual.sensor import LIB

lib = C.CDLL(str(LIB))
lib.bdp_stream_encode.argtypes = (C.c_void_p, C.POINTER(C.c_uint32), C.POINTER(C.c_int32),
                                 C.c_uint, C.c_uint32, C.c_uint8)
lib.bdp_stream_encode.restype = C.c_uint
lib.sim_signed24.argtypes = (C.c_uint32,)
lib.sim_signed24.restype = C.c_int32
lib.sim_legacy_scale.argtypes = (C.c_int32, C.c_uint)
lib.sim_legacy_scale.restype = C.c_int32
U32 = st.integers(0, 0xffffffff)


def encoded(counts, steps, seq, tick, flags):
    times = [tick]
    for x in steps[:len(counts)-1]:
        times.append((times[-1] + x) & 0xffffffff)
    buf = C.create_string_buffer(56)
    size = lib.bdp_stream_encode(buf, (C.c_uint32 * len(times))(*times),
                                 (C.c_int32 * len(counts))(*counts), len(times), seq, flags)
    return buf.raw[:size], list(zip(((seq+i) & 0xffffffff for i in range(len(times))), times, counts))


@given(counts=st.lists(st.integers(-8388608, 8388607), min_size=1, max_size=8),
       steps=st.lists(st.integers(1, 65535), min_size=7, max_size=7),
       seq=U32, tick=U32, flags=st.integers(0, 7), cuts=st.lists(st.integers(1, 63), max_size=40))
@settings(max_examples=400)
def test_c_encoder_fragmented_roundtrip(counts, steps, seq, tick, flags, cuts):
    data, expected = encoded(counts, steps, seq, tick, flags)
    assert len(data) == 16 + len(counts) * 5
    assert decode_stream(data[1:-1]) == (flags, expected)
    wire = b'Endstop mode\n6000;\n' + data + b'x\n' + data
    decoder = Framer()
    output = []
    for count in cuts + [len(wire)]:
        output.extend(decoder.feed(wire[:count]))
        wire = wire[count:]
    assert output == [('stream', (flags, expected), len(data))] * 2
    assert not decoder.bad_stream


@given(data=st.binary(max_size=500), cut=st.integers(0, 55))
@settings(max_examples=250)
def test_bounded_recovery_after_noise_or_missing_delimiter(data, cut):
    encoder, expected = encoded([-8388608, 8388607] * 4, [2500] * 7, 0xfffffffd, 0xffffff00, 2)
    broken = encoder[:cut] + encoder[cut+1:]
    decoder = Framer()
    output = list(decoder.feed(data + broken + encoder * 3))
    assert len(decoder.buffer) <= 94
    assert output[-1][1] == (2, expected)
    assert output[-2][1] == (2, expected)


def test_crc_single_bit_and_ascii_recovery():
    wire, _ = encoded([144, -2233344, 8388607] * 2, [1667]*7, 9, 123, 0)
    body = b'001000010000001000000020DD'
    reply = b'@' + body + f'*{crc(body):04X}\n'.encode()
    assert crc(b'123456789') == 0x29b1
    for byte in range(1, len(wire)-1):
        for i in range(8):
            bad = bytearray(wire)
            bad[byte] ^= 1 << i
            frames = list(Framer().feed(bytes(bad) + reply + wire*2))
            # The original payload from corrupt frame never survives CRC.
            assert sum(kind == 'stream' for kind, *_ in frames) <= 2
    assert list(Framer().feed(reply))[0][1] == (16, 0, 16, 32, b'\xdd')


def test_signed_assembly_and_baseline_truncation():
    rng = random.Random(413)
    for word in [0, 1, 0x7fffff, 0x800000, 0x800001, 0xffffff, 0x80ff80] + [rng.randrange(1 << 24) for _ in range(20000)]:
        actual = lib.sim_signed24(word)
        assert actual == int.from_bytes(word.to_bytes(3, 'big'), 'big', signed=True)
        flag = int(bool(word & 0x800000))
        mag = ((~word & 0xffffff) + 1) if flag else word
        for invert in (0, 1, 2, 255):
            scaled = int((-mag if flag == invert else mag) / 1000) + 6000
            assert scaled == lib.sim_legacy_scale(actual, invert)


@given(U32, st.integers(-0x7fffffff, 0x7fffffff))
def test_unsigned_counter_extension(n, dt):
    assert signed_delta((n + dt) & 0xffffffff, n) == dt
