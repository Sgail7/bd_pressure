#ifndef BDP_PA_WINDOW_H
#define BDP_PA_WINDOW_H
#include <stdint.h>
/* USB registers 108..139: id16, state8, event_count8, tick32,
 * res/lk/rk/Hk/Ha int32[5], sample_sequence32, all little endian.
 * state 0 idle, 1 collecting, 2 closed; accept only closed count == 1. */
extern uint8_t bdp_pa_window[32];
void bdp_pa_window_open(uint16_t id);
void bdp_pa_window_close(void);
void bdp_pa_window_abort(void);
void bdp_pa_window_event(const int32_t metrics[5], uint32_t tick, uint32_t seq);
#endif
