#ifndef Z502_MODULE_H
#define Z502_MODULE_H

#include "fw_api.h"
#include "z502_gate.h"
#include "z502_ldiag.h"

/* ---------------------------------------------------------------------------
 * Stage-3 dynamically loaded module contract (inside a validated WL.PATCH v1).
 *
 * WL.PATCH payload layout (payload = bytes after the 40-byte WL.PATCH header):
 *   +0x00 u64 magic        "Z502MD\0" (u64 LE 0x00444D3230355A)
 *   +0x08 u32 module_abi   must equal Z502_MODULE_ABI_VERSION (1)
 *   +0x0C u32 header_size  must equal Z502_MODULE_HEADER_SIZE (32)
 *   +0x10 u32 entry_rva    offset of init() within the payload; 32 <= rva < payload_len
 *   +0x14 u32 flags        reserved (must be ignored by the loader)
 *   +0x18 u32 reserved[3]
 *   +0x20 ... PIC code+data linked at base 0; runs at alias_va (RO).
 *
 * The module MUST be position-independent: it runs at a runtime-chosen alias
 * VA, must hold no writable statics (its image pages are mapped read-only) and
 * must reach every firmware service through the api struct passed to init().
 * Returns 0 on success; any non-zero value aborts the load (fail-closed: the
 * loader unmaps, frees everything and records ERROR + Z502_LOADER_ERR_MOD_INIT).
 * ------------------------------------------------------------------------- */
#define Z502_MODULE_MAGIC          0x00444D3230355Aull /* "Z502MD\0" */
#define Z502_MODULE_ABI_VERSION    1u
#define Z502_MODULE_HEADER_SIZE    32u

#define Z502_API_ABI_VERSION       1u
#define Z502_MAX_MODULE_TICKS      4u

typedef void (*z502_module_tick_fn)(void *arg);

typedef struct z502_api {
    unsigned int abi_version;                 /* +0x00 Z502_API_ABI_VERSION */
    unsigned int struct_size;                 /* +0x04 sizeof(z502_api_t) */
    unsigned int loader_id;                   /* +0x08 Z502_LOADER_ID */
    unsigned int max_ticks;                   /* +0x0C Z502_MAX_MODULE_TICKS */
    volatile z502_gate_state_t *gate;         /* +0x10 gate state block (ABI v3) */
    volatile z502_ldiag_t *diag;              /* +0x18 loader diagnostic block */
    int (*register_tick)(z502_module_tick_fn fn, void *arg);  /* +0x20 */
    void (*set_state_va)(void *p);            /* +0x28 module-owned state pointer (diag) */
    void *(*heap_alloc)(unsigned int bytes, unsigned int pool); /* +0x30 */
    void (*heap_free)(void *p);               /* +0x38 */
    int (*fs_open)(const char *path, unsigned int a, unsigned int mode);   /* +0x40 */
    int (*fs_read)(int fd, void *dst, unsigned int bytes, unsigned int *actual); /* +0x48 */
    int (*fs_close)(int fd);                  /* +0x50 */
    void (*dcache_civac)(void *va, unsigned int len);   /* +0x58 */
    unsigned long reserved[4];                /* +0x60 must be zero */
} z502_api_t;                                 /* 0x80 bytes */

_Static_assert(sizeof(z502_api_t) == 0x80u, "z502_api_t layout is part of the module ABI");

typedef int (*z502_module_init_fn)(const z502_api_t *api);

#endif /* Z502_MODULE_H */
