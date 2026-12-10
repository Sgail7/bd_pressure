/* SPDX-License-Identifier: MIT */
#ifndef BDP_STREAM_H
#define BDP_STREAM_H
#include <stdint.h>

#define BDP_STREAM_BATCH 8u
#define BDP_STREAM_WIRE_MAX 56u
#define BDP_STREAM_PROTOCOL 1u

static inline int32_t bdp_sign24(uint32_t bits)
{
    return (int32_t)(bits ^ 0x800000u) - 0x800000;
}

/* Preserve baseline polarity and C truncation toward zero. */
static inline int32_t bdp_legacy_scale(int32_t counts, uint8_t invert)
{
    int32_t mag = counts < 0 ? -counts : counts;
    return ((counts < 0) == invert ? -mag : mag) / 1000 + 6000;
}

unsigned bdp_stream_encode(char *wire, const uint32_t *ticks,
                           const int32_t *counts, unsigned n,
                           uint32_t first_seq, uint8_t flags);
void bdp_put_le(uint8_t *out, uint32_t val, unsigned n);

uint32_t bdp_clock_us(void);
int bdp_uart_idle(void);
int bdp_uart_drained(void);
void bdp_uart_set_baud(uint8_t fast);
extern uint8_t bdp_baud_fast;
uint8_t bdp_stream_command(char op, uint8_t addr, uint8_t *data, uint8_t *n);
void bdp_stream_lease(void);
int bdp_stream_control_busy(void);
void bdp_stream_sample(uint32_t tick, int32_t counts);
void bdp_stream_service(void);
#endif
