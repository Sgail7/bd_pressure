/* SPDX-License-Identifier: MIT */
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "pa.h"
#include "bdp_usb.h"
#include "bdp_stream.h"
#define GPIOA 0
#define GPIO_PIN_8 8
#define GPIO_PIN_13 13
#define GPIO_PIN_SET 1
#define GPIO_PIN_RESET 0
#define HAL_I2C_STATE_BUSY_TX_LISTEN 1
#define HAL_GPIO_WritePin(port, pin, val) ((void)0)
#define __disable_irq() ((void)0)
#define __enable_irq() ((void)0)
#define __get_PRIMASK() 0
#define __set_PRIMASK(val) ((void)(val))
static struct { int State; } hi2c1;
static uint32_t tick;
static uint32_t HAL_GetTick(void) { return tick; }
static uint8_t legacy_input[48];
static unsigned legacy_pos, legacy_len, reply_len;
static char response[128];
volatile uint16_t bdp_uart_errors, bdp_uart_drops;
int bdp_uart_get(void) { return legacy_pos < legacy_len ? legacy_input[legacy_pos++] : -1; }
int bdp_uart_send(const char *data, unsigned len, int priority)
{
    (void)priority;
    if (len >= sizeof(response)) return 0;
    memcpy(response, data, len);
    reply_len = len;
    return 1;
}
void USART2_printf(char *fmt, ...) { (void)fmt; }
#include "control.inc"

#ifdef BDP_ENABLE_STREAM
uint8_t bdp_baud_fast;
unsigned char Init_Config[4] = {14, 180, 16, 0};
uint32_t bdp_clock_us(void) { return tick * 1000u; }
int bdp_uart_idle(void) { return 1; }
int bdp_uart_drained(void) { return 1; }
void bdp_uart_set_baud(uint8_t fast) { bdp_baud_fast = fast; }
#endif

void begin(void)
{
    ram_i2c = R_CMD.version;
    memcpy(R_CMD.version, "pandapi3dv1\n", sizeof("pandapi3dv1\n"));
    R_CMD.THRHOLD_Z = 4;
    R_CMD.status_clk = ENDSTOP_OSR;
    R_CMD.invert_data = 1;
    R_CMD.ext_magic[0] = 0xbd; R_CMD.ext_magic[1] = 2;
}
void process(uint32_t word, uint32_t ms)
{
#ifdef BDP_ENABLE_STREAM
    int scaled = bdp_legacy_scale(bdp_sign24(word), R_CMD.invert_data);
#else
    int mag, flag;
    if (word & 0x800000) {
        flag = 1; mag = (~word & 0xffffff) + 1;
    } else { flag = 0; mag = word; }
    int scaled = (flag == R_CMD.invert_data ? -mag : mag) / 1000 + 6000;
#endif
    if (ms / 2 != tick / 2) tim14_n++;
    tick = ms;
    bdp_last_raw = scaled;
    bdp_sample_seq++;
    bdp_sample_tick = tick;
    raw_dat[r_index++] = scaled;
    if (R_CMD.status_clk == PA_OSR) Pressure_advance();
    else process_triggered();
    if (R_CMD.set_normal == 1 || normal_z == 0) {
        R_CMD.set_normal = 2;
        find_normal_endstop(raw_dat, r_index, 1);
        set_open(0);
    }
}
unsigned command(const char *msg, char *out)
{
    legacy_pos = reply_len = 0;
    legacy_len = strlen(msg);
    if (legacy_len >= sizeof(legacy_input)) return 0;
    memcpy(legacy_input, msg, legacy_len);
    do bdp_usb_poll(); while (legacy_pos < legacy_len);
    memcpy(out, response, reply_len);
    return reply_len;
}
int baseline(void) { return normal_z; }
int triggered(void) { return end_z; }
