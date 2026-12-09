/* Native test hooks around actual firmware parser/formatter, not target HAL. */
#include "bdp_usb.h"
#include <string.h>
static unsigned char registers[256];
static char rx[8192], tx[8192];
static unsigned rx_used, rx_pos, tx_used, writes, legacy;
uint32_t bdp_sample_seq = 1234, bdp_sample_tick = 5678;
volatile uint16_t bdp_uart_errors, bdp_uart_drops;
int bdp_uart_get(void) { return rx_pos == rx_used ? -1 : (unsigned char)rx[rx_pos++]; }
int bdp_uart_send(const char *data, unsigned len, int priority)
{
    (void)priority;
    if (tx_used + len >= sizeof(tx)) return 0;
    memcpy(tx + tx_used, data, len); tx_used += len; tx[tx_used] = 0;
    return 1;
}
uint8_t bdp_reg_read(uint8_t addr, uint8_t len, uint8_t *out)
{
    if ((unsigned)addr + len > 108) return 1;
    memcpy(out, registers + addr, len); return 0;
}
uint8_t bdp_reg_write(uint8_t addr, uint8_t value)
{
    if (addr != 48 && addr != 49 && addr != 50 && addr != 52 && addr != 53 && addr != 56) return 2;
    registers[addr] = value; writes++; return 0;
}
void bdp_legacy_command(const char *s) { (void)s; legacy++; }
const char *feed(const char *s)
{
    unsigned len = strlen(s);
    if (len > sizeof(rx)) return "";
    memcpy(rx, s, len); rx_used = len; rx_pos = tx_used = 0; tx[0] = 0;
    bdp_usb_poll(); return tx;
}
void set_register(unsigned addr, unsigned value) { registers[addr] = value; }
unsigned write_count(void) { return writes; }
unsigned legacy_count(void) { return legacy; }
int format_int(char *out, unsigned cap, int n) { return bdp_format(out, cap, "%d", n); }
