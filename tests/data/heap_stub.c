/* Test-only heap stubs compiled at the stock heap function addresses
 * (0x40d31130 alloc / 0x40d31170 free) for Unicorn loader tests.
 *
 * A table in emulated RAM (0x0a0333ff00) drives the stub:
 *   TBL[0..3]  pointers returned by the first four allocations
 *   TBL[4]     spare
 *   TBL[5]     spare
 *   TBL[6]     allocation index (number of allocs served)
 *   TBL[7]     free count
 * The host test writes TBL before running scenarios and reads TBL[6]/TBL[7]
 * afterwards to assert allocation/rollback behaviour without code hooks.
 */
typedef unsigned int u32;
typedef unsigned long u64;

#define TBL ((volatile u64 *)0x0A0333FF00ull)

__attribute__((section(".text.alloc")))
void *z502t_heap_alloc(u32 bytes, u32 pool) {
    u32 i;
    (void)bytes;
    (void)pool;
    i = (u32)TBL[6];
    if (i >= 4u) return (void *)0;
    TBL[6] = (u64)(i + 1u);
    return (void *)(unsigned long)TBL[i];
}

__attribute__((section(".text.free")))
void z502t_heap_free(void *p) {
    (void)p;
    TBL[7] = TBL[7] + 1u;
}
