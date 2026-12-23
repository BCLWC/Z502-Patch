/*
 * EXPERIMENTAL — not registered by any default preset and not included in a
 * zplugin build.
 *
 * One-shot proof of the stock MMU mapping service:
 *   heap-owned RW identity page
 *     -> stock range check
 *     -> stock executable mapping at a fresh fixed VA
 *     -> stock TLB and I-cache maintenance
 *     -> call a two-instruction function
 *     -> stock unmap, cache maintenance, then heap free.
 *
 * The host context must be a normal RTOS task. The intended call is from the
 * input-event worker after the Gate contract is valid and ticks>=40.
 *
 * No PTE, TTBR or TLBI instruction is emitted here. All mapping and
 * synchronization are delegated to the stock service audited in
 * docs/reference/stage3-redesign.md §8.
 */
#include "fw_api.h"
#include "z502_gate.h"

typedef unsigned char u8;
typedef unsigned short u16;
typedef short s16;
typedef unsigned int u32;
typedef int s32;
typedef unsigned long long u64;

#define PROBE_ABI             1u
#define PROBE_MAGIC           0x504d325au  /* "Z2MP" */
#define PROBE_REGION_SIZE     51u
#define PROBE_MIN_GATE_TICKS  40u
#define PROBE_HEAP_BYTES      0x2000u
#define PROBE_PAGE_SIZE       0x1000u
#define PROBE_RAM_LOW         0x0a00000000ull
#define PROBE_RAM_HIGH        0x0a20000000ull

#define PROBE_F_CLAIMED       0x01u
#define PROBE_F_RANGE_CHECKED 0x02u
#define PROBE_F_MAPPED        0x04u
#define PROBE_F_UNMAPPED      0x08u
#define PROBE_F_FREED         0x10u
#define PROBE_F_TERMINAL      0x20u
#define PROBE_F_SUCCESS       0x40u
#define PROBE_F_MAP_ATTEMPTED 0x80u

enum probe_phase {
    PH_IDLE = 0,
    PH_WAIT_READY,
    PH_CLAIMED,
    PH_HEAP_OK,
    PH_PAGE_READY,
    PH_RANGE_CHECK,
    PH_RANGE_FREE,
    PH_MAPPING,
    PH_MAPPED,
    PH_TLB_DONE,
    PH_ICACHE_DONE,
    PH_CALLED,
    PH_CLEANUP,
    PH_DONE
};

enum probe_error {
    ERR_NONE = 0,
    ERR_HEAP = 1,
    ERR_HEAP_RANGE = 2,
    ERR_RANGE_BUSY = 3,
    ERR_MAP_REJECTED = 4,
    ERR_ENTRY_RESULT = 5,
    ERR_UNMAP = 6,
    ERR_REENTRANT = 7
};

typedef void *(*heap_alloc_fn)(u32, u32);
typedef void (*heap_free_fn)(void *);
typedef int (*range_unmapped_fn)(u64, u64, u64, s32);
typedef int (*map_existing_fn)(u64, u64, u64, u32);
typedef void (*range_sync_fn)(u64, u64);
typedef int (*unmap_range_fn)(u64, u64, u64, u32, s32);
typedef u32 (*probe_entry_fn)(void);

#define HEAP_ALLOC ((heap_alloc_fn)(u64)FW_FN_HEAP_ALLOC)
#define HEAP_FREE  ((heap_free_fn)(u64)FW_FN_HEAP_FREE)
#define RANGE_UNMAPPED \
    ((range_unmapped_fn)(u64)FW_FN_MMU_RANGE_UNMAPPED)
#define MAP_EXISTING \
    ((map_existing_fn)(u64)FW_FN_MMU_MAP_EXISTING)
#define TLB_SYNC \
    ((range_sync_fn)(u64)FW_FN_TLB_INVALIDATE_RANGE)
#define ICACHE_SYNC \
    ((range_sync_fn)(u64)FW_FN_ICACHE_SYNC_RANGE)
#define UNMAP_RANGE \
    ((unmap_range_fn)(u64)FW_FN_MMU_UNMAP_RANGE)

typedef struct __attribute__((packed)) probe_state {
    u32 magic;              /* +0x00 */
    u16 abi;                /* +0x04 */
    u8 phase;               /* +0x06 */
    u8 error;               /* +0x07 */
    u32 calls;              /* +0x08 */
    u32 gate_ticks;         /* +0x0c */
    u64 heap_va;            /* +0x10 */
    u64 page_pa;            /* +0x18 */
    u64 exec_va;            /* +0x20 */
    s16 range_rc;           /* +0x28 */
    s16 map_rc;             /* +0x2a */
    s16 call_rc;            /* +0x2c */
    s16 unmap_rc;           /* +0x2e */
    u8 flags;               /* +0x30 */
    u8 reserved[2];         /* +0x31 */
} probe_state_t;

_Static_assert(sizeof(probe_state_t) == PROBE_REGION_SIZE,
               "map-probe state must fill the 51-byte diagnostic slot");

#define PROBE_STATE \
    ((volatile probe_state_t *)(u64)FW_LOADER_DIAG_VA)

static void zero_state(volatile probe_state_t *s) {
    volatile u8 *p = (volatile u8 *)s;
    u32 i;
    for (i = 0u; i < PROBE_REGION_SIZE; ++i) p[i] = 0u;
}

static void init_state(volatile probe_state_t *s, u32 gate_ticks) {
    zero_state(s);
    s->magic = PROBE_MAGIC;
    s->abi = PROBE_ABI;
    s->phase = PH_IDLE;
    s->gate_ticks = gate_ticks;
    s->exec_va = FW_MMU_FRESH_VA_CANDIDATE;
    __asm__ volatile("dmb ishst" ::: "memory");
}

static int gate_ready(volatile z502_gate_state_t *g) {
    if (g->magic != FW_GATE_MAGIC ||
        g->abi_version != FW_GATE_ABI_VERSION ||
        g->struct_size != FW_GATE_STRUCT_SIZE ||
        g->state_region_size != FW_GATE_STATE_SIZE) {
        return 0;
    }
    return (g->flags & Z502_GATE_FLAG_CYCLIC) != 0u &&
           (g->flags & Z502_GATE_FLAG_DISABLED) == 0u &&
           g->ticks >= PROBE_MIN_GATE_TICKS;
}

static void clean_dcache(u64 va, u32 len) {
    u64 p = va & ~63ull;
    u64 end = (va + len + 63ull) & ~63ull;
    while (p < end) {
        __asm__ volatile("dc cvac, %0" :: "r"(p) : "memory");
        p += 64ull;
    }
    __asm__ volatile("dsb ish" ::: "memory");
}

static s16 clamp_short(int value) {
    if (value < -32768) value = -32768;
    if (value > 32767) value = 32767;
    return (s16)value;
}

static int mapping_cleanup(volatile probe_state_t *s) {
    int rc;
    u64 exec_va = s->exec_va;
    u64 page_pa = s->page_pa;
    void *heap_va = (void *)(u64)s->heap_va;

    s->phase = PH_CLEANUP;
    if ((s->flags & (PROBE_F_MAP_ATTEMPTED | PROBE_F_MAPPED)) != 0u) {
        rc = UNMAP_RANGE(FW_MMU_MAP_CONTEXT_VA, exec_va,
                         PROBE_PAGE_SIZE, 1u, -1);
        s->unmap_rc = clamp_short(rc);
        if (rc < 0) {
            /*
             * Never free physical pages while an executable alias may remain:
             * leaving a stable mapping until reboot is safer than use-after-free.
             */
            s->error = ERR_UNMAP;
            s->flags |= PROBE_F_TERMINAL;
            __asm__ volatile("dmb ishst" ::: "memory");
            return 0;
        }
        TLB_SYNC(exec_va, PROBE_PAGE_SIZE);
        ICACHE_SYNC(exec_va, PROBE_PAGE_SIZE);
        s->flags &= (u8)~(PROBE_F_MAP_ATTEMPTED | PROBE_F_MAPPED);
        s->flags |= PROBE_F_UNMAPPED;
    }

    if ((s->flags & PROBE_F_FREED) == 0u && heap_va != 0) {
        (void)page_pa;
        HEAP_FREE(heap_va);
        s->flags |= PROBE_F_FREED;
    }
    __asm__ volatile("dmb ishst" ::: "memory");
    return 1;
}

static void fail(volatile probe_state_t *s, u8 error, int cleanup) {
    if (cleanup) (void)mapping_cleanup(s);
    s->error = error;
    s->phase = PH_DONE;
    s->flags &= (u8)~PROBE_F_CLAIMED;
    s->flags |= PROBE_F_TERMINAL;
    __asm__ volatile("dmb ishst" ::: "memory");
}

/*
 * Host calls this repeatedly from the input-event worker. Until Gate reports a
 * stable cyclic heartbeat it returns immediately without heap or MMU work.
 */
__attribute__((used))
void z502_official_map_probe_host_tick(void) {
    volatile z502_gate_state_t *g = z502_gate_state();
    volatile probe_state_t *s = PROBE_STATE;
    u64 heap, page, exec_va;
    int rc;
    u32 result;

    /*
     * Gate ticks restart after warm resume. Stale probe state from the previous
     * session is discarded as soon as the new tick counter goes backwards.
     */
    if (s->magic != PROBE_MAGIC || s->abi != PROBE_ABI ||
        g->ticks < s->gate_ticks) {
        init_state(s, g->ticks);
    }
    s->calls = s->calls + 1u;
    s->gate_ticks = g->ticks;

    if ((s->flags & PROBE_F_TERMINAL) != 0u) return;
    if (!gate_ready(g)) {
        s->phase = PH_WAIT_READY;
        return;
    }
    if ((s->flags & PROBE_F_CLAIMED) != 0u) {
        s->error = ERR_REENTRANT;
        s->flags |= PROBE_F_TERMINAL;
        return;
    }
    s->flags |= PROBE_F_CLAIMED;
    s->phase = PH_CLAIMED;
    __asm__ volatile("dmb ishst" ::: "memory");

    heap = (u64)HEAP_ALLOC(PROBE_HEAP_BYTES, FW_HEAP_POOL_DEFAULT);
    if (heap == 0u) {
        fail(s, ERR_HEAP, 0);
        return;
    }
    s->heap_va = heap;
    page = (heap + PROBE_PAGE_SIZE - 1ull) & ~(u64)(PROBE_PAGE_SIZE - 1u);
    if (page < PROBE_RAM_LOW || page + PROBE_PAGE_SIZE > PROBE_RAM_HIGH ||
        page < heap || page + PROBE_PAGE_SIZE > heap + PROBE_HEAP_BYTES) {
        fail(s, ERR_HEAP_RANGE, 1);
        return;
    }
    s->page_pa = page;
    s->phase = PH_HEAP_OK;

    /*
     * mov w0,#0x5a ; ret. No literal, branch, data access or relocation.
     * The page is written only through its heap-owned identity RW mapping.
     */
    *(volatile u32 *)(u64)page = 0x52800b40u;
    *(volatile u32 *)(u64)(page + 4u) = 0xd65f03c0u;
    clean_dcache(page, PROBE_PAGE_SIZE);
    s->phase = PH_PAGE_READY;

    exec_va = s->exec_va;
    s->phase = PH_RANGE_CHECK;
    rc = RANGE_UNMAPPED(FW_MMU_MAP_CONTEXT_VA, exec_va,
                        PROBE_PAGE_SIZE, -1);
    s->range_rc = clamp_short(rc);
    if (rc != 1) {
        fail(s, ERR_RANGE_BUSY, 1);
        return;
    }
    s->flags |= PROBE_F_RANGE_CHECKED;
    s->phase = PH_RANGE_FREE;
    __asm__ volatile("dmb ishst" ::: "memory");

    s->phase = PH_MAPPING;
    s->flags |= PROBE_F_MAP_ATTEMPTED;
    rc = MAP_EXISTING(exec_va, PROBE_PAGE_SIZE, page, 0x0fu);
    s->map_rc = clamp_short(rc);
    if (rc < 0) {
        fail(s, ERR_MAP_REJECTED, 1);
        return;
    }
    s->flags |= PROBE_F_MAPPED;
    s->phase = PH_MAPPED;

    TLB_SYNC(exec_va, PROBE_PAGE_SIZE);
    s->phase = PH_TLB_DONE;
    ICACHE_SYNC(exec_va, PROBE_PAGE_SIZE);
    s->phase = PH_ICACHE_DONE;
    __asm__ volatile("dmb ish" ::: "memory");

    s->phase = PH_CALLED;
    result = ((probe_entry_fn)(u64)exec_va)();
    s->call_rc = result > 32767u ? (s16)32767 : (s16)result;
    if (result != 0x5au) {
        fail(s, ERR_ENTRY_RESULT, 1);
        return;
    }

    if (!mapping_cleanup(s)) return;
    s->error = ERR_NONE;
    s->phase = PH_DONE;
    s->flags &= (u8)~PROBE_F_CLAIMED;
    s->flags |= PROBE_F_TERMINAL | PROBE_F_SUCCESS;
    __asm__ volatile("dmb ishst" ::: "memory");
}
