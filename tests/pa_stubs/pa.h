#ifndef TEST_PA_H
#define TEST_PA_H
#define SAMPLES 30
#define RAW_DATE_LEN 768
void pa_reset_state(void);
void find_normal(const int *data, int length);
int has_plus(const int *data, int length);
int get_low_value(const int *data, int length);
#endif
