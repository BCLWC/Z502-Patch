/* z502-patch — stage-3 read-only executable alias mapping.
 *
 * Pure-RO freestanding code; the page tables live in heap RAM (identity-mapped,
 * so table PA == VA). All writes are plain stores; a single 64-bit L1 entry is
 * installed after full validation, then dsb ishst + tlbi vmalle1is + dsb ish +
 * isb (the same barrier sequence stock uses around its table build at 0x401605a0).
 */
#include "z502_alias.h"

typedef unsigned int u32;
typedef unsigned long u64;

#define RAM_LO 0x0A00000000ull
#define RAM_HI 0x0B00000000ull

static int ttbr_plausible(unsigned long *l1_out) {
    unsigned long ttbr0 = *(volatile unsigned long *)(unsigned long)FW_MMU_TTBR0_VAR_VA;
    unsigned long base = ttbr0 & ~0xFFFull;
    if ((ttbr0 & 0xFFFull) != 0u || base < RAM_LO || base >= RAM_HI) return 0;
    *l1_out = base;
    return 1;
}

static volatile unsigned long *l1_table(void) {
    unsigned long base = 0ul;
    (void)ttbr_plausible(&base);
    return (volatile unsigned long *)base;
}

static void alias_barrier(void) {
    __asm__ volatile("dsb ishst\n\ttlbi vmalle1is\n\tdsb ish\n\tisb" ::: "memory");
}

unsigned long z502_alias_va_of(unsigned long va) {
    return (unsigned long)FW_MMU_ALIAS_VA_BASE + (va & (unsigned long)FW_MMU_ALIAS_OFF_MASK) + (va & 0xFFFull);
}

unsigned int z502_alias_map(unsigned long tables_va, unsigned long buf_va, unsigned int buf_len) {
    volatile unsigned long *l1;
    volatile unsigned long *l2;
    volatile unsigned long *l3a;
    volatile unsigned long *l3b;
    unsigned long start, end, page, region_first, region_last, l2p;
    unsigned int i;

    if (tables_va < RAM_LO || tables_va + Z502_ALIAS_TABLES_BYTES > RAM_HI) {
        return Z502_ALIAS_ERR_HEAP_VA;
    }
    if (buf_va < RAM_LO || buf_va + buf_len > RAM_HI) return Z502_ALIAS_ERR_HEAP_VA;

    {
        unsigned long ttbr0 = *(volatile unsigned long *)(unsigned long)FW_MMU_TTBR0_VAR_VA;
        if ((ttbr0 & 0xFFFull) != 0u || (ttbr0 & ~0xFFFull) < RAM_LO ||
            (ttbr0 & ~0xFFFull) >= RAM_HI) {
            return Z502_ALIAS_ERR_TTBR;
        }
    }
    /* the heap block has unknown alignment: pick the first 4 KiB-aligned page
     * inside it; a 0x4000-byte block always contains a 3-page aligned window */
    l2p = (tables_va + 0xFFFull) & ~0xFFFull;
    if (l2p + 0x3000ul > tables_va + Z502_ALIAS_TABLES_BYTES) return Z502_ALIAS_ERR_HEAP_VA;
    l1 = l1_table();
    l2 = (volatile unsigned long *)l2p;
    l3a = (volatile unsigned long *)(l2p + 0x1000ul);
    l3b = (volatile unsigned long *)(l2p + 0x2000ul);

    if (l1[FW_MMU_ALIAS_L1_SLOT] != 0ul) return Z502_ALIAS_ERR_OCCUPIED;

    for (i = 0u; i < 512u; ++i) { l2[i] = 0ul; l3a[i] = 0ul; l3b[i] = 0ul; }

    start = buf_va & ~0xFFFull;
    end = (buf_va + buf_len + 0xFFFull) & ~0xFFFull;
    region_first = start >> 21;
    region_last = (end - 0x1000ul) >> 21;
    if (region_last - region_first >= 2ul) return Z502_ALIAS_ERR_RANGE;

    for (page = start; page < end; page += 0x1000ul) {
        unsigned long l3va = ((page >> 21) & 1ul) ? (unsigned long)l3b : (unsigned long)l3a;
        unsigned int l3idx = (unsigned int)((page >> 12) & 0x1FFu);
        if (l3va == (unsigned long)l3a) l3a[l3idx] = page | (unsigned long)Z502_ALIAS_PAGE_FLAGS;
        else l3b[l3idx] = page | (unsigned long)Z502_ALIAS_PAGE_FLAGS;
    }
    {
        unsigned long r;
        for (r = region_first; r <= region_last; ++r) {
            l2[(unsigned int)(r & 0x1FFul)] =
                (((r & 1ul) ? (unsigned long)l3b : (unsigned long)l3a)) | (unsigned long)Z502_ALIAS_L2_L3_FLAGS;
        }
    }

    /* Publish tables before the L1 entry becomes visible. */
    __asm__ volatile("dmb ishst" ::: "memory");
    l1[FW_MMU_ALIAS_L1_SLOT] = l2p | (unsigned long)Z502_ALIAS_L2_L3_FLAGS;
    alias_barrier();
    return Z502_ALIAS_ERR_OK;
}

void z502_alias_unmap(void) {
    unsigned long base;
    volatile unsigned long *l1;
    if (!ttbr_plausible(&base)) return;          /* never write through an implausible TTBR */
    l1 = (volatile unsigned long *)base;
    if (l1[FW_MMU_ALIAS_L1_SLOT] != 0ul) {
        l1[FW_MMU_ALIAS_L1_SLOT] = 0ul;
        alias_barrier();
    }
}
