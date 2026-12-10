/* SPDX-License-Identifier: MIT */
#include "bdp_stream.h"
#include "bdp_usb.h"
#include <assert.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
void sim_push(const uint8_t *, unsigned);
void sim_step(uint32_t, uint32_t, int32_t, unsigned, unsigned);
unsigned sim_pull(uint8_t *);
static uint32_t tick;

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t len)
{
    uint8_t tx[256], raw[BDP_STREAM_WIRE_MAX];
    int32_t counts[8]; uint32_t ticks[8];
    char wire[BDP_STREAM_WIRE_MAX], cmd[40];
    unsigned i, n, end = 0;
    if (!len || len > 4096) return 0;
    /* Reach valid control paths in addition to malformed/fragmented input. */
    const char *ops = "VRTDSBW?";
    char op = ops[data[0] & 7];
    unsigned addr = len > 1 ? data[1] : 0;
    if (op == 'W') {
        n = (unsigned)snprintf(cmd, sizeof(cmd), "@0001W%02X01%02X", addr, data[len-1]);
    } else {
        if (op != 'R' && op != 'S' && op != 'B') addr = 0;
        n = (unsigned)snprintf(cmd, sizeof(cmd), "@0001%c%02X%02X", op, addr, op == 'R' ? 1 : 0);
    }
    snprintf(cmd + n, sizeof(cmd) - n, "*%04X;", bdp_crc16(cmd + 1, n - 1));
    sim_push((const uint8_t *)cmd, n + 6);
    for (i = 0; i < len; ) {
        unsigned k = 1 + (data[i] & 31);
        if (k > len - i) k = (unsigned)len - i;
        sim_push(data + i, k);
        tick += 833;
        sim_step(tick, tick, bdp_sign24((uint32_t)data[i] << 16), data[i] & 63, 1);
        assert(sim_pull(tx) < sizeof(tx));
        i += k;
    }
    n = 1 + (data[0] & 7);
    for (i = 0; i < n; i++) {
        counts[i] = bdp_sign24((uint32_t)data[i % len] << 16 |
                               (uint32_t)data[(i+2) % len] << 8 | data[(i+3) % len]);
        ticks[i] = UINT32_MAX - 100 + i * (1 + data[len-1]);
    }
    unsigned l = bdp_stream_encode(wire, ticks, counts, n, tick, 0);
    assert(l && l <= sizeof(wire) && wire[0] == 0 && wire[l-1] == 0);
    for (i = 1; i < l - 1;) {
        unsigned code = (uint8_t)wire[i++];
        assert(code && i + code <= l);
        while (--code) {
            assert(end < sizeof(raw)); raw[end++] = (uint8_t)wire[i++];
        }
        if (i < l - 1) {
            assert(end < sizeof(raw)); raw[end++] = 0;
        }
    }
    assert(end == 13 + 5*n && raw[1] == n);
    for (i = 0; i < n; i++) {
        const uint8_t *p = raw + 11 + 5*i;
        assert(bdp_sign24(p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16) == counts[i]);
    }
    return 0;
}
