#include "pa.h"
#include "bdp_pa_window.h"
#include <assert.h>
#include <stdint.h>
#include <string.h>
int raw_dat[RAW_DATE_LEN], r_index;
static uint8_t registers[72];
uint8_t *ram_i2c = registers;
extern int normal, threshold;
static unsigned events;
void USART2_printf(char *format, ...) { (void)format; }
void bdp_pa_ready(const int32_t metrics[5])
{
    events++;
    bdp_pa_window_event(metrics, 12345, 67890);
}
static unsigned rng = 8192;
static unsigned next(void) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng; }
int main(void)
{
    int i, n, before;
    int32_t metrics[] = {10, 2, 3, -4, -5};
    bdp_pa_window_event(metrics, 1, 2); assert(!bdp_pa_window[3]);
    bdp_pa_window_open(1234);
    assert(bdp_pa_window[0] == 210 && bdp_pa_window[1] == 4);
    bdp_pa_window_event(metrics, 1, 2); assert(bdp_pa_window[3] == 1);
    bdp_pa_window_event(metrics, 10, 20); assert(bdp_pa_window[3] == 2);
    assert(bdp_pa_window[4] == 1); /* first event retained, ambiguity counted */
    bdp_pa_window_close(); bdp_pa_window_event(metrics, 30, 40);
    assert(bdp_pa_window[2] == 2 && bdp_pa_window[3] == 2);
    bdp_pa_window_open(2000); assert(!bdp_pa_window[3]);
    bdp_pa_window_abort(); bdp_pa_window_event(metrics, 1, 2); assert(!bdp_pa_window[3]);
    /* Regression: edge index above 255 must not truncate to char. */
    r_index = 500; normal = 6000; threshold = 2;
    for (i = 0; i < RAW_DATE_LEN; i++) raw_dat[i] = 6000;
    pa_reset_state(); find_normal(raw_dat, 30);
    assert(normal == 6000 && threshold == 2);
    for (i = 400; i <= 410; i++) raw_dat[i] = 5900;
    assert(has_plus(raw_dat, 430) == 410);
    /* Known pressure dip and rise; test signed and positive baselines. */
    for (before = -100; before <= 6000; before += 6100) {
        normal = before; r_index = 200; threshold = 2;
        for (i = 0; i < RAW_DATE_LEN; i++) raw_dat[i] = before;
        for (i = 100; i < 110; i++) raw_dat[i] = before - 100;
        for (i = 110; i < 120; i++) raw_dat[i] = before - 100 + (i - 110) * 10;
        bdp_pa_window_open(2001);
        assert(get_low_value(raw_dat, 119) > 0);
        assert(bdp_pa_window[3] == 1);
    }
    /* All history boundaries and realistic ADC values; sanitizer checks bounds. */
    for (n = 0; n < 200000; n++) {
        r_index = next() % (RAW_DATE_LEN + 1);
        normal = (int)(next() % 17000) - 2500;
        threshold = 2 + next() % 9;
        for (i = 0; i < RAW_DATE_LEN; i++) raw_dat[i] = (int)(next() % 17000) - 2500;
        i = (int)(next() % (RAW_DATE_LEN + 20)) - 10;
        find_normal(raw_dat, i);
        has_plus(raw_dat, i);
        get_low_value(raw_dat, i);
    }
    return 0;
}
