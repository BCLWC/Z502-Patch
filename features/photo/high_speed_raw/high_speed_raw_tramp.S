/* z502-patch — AArch64 direct-BL register-preserving wrappers for high_speed_raw.
 *
 * Each wrapper is entered directly via BL from the stock call site (zero
 * intermediate trampoline frame), so `sp` at entry equals the exact caller SP.
 * Preserves x1..x17, NZCV, x29, x30 across C calls (-ffixed-x18).
 */
.section .text.high_speed_raw,"ax",%progbits
.balign 4

.macro Z502_THUNK_ENTER
    sub sp, sp, #0x180
    stp x1, x2, [sp, #0x00]
    stp x3, x4, [sp, #0x10]
    stp x5, x6, [sp, #0x20]
    stp x7, x8, [sp, #0x30]
    stp x9, x10, [sp, #0x40]
    stp x11, x12, [sp, #0x50]
    stp x13, x14, [sp, #0x60]
    stp x15, x16, [sp, #0x70]
    str x17, [sp, #0x80]
    mrs x17, nzcv
    str x17, [sp, #0x88]
    stp x29, x30, [sp, #0x90]
.endm

.macro Z502_THUNK_LEAVE
    ldp x29, x30, [sp, #0x90]
    ldr x17, [sp, #0x88]
    msr nzcv, x17
    ldr x17, [sp, #0x80]
    ldp x15, x16, [sp, #0x70]
    ldp x13, x14, [sp, #0x60]
    ldp x11, x12, [sp, #0x50]
    ldp x9, x10, [sp, #0x40]
    ldp x7, x8, [sp, #0x30]
    ldp x5, x6, [sp, #0x20]
    ldp x3, x4, [sp, #0x10]
    ldp x1, x2, [sp, #0x00]
    add sp, sp, #0x180
.endm

/* Role 1 (mark): 7 direct BL sites -> stock 0x40F516D0 */
.global z502_high_speed_raw_mark_wrap
.type z502_high_speed_raw_mark_wrap,%function
z502_high_speed_raw_mark_wrap:
    Z502_THUNK_ENTER
    bl z502_high_speed_raw_mark_c
    Z502_THUNK_LEAVE
    ret
.size z502_high_speed_raw_mark_wrap,.-z502_high_speed_raw_mark_wrap

/* Role 2 (keep): 0x40E74760 -> stock 0x4101F3E0.
 * Caller SP holds scratch slot for stashing E; x23 holds R. */
.global z502_high_speed_raw_keep_wrap
.type z502_high_speed_raw_keep_wrap,%function
z502_high_speed_raw_keep_wrap:
    Z502_THUNK_ENTER
    add x2, sp, #0x180
    mov x1, x23
    bl z502_high_speed_raw_keep_c
    Z502_THUNK_LEAVE
    ret
.size z502_high_speed_raw_keep_wrap,.-z502_high_speed_raw_keep_wrap

/* Role 3 (restore): 0x40E7476C -> stock 0x40C7CBF8.
 * x0 holds caller SP (orig_sp); x23 holds R. */
.global z502_high_speed_raw_restore_wrap
.type z502_high_speed_raw_restore_wrap,%function
z502_high_speed_raw_restore_wrap:
    Z502_THUNK_ENTER
    mov x1, x23
    bl z502_high_speed_raw_restore_c
    Z502_THUNK_LEAVE
    ret
.size z502_high_speed_raw_restore_wrap,.-z502_high_speed_raw_restore_wrap

/* Role 4 (fill): 0x40E7CA3C and 0x40E7CF58 -> stock 0x40E7CA98.
 * Invokes stock fill with untouched x0..x4 (zero stack args), then post-fills
 * HE TicoRAW descriptor & JPEG preview slots using callee-saved x20 (R). */
.global z502_high_speed_raw_fill_wrap
.type z502_high_speed_raw_fill_wrap,%function
z502_high_speed_raw_fill_wrap:
    stp x29, x30, [sp, #-0x10]!
    bl fw_a2_stock_fill
    Z502_THUNK_ENTER
    mov w9, w0
    str w9, [sp, #0xa0]
    mov x1, x20
    ldr x2, [x20, #0x4a0]
    bl z502_high_speed_raw_fill_c
    ldr w9, [sp, #0xa0]
    mov w0, w9
    Z502_THUNK_LEAVE
    ldp x29, x30, [sp], #0x10
    ret
.size z502_high_speed_raw_fill_wrap,.-z502_high_speed_raw_fill_wrap

/* Role 5 (V1.2 pre_count): 0x40F62C40 & 0x40F64DB8 -> stock 0x40F672CC.
 * w0 = d3 option (1..3); returns pre-release frame count in w0. */
.global z502_high_speed_raw_pre_count_wrap
.type z502_high_speed_raw_pre_count_wrap,%function
z502_high_speed_raw_pre_count_wrap:
    Z502_THUNK_ENTER
    bl z502_high_speed_raw_pre_count_c
    Z502_THUNK_LEAVE
    ret
.size z502_high_speed_raw_pre_count_wrap,.-z502_high_speed_raw_pre_count_wrap
