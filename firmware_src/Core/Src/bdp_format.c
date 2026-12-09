/* Minimal bounded integer/string formatter: no libc printf, heap or floats. */
#include "bdp_usb.h"
#include <limits.h>
int bdp_vformat(char *out, unsigned cap, const char *fmt, va_list args)
{
    unsigned n = 0;
    if (!cap) return -1;
    while (*fmt) {
        char digits[10];
        const char *s;
        unsigned value, count = 0;
        int v;
        if (*fmt != '%') {
            if (n + 1 >= cap) return -1;
            out[n++] = *fmt++;
            continue;
        }
        fmt++;
        switch (*fmt++) {
        case 'd':
            v = va_arg(args, int);
            if (v < 0) {
                if (n + 1 >= cap) return -1;
                out[n++] = '-';
            }
            value = v < 0 ? 0u - (unsigned)v : (unsigned)v;
            do { digits[count++] = '0' + value % 10; value /= 10; } while (value);
            if (n + count >= cap) return -1;
            while (count) out[n++] = digits[--count];
            break;
        case 's':
            s = va_arg(args, const char *);
            while (*s) {
                if (n + 1 >= cap) return -1;
                out[n++] = *s++;
            }
            break;
        case '%':
            if (n + 1 >= cap) return -1;
            out[n++] = '%'; break;
        default: return -1;
        }
    }
    out[n] = 0;
    return (int)n;
}
int bdp_format(char *out, unsigned cap, const char *fmt, ...)
{
    int n;
    va_list args;
    va_start(args, fmt);
    n = bdp_vformat(out, cap, fmt, args);
    va_end(args);
    return n;
}
