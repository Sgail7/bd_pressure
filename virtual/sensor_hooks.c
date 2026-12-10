/* SPDX-License-Identifier: MIT */
/* Native stand-ins for UART, GPIO and register side effects only. */
#include "bdp_usb.h"
#include "bdp_stream.h"
#include <string.h>

uint32_t bdp_sample_seq, bdp_sample_tick;
volatile uint16_t bdp_uart_errors, bdp_uart_drops;
uint8_t bdp_baud_fast;
unsigned char Init_Config[4] = {14, 0xb4, 16, 0};
static uint8_t regs[108] = {[48] = 2, [50] = 4};
static uint8_t rx[4096], tx[256];
static unsigned rx_pos, rx_len, tx_len, in_flight;
static uint32_t clock_us;
static int32_t legacy_raw;

uint32_t bdp_clock_us(void) { return clock_us; }
uint8_t bdp_stream_mode_flags(void)
{
    return (regs[48] == 7 ? 4 : 0) | (regs[49] ? 8 : 0) | (regs[57] & 1 ? 2 : 0);
}
int bdp_uart_idle(void) { return !in_flight && !tx_len; }
int bdp_uart_drained(void) { return bdp_uart_idle(); }
void bdp_uart_set_baud(uint8_t fast) { bdp_baud_fast = fast; }
int bdp_uart_get(void) { return rx_pos == rx_len ? -1 : rx[rx_pos++]; }
int bdp_uart_send(const char *data, unsigned len, int priority)
{
    unsigned free = sizeof(tx) - 1 - tx_len - in_flight;
    if (len > free || (!priority && free - len < 96)) {
        bdp_uart_drops++;
        return 0;
    }
    memcpy(tx + tx_len, data, len);
    tx_len += len;
    return 1;
}
uint8_t bdp_reg_read(uint8_t addr, uint8_t len, uint8_t *out)
{
    uint8_t all[108];
    if ((unsigned)addr + len > 108) return 1;
    memcpy(all, regs, sizeof(all));
    memcpy(all, "pandapi3dv1\n", sizeof("pandapi3dv1\n"));
    all[54] = 0xbd; all[55] = 2;
    bdp_put_le(all + 72, bdp_sample_seq, 4);
    bdp_put_le(all + 76, bdp_sample_tick, 4);
    bdp_put_le(all + 80, (uint32_t)legacy_raw, 4);
    memcpy(all + 88, BDP_USB_BUILD, sizeof(BDP_USB_BUILD));
    bdp_put_le(all + 104, bdp_uart_errors, 2);
    bdp_put_le(all + 106, bdp_uart_drops, 2);
    memcpy(out, all + addr, len);
    return 0;
}
uint8_t bdp_reg_write(uint8_t addr, uint8_t value)
{
    switch (addr) {
    case 48:
        if (value != 2 && value != 7) return 1;
        if (regs[57] & 1) return 3;
        Init_Config[1] = value == 7 ? 0x34 : 0xb4;
        break;
    case 49: case 53:
        if (value > 1) return 1;
        break;
    case 50: if (!value) return 1; break;
    case 52: if (value != 1 || regs[48] != 2) return 3; break;
    case 56:
        if (value > 1 || regs[48] != 2) return 3;
        regs[57] = value;
        break;
    default: return 2;
    }
    regs[addr] = value;
    return 0;
}
void bdp_legacy_command(const char *cmd) { (void)cmd; }

void sim_push(const uint8_t *data, unsigned len)
{
    if (rx_pos) memmove(rx, rx + rx_pos, rx_len - rx_pos);
    rx_len -= rx_pos;
    rx_pos = 0;
    if (len > sizeof(rx) - rx_len) {
        rx_len = 0;
        bdp_uart_errors++;
        return;
    }
    memcpy(rx + rx_len, data, len);
    rx_len += len;
}
void sim_step(uint32_t clock, uint32_t tick, int32_t raw, unsigned flight, unsigned adc)
{
    clock_us = clock;
    in_flight = flight < sizeof(tx) ? flight : sizeof(tx) - 1;
    if (adc) {
        bdp_sample_seq++;
        bdp_sample_tick = tick / 1000; /* sufficient for register freshness tests */
        legacy_raw = bdp_legacy_scale(raw, regs[53]);
        bdp_stream_sample(tick, raw);
        bdp_usb_poll();
    }
    bdp_stream_service();
}
unsigned sim_pull(uint8_t *out)
{
    unsigned n = tx_len;
    memcpy(out, tx, n);
    tx_len = 0;
    return n;
}
int32_t sim_signed24(uint32_t word) { return bdp_sign24(word); }
int32_t sim_legacy_scale(int32_t n, unsigned inv) { return bdp_legacy_scale(n, inv); }
