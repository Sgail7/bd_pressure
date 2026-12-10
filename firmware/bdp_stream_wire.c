/* SPDX-License-Identifier: MIT */
#include "bdp_stream.h"
#include "bdp_usb.h"

void bdp_put_le(uint8_t *out, uint32_t val, unsigned n)
{
    while (n--) { *out++ = (uint8_t)val; val >>= 8; }
}

unsigned bdp_stream_encode(char *wire, const uint32_t *ticks,
                           const int32_t *counts, unsigned n,
                           uint32_t first_seq, uint8_t flags)
{
    uint8_t body[13 + 5 * BDP_STREAM_BATCH], *p = body + 11;
    unsigned i, w = 2, code = 1;
    if (!n || n > BDP_STREAM_BATCH) return 0;
    body[0] = 0x10 | BDP_STREAM_PROTOCOL;
    body[1] = (uint8_t)n;
    body[2] = flags;
    bdp_put_le(body + 3, first_seq, 4);
    bdp_put_le(body + 7, ticks[0], 4);
    for (i = 0; i < n; i++, p += 5) {
        uint32_t dt = i ? ticks[i] - ticks[i - 1] : 0;
        if (dt > 0xffffu || (i && !dt)) return 0;
        bdp_put_le(p, (uint32_t)counts[i], 3);
        bdp_put_le(p + 3, dt, 2);
    }
    bdp_put_le(p, bdp_crc16((const char *)body, p - body), 2);
    wire[0] = 0;
    /* COBS, body < 254 bytes, bounded overhead of one byte. */
    for (i = 0; i < 13 + 5 * n; i++) {
        if (!body[i]) {
            wire[code] = (char)(w - code);
            code = w++;
        } else wire[w++] = (char)body[i];
    }
    wire[code] = (char)(w - code);
    wire[w++] = 0;
    return w;
}
