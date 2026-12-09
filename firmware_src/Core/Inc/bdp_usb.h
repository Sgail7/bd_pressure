#ifndef BDP_USB_H
#define BDP_USB_H
#include <stdint.h>
#include <stdarg.h>
int bdp_vformat(char *out, unsigned cap, const char *fmt, va_list args);
int bdp_format(char *out, unsigned cap, const char *fmt, ...);
#define BDP_USB_BUILD "bdp-usb-1.0.0"
#define BDP_USB_MAX_DATA 32
/* Hardware UART: existing CH340E connection, PA11/12 remapped to PA9/10. */
void bdp_uart_init(void);
int bdp_uart_get(void);
int bdp_uart_send(const char *data, unsigned len, int priority);
extern volatile uint16_t bdp_uart_errors, bdp_uart_drops;
void bdp_usb_poll(void);
uint16_t bdp_crc16(const char *data, unsigned len);
/* Hooks run only in main loop, never in interrupt context. */
uint8_t bdp_reg_read(uint8_t addr, uint8_t len, uint8_t *out);
uint8_t bdp_reg_write(uint8_t addr, uint8_t value);
void bdp_legacy_command(const char *command);
extern uint32_t bdp_sample_seq, bdp_sample_tick;
#endif
