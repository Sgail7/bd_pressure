/* Candidate-scoped capture. Old waveforms cannot cross an OPEN boundary.
 * Multiple detected events are counted, not silently substituted/averaged.
 */
#include "bdp_pa_window.h"
#include <string.h>
uint8_t bdp_pa_window[32];
static void put32(uint8_t *p, uint32_t n)
{
    unsigned i;
    for (i = 0; i < 4; i++) { p[i] = n & 255; n >>= 8; }
}
void bdp_pa_window_open(uint16_t id)
{
    memset(bdp_pa_window, 0, sizeof(bdp_pa_window));
    bdp_pa_window[0] = id & 255;
    bdp_pa_window[1] = id >> 8;
    bdp_pa_window[2] = 1;
}
void bdp_pa_window_close(void)
{
    if (bdp_pa_window[2] == 1) bdp_pa_window[2] = 2;
}
void bdp_pa_window_abort(void) { bdp_pa_window[2] = 0; }
void bdp_pa_window_event(const int32_t metrics[5], uint32_t tick, uint32_t seq)
{
    unsigned i;
    if (bdp_pa_window[2] != 1) return;
    if (bdp_pa_window[3] < 255) bdp_pa_window[3]++;
    if (bdp_pa_window[3] != 1) return;
    put32(bdp_pa_window + 4, tick);
    for (i = 0; i < 5; i++) put32(bdp_pa_window + 8 + 4 * i, (uint32_t)metrics[i]);
    put32(bdp_pa_window + 28, seq);
}
