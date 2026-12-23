/* z502-patch — stage-3 loader diagnostic block (TEXT_INIT spare slot 0xC1).
 * Pure-RO freestanding code; the block itself is fixed RW RAM. */
#include "z502_ldiag.h"

typedef unsigned int u32;
typedef unsigned short u16;

void z502_ldiag_init(void) {
    volatile unsigned char *p = (volatile unsigned char *)(unsigned long)FW_LOADER_DIAG_VA;
    volatile z502_ldiag_t *d = z502_ldiag();
    unsigned int i;
    for (i = 0u; i < (unsigned int)FW_LOADER_DIAG_SIZE; ++i) p[i] = 0u;
    d->magic = Z502_LDIAG_MAGIC;
    d->abi = (u16)Z502_LDIAG_ABI;
    d->struct_size = (u16)Z502_LDIAG_STRUCT_SIZE;
    __asm__ volatile("dmb ishst" ::: "memory");
}

int z502_ldiag_valid(void) {
    volatile z502_ldiag_t *d = z502_ldiag();
    return d->magic == Z502_LDIAG_MAGIC &&
           d->abi == (u16)Z502_LDIAG_ABI &&
           d->struct_size == (u16)Z502_LDIAG_STRUCT_SIZE;
}
