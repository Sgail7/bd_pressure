/* USB register protocol v1. Portable parser; no allocation, printf or HAL.
 * Requests: @IIII[R|W|V]AALL[DATA]*CCCC;
 * Replies:  @IIIISSLLQQQQQQQQTTTTTTTT[DATA]*CCCC\n
 * Hex fields, CRC16-CCITT-FALSE over bytes between @ and *.
 * W accepts exactly one byte, R at most 32 bytes, V takes AA=LL=0.
 * Q = ADC sample sequence, T = time of that ADC sample (ms).
 */
#include "bdp_usb.h"
#include <string.h>

static char input[24];
static uint8_t used, dropping, session_ready;
static const char hex[] = "0123456789ABCDEF";

uint16_t bdp_crc16(const char *data, unsigned len)
{
    uint16_t crc = 0xffff;
    unsigned i;
    while (len--) {
        crc ^= (uint16_t)(uint8_t)*data++ << 8;
        for (i = 0; i < 8; i++)
            crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
    }
    return crc;
}
static int nibble(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}
static int number(const char *s, unsigned n, uint32_t *v)
{
    *v = 0;
    while (n--) {
        int x = nibble(*s++);
        if (x < 0) return 0;
        *v = (*v << 4) | (unsigned)x;
    }
    return 1;
}
static void emit_hex(char *s, uint32_t v, unsigned n)
{
    while (n) { s[--n] = hex[v & 15]; v >>= 4; }
}
static void reply(uint16_t id, uint8_t status, const uint8_t *data, uint8_t len)
{
    char out[96];
    unsigned i, pos = 25;
    out[0] = '@';
    emit_hex(out + 1, id, 4);
    emit_hex(out + 5, status, 2);
    emit_hex(out + 7, len, 2);
    emit_hex(out + 9, bdp_sample_seq, 8);
    emit_hex(out + 17, bdp_sample_tick, 8);
    for (i = 0; i < len; i++) { emit_hex(out + pos, data[i], 2); pos += 2; }
    out[pos] = '*';
    emit_hex(out + pos + 1, bdp_crc16(out + 1, pos - 1), 4);
    out[pos + 5] = '\n';
    bdp_uart_send(out, pos + 6, 1);
}
static void framed(void)
{
    uint32_t id, addr, len, crc, value;
    uint8_t data[BDP_USB_MAX_DATA], status = 1, n = 0;
    unsigned star;
    /* Includes leading @, excludes terminating semicolon. */
    if (used < 15) return;
    star = used - 5;
    if (input[star] != '*' || !number(input + star + 1, 4, &crc)
        || crc != bdp_crc16(input + 1, star - 1)
        || !number(input + 1, 4, &id)
        || !number(input + 6, 2, &addr)
        || !number(input + 8, 2, &len)) return;
    /* After any MCU reset, a new V handshake is mandatory. Active guards
     * fail closed rather than silently accepting a reset baseline/threshold. */
    if (input[5] != 'V' && !session_ready) { reply((uint16_t)id, 5, data, 0); return; }
    if (input[5] == 'R' && star == 10 && len && len <= BDP_USB_MAX_DATA) {
        status = bdp_reg_read((uint8_t)addr, (uint8_t)len, data);
        if (!status) n = (uint8_t)len;
    } else if (input[5] == 'W' && star == 12 && len == 1
               && number(input + 10, 2, &value)) {
        status = bdp_reg_write((uint8_t)addr, (uint8_t)value);
    } else if (input[5] == 'V' && star == 10 && addr == 0 && len == 0) {
        n = sizeof(BDP_USB_BUILD) - 1;
        memcpy(data, BDP_USB_BUILD, n);
        session_ready = 1;
        status = 0;
    }
    reply((uint16_t)id, status, data, n);
}
void bdp_usb_poll(void)
{
    int c;
    while ((c = bdp_uart_get()) != -1) {
        if (c == -2) { used = 0; dropping = 1; continue; }
        if (c == '@') { used = 1; input[0] = '@'; dropping = 0; continue; }
        if (c == ';') {
            if (!dropping && used) {
                input[used] = 0;
                if (input[0] == '@') framed();
                else bdp_legacy_command(input);
            }
            used = dropping = 0;
            continue;
        }
        if (c == '\r' || c == '\n') continue;
        if (dropping) continue;
        if (used >= sizeof(input) - 1) { dropping = 1; continue; }
        input[used++] = (char)c;
    }
}
