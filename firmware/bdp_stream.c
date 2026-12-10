/* SPDX-License-Identifier: MIT */
#include "bdp_stream.h"
#include "bdp_usb.h"

/* Absorb multiple command ACKs without blocking probing. */
#define N (4u * BDP_STREAM_BATCH)
#define LEASE_US 4000000u
extern unsigned char Init_Config[4];
uint8_t bdp_stream_mode_flags(void);

static uint32_t ticks[N], next_seq, last_tick, last_command;
static int32_t counts[N], last_counts;
static uint32_t saturated, dropped, gaps;
static uint8_t head, queued, divider, decim, requested, active, flags;
static uint8_t last_cfg, pending_baud;  /* 0 = none, 1 = slow, 2 = fast */

static unsigned adc_rate(void)
{
    switch (Init_Config[1]) {
    case 0x34: return 90;
    case 0xb4: return 1200;
    case 0xd4: return 2000;
    default: return 0;
    }
}

static int stream_allowed(void)
{
    return Init_Config[1] == 0xb4 && !(bdp_stream_mode_flags() & 12);
}

static void clear_queue(void)
{
    dropped += queued;
    head = queued = decim = 0;
    flags = 0;
}

void bdp_stream_sample(uint32_t tick, int32_t value)
{
    uint32_t dt = tick - last_tick;
    unsigned i;
    if (Init_Config[1] == last_cfg && last_cfg &&
        (last_cfg == 0xb4 ? (dt < 400 || dt > 1280) :
         last_cfg == 0xd4 ? (dt < 240 || dt > 770) : (dt < 5200 || dt > 17100))) {
        gaps++;
        flags |= 1;
    }
    last_cfg = Init_Config[1];
    last_tick = tick;
    last_counts = value;
    if (value == -8388608 || value == 8388607) {
        saturated++;
        flags |= 2;
    }
    if (!requested || !stream_allowed()) {
        if (active) clear_queue();
        active = 0;
        return;
    }
    if (!active) {
        active = 1;
        flags |= 4;   /* legacy mode interrupted stream */
    }
    if (++decim < divider) return;
    decim = 0;
    if (queued == N) {
        head = (head + BDP_STREAM_BATCH) & (N - 1u);
        queued -= BDP_STREAM_BATCH;
        dropped += BDP_STREAM_BATCH;
    }
    i = (head + queued++) & (N - 1u);
    ticks[i] = tick;
    counts[i] = value;
    next_seq++;
}

void bdp_stream_lease(void)
{
    last_command = bdp_clock_us();
}

int bdp_stream_control_busy(void)
{
    return pending_baud != 0;
}

uint8_t bdp_stream_command(char op, uint8_t addr, uint8_t *data, uint8_t *n)
{
    unsigned i;
    if (op == 'T' && !addr) {
        bdp_put_le(data, bdp_clock_us(), 4);
        *n = 4;
    } else if (op == 'D' && !addr) {
        data[0] = BDP_STREAM_PROTOCOL;
        data[1] = requested;
        data[2] = bdp_baud_fast;
        data[3] = bdp_stream_mode_flags();
        for (i = 0; i < 4; i++) data[4 + i] = Init_Config[i];
        bdp_put_le(data + 8, adc_rate(), 2);
        bdp_put_le(data + 10, active ? (divider == 3 ? 400 : 600) : 0, 2);
        bdp_put_le(data + 12, saturated, 4);
        bdp_put_le(data + 16, dropped, 4);
        bdp_put_le(data + 20, gaps, 4);
        bdp_put_le(data + 24, last_tick, 4);
        bdp_put_le(data + 28, (uint32_t)last_counts, 4);
        *n = 32;
    } else if (op == 'S' && addr <= 2) {
        if (addr && (!stream_allowed() || (addr == 2 && !bdp_baud_fast))) return 3;
        clear_queue();
        requested = addr;
        active = addr != 0;
        divider = addr == 1 ? 3 : 2;
    } else if (op == 'B' && addr <= 1) {
        if (requested || !bdp_uart_idle()) return 3;
        if (addr != bdp_baud_fast) pending_baud = addr + 1u;
    } else return 1;
    return 0;
}

void bdp_stream_service(void)
{
    if ((requested || bdp_baud_fast) && bdp_clock_us() - last_command > LEASE_US) {
        clear_queue();
        requested = active = 0;
        if (bdp_baud_fast) pending_baud = 1;
    }
    if (pending_baud) {
        if (bdp_uart_drained()) {
            bdp_uart_set_baud(pending_baud - 1u);
            pending_baud = 0;
        }
        return;
    }
    if (queued >= BDP_STREAM_BATCH && bdp_uart_idle()) {
        char frame[BDP_STREAM_WIRE_MAX];
        unsigned n = bdp_stream_encode(frame, ticks + head, counts + head,
                                        BDP_STREAM_BATCH, next_seq - queued, flags);
        if (!n || !bdp_uart_send(frame, n, 0)) dropped += BDP_STREAM_BATCH;
        else flags = 0;
        head = (head + BDP_STREAM_BATCH) & (N - 1u);
        queued -= BDP_STREAM_BATCH;
    }
}
