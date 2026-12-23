#ifndef Z502_MEM_H
#define Z502_MEM_H

#include "fw_api.h"

static inline void z502_zero_vol(volatile unsigned char *p, unsigned int n) {
    while (n--) *p++ = 0u;
}

static inline void z502_copy_to_vol(volatile unsigned char *dst, const unsigned char *src, unsigned int n) {
    unsigned int i;
    for (i = 0u; i < n; ++i) dst[i] = src[i];
}

/* Clean D-cache to PoC over [addr, addr + len) using 64-byte Cortex-A53 lines. */
static inline void z502_mem_dcache_clean(const void *addr, unsigned long len) {
    if (!addr || len == 0ul) return;
#if defined(__aarch64__)
    unsigned long start = ((unsigned long)addr) & ~63ul;
    unsigned long end = (unsigned long)addr + len;
    unsigned long p;
    if (end < (unsigned long)addr) return;
    for (p = start; p < end; p += 64ul) {
        __asm__ volatile("dc cvac, %0" :: "r"(p) : "memory");
    }
    __asm__ volatile("dsb sy" ::: "memory");
#else
    (void)addr;
    (void)len;
#endif
}

/* Clean & invalidate D-cache to PoC over [addr, addr + len) (64B lines, DMA safe). */
static inline void z502_mem_dcache_civac(void *addr, unsigned long len) {
    if (!addr || len == 0ul) return;
#if defined(__aarch64__)
    unsigned long start = ((unsigned long)addr) & ~63ul;
    unsigned long end = (unsigned long)addr + len;
    unsigned long p;
    if (end < (unsigned long)addr) return;
    for (p = start; p < end; p += 64ul) {
        __asm__ volatile("dc civac, %0" :: "r"(p) : "memory");
    }
    __asm__ volatile("dsb sy" ::: "memory");
#else
    (void)addr;
    (void)len;
#endif
}

#endif /* Z502_MEM_H */
