#include "bdp_usb.h"
#include <assert.h>
#include <limits.h>
#include <string.h>
extern const char *feed(const char *s);
extern unsigned write_count(void);
static unsigned state = 1234567;
static unsigned random32(void) { state ^= state << 13; state ^= state >> 17; state ^= state << 5; return state; }
int main(void)
{
    static const char alphabet[] = "@*;0123456789ABCDEFRWVxyz\n";
    char junk[300], request[32], out[32];
    unsigned i, j, n;
    bdp_format(out, sizeof(out), "%d", INT_MIN);
    assert(!strcmp(out, "-2147483648"));
    /* Valid handshake, then malformed traffic must never trigger a write. */
    bdp_format(request, sizeof(request), "%s", "@0001V0000*");
    {
        const char *hex = "0123456789ABCDEF";
        unsigned crc = bdp_crc16(request + 1, 9);
        for (i = 0; i < 4; i++) request[11 + i] = hex[(crc >> (12 - 4 * i)) & 15];
        request[15] = ';'; request[16] = 0;
    }
    feed(request);
    for (i = 0; i < 100000; i++) {
        n = random32() % (sizeof(junk) - 2);
        for (j = 0; j < n; j++) junk[j] = alphabet[random32() % (sizeof(alphabet) - 1)];
        junk[n++] = ';'; junk[n] = 0;
        feed(junk);
    }
    assert(write_count() == 0);
    return 0;
}
