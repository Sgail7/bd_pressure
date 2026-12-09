/* Pressure waveform features, retaining upstream score definition.
 * Signed samples and explicit history bounds avoid unsigned wrap, truncated
 * edge indices and reads before/after available ADC history.
 */
#include <stdint.h>
#include <stdlib.h>
#include "pa.h"
#include "bdp_usb.h"
extern uint8_t *ram_i2c;
extern int raw_dat[RAW_DATE_LEN], r_index;
void USART2_printf(char *fmt, ...);
void bdp_pa_ready(const int32_t metrics[5]);
int normal, threshold = 2;
static int normal_valid;
void pa_reset_state(void) { normal = 0; threshold = 2; normal_valid = 0; }

void find_normal(const int *data, int length)
{
    int i, avg = 0, min;
    if (length < 20 || length > RAW_DATE_LEN) return;
    for (i = length - 20; i < length; i++) avg += data[i];
    avg /= 20;
    for (i = length - 20; i < length; i++) if (abs(data[i] - avg) >= 2) return;
    if (!normal_valid) { normal = avg; normal_valid = 1; threshold = 2; return; }
    if (abs(avg - normal) < 2) return;
    min = normal - 2;
    for (i = 1; i < length; i++) if (data[i] < min) min = data[i];
    normal = avg;
    threshold = (normal - min) / 2;
    if (threshold > 10) threshold = 10;
    if (threshold < 2) threshold = 2;
}

int has_plus(const int *data, int length)
{
    int i, j, below;
    if (!normal_valid || threshold < 2 || length < SAMPLES / 2 || length > r_index || length > RAW_DATE_LEN) return 0;
    if (data[length - 1] < normal - threshold || data[length - 2] < normal - threshold) return 0;
    for (i = length - 3; i > 10; i--) {
        below = 1;
        for (j = 0; j < 6; j++) if (data[i - j] > normal - threshold) below = 0;
        if (below) return i;
    }
    return 0;
}

int get_low_value(const int *data, int length)
{
    int i, count = 0, min, max = 0, left = -1, right = -1;
    int high_left = -1, high_right = -1, avg = 0;
    int hl = 0, ll = 0, lr = 0, hr = 0, hk, score;
    int32_t metrics[5];
    if (length < 12 || length + SAMPLES + 5 >= r_index || r_index > RAW_DATE_LEN) return 0;
    min = data[length - 1];
    for (i = length - 1; i >= 0 && data[i] <= normal - threshold; i--) {
        if (++count > 2 * SAMPLES) return 0;
        if (data[i] < min) min = data[i];
    }
    if (count < 5 || min >= data[length - 1] || length - 1 - count < 6) return 0;
    for (i = length - 1 - count; i < length; i++) {
        if (data[i] - data[i + 1] > max - 1) { max = data[i] - data[i + 1]; left = i + 1; }
    }
    if (left < 6) return 0;
    for (i = left; i >= 6; i--) {
        avg = (data[i-1] + data[i-2] + data[i-3] + data[i-4] + data[i-5] + data[i-6]) / 6;
        if (data[i] >= data[i-1] && data[i] >= avg) { high_left = i; break; }
    }
    for (i = length - 1; i < length + SAMPLES - 6; i++) {
        avg = (data[i+1] + data[i+2] + data[i+3] + data[i+4] + data[i+5] + data[i+6]) * 10 / 6;
        if (data[i] >= data[i+1] && data[i] * 10 >= avg) { high_right = i; break; }
    }
    max = 0;
    right = left;
    for (i = length - 1; i > left; i--) {
        if (data[i] - data[i-1] > max - 1) { max = data[i] - data[i-1]; right = i; }
        if (data[i] <= data[i-1] && right > left) break;
    }
    if (high_left < 4 || high_right < 0 || high_right + 4 >= r_index
        || left + 4 >= r_index || right < 4 || left <= high_left || high_right <= right) return 0;
    for (i = 0; i < 5; i++) {
        hl += data[high_left - i]; ll += data[left + i];
        lr += data[right - i]; hr += data[high_right + i];
    }
    hl = hl * 10 / 5; ll = ll * 10 / 5; lr = lr * 10 / 5; hr = hr * 10 / 5;
    hk = (data[high_right] + data[high_right + 1]) * 10 / 2;
    metrics[1] = left - high_left;
    metrics[2] = high_right - right;
    metrics[3] = hk - avg;
    metrics[4] = hr - hl;
    score = abs(hk - avg) / 10 + metrics[2] + abs(hr - hl) / 10 + metrics[1];
    metrics[0] = score;
    bdp_pa_ready(metrics);
    if (bdp_format((char *)ram_i2c + 16, 32, "R:%d,%d,%d,%d,%d\n",
                   score, (int)metrics[1], (int)metrics[2], (int)metrics[3], (int)metrics[4]) < 0)
        ram_i2c[16] = 0;
    else USART2_printf("%s", ram_i2c + 16);
    return score + 1; /* zero means no waveform; a perfect score of zero is valid */
}
