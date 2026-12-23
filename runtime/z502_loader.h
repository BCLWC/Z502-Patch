#ifndef Z502_LOADER_H
#define Z502_LOADER_H

#include "z502_gate.h"

/* ---------------------------------------------------------------------------
 * Stage-2 minimal resident Loader: WL.PATCH v1 format + fail-closed validation.
 *
 * Long-term architecture (plan 3): NOR holds only this small stable Loader;
 * business features are loaded from an SD-card dynamic patch (A:\Z50II\WL.PATCH).
 * Anything missing/incompatible/corrupt -> pass-through stock behaviour.
 *
 * WL.PATCH v1 file layout (all fields little-endian, header 40 bytes):
 *   +0x00  u8  magic[8]         "Z502WLP\0" (u64 LE 0x00504C573230355A)
 *   +0x08  u32 format_version   must be 1
 *   +0x0C  u32 abi_version      must equal Z502_LOADER_ABI_VERSION
 *   +0x10  u32 loader_id        must equal Z502_LOADER_ID (exact match)
 *   +0x14  u32 header_size      must be 40
 *   +0x18  u32 payload_len      <= Z502_WLP_MAX_PAYLOAD
 *   +0x1C  u32 payload_crc32    IEEE CRC-32 (poly 0xEDB88320, zlib) of payload
 *   +0x20  u32 total_len        must equal header_size + payload_len
 *   +0x24  u32 flags            reserved (bit0 = diagnostic only, ignored)
 *   +0x28  payload bytes...
 *
 * Loader status is recorded in gate state scratch fields (ABI v3):
 *   aux0 = state(8) | error(8)<<8 | retry_counter(16)<<16
 *   aux1 = payload_len (u32) of the last accepted/seen patch
 * states: 0 NONE (no patch / not checked yet), 1 PATCH_OK, 2 SKIPPED, 3 ERROR
 * ------------------------------------------------------------------------- */
#define Z502_LOADER_ID           0x5A320001u  /* resident loader identity: must match WL.PATCH loader_id */
#define Z502_LOADER_ABI_VERSION  1u
#define Z502_WLP_MAGIC           0x00504C573230355Aull /* "Z502WLP\0" little-endian */
#define Z502_WLP_FORMAT_VERSION  1u
#define Z502_WLP_HEADER_SIZE     40u
#define Z502_WLP_MAX_PAYLOAD     (1024u * 1024u)

#define Z502_LOADER_ST_NONE      0u
#define Z502_LOADER_ST_PATCH_OK  1u
#define Z502_LOADER_ST_SKIPPED   2u
#define Z502_LOADER_ST_ERROR     3u

#define Z502_LOADER_OK           0u
#define Z502_LOADER_ERR_MAGIC    1u
#define Z502_LOADER_ERR_FORMAT   2u
#define Z502_LOADER_ERR_ABI      3u
#define Z502_LOADER_ERR_ID       4u
#define Z502_LOADER_ERR_HDR_SIZE 5u
#define Z502_LOADER_ERR_LEN      6u
#define Z502_LOADER_ERR_CRC      7u
#define Z502_LOADER_ERR_TOO_BIG  8u
/* stage-3 load-path errors (after format validation; each aborts and frees everything) */
#define Z502_LOADER_ERR_HEAP     9u   /* stock heap allocation failed */
#define Z502_LOADER_ERR_ALIAS    10u  /* alias mapping rejected (ttbr/occupied/range) */
#define Z502_LOADER_ERR_MOD_HDR  11u  /* module header (magic/abi/size/entry_rva) invalid */
#define Z502_LOADER_ERR_MOD_INIT 12u  /* module init() returned non-zero (value in diag.module_result) */

/* IEEE CRC-32 (init 0xFFFFFFFF, reflected poly 0xEDB88320, final xor 0xFFFFFFFF). */
unsigned int z502_loader_crc32(const unsigned char *data, unsigned int len);
/* Incremental CRC-32: start with 0xFFFFFFFF, feed chunks, final xor 0xFFFFFFFF yourself. */
unsigned int z502_loader_crc32_update(unsigned int state, const unsigned char *data, unsigned int len);

/* Validate only the 40-byte header (buffer must hold >= 40 bytes). Returns OK or ERR_*. */
unsigned int z502_loader_check_header(const unsigned char *hdr);

/* Validate a complete in-memory WL.PATCH image (header + payload + CRC). Returns OK or ERR_*. */
unsigned int z502_loader_validate(const unsigned char *image, unsigned int image_len);

/* Record loader status into gate state aux0/aux1 (call only with a valid ABI v3 state).
 * aux0 = state(8) | error(8)<<8 | retry(16)<<16 ; aux1 = payload_len */
void z502_loader_record(unsigned int state, unsigned int error, unsigned int payload_len);

/* Stage-2 Loader periodic tick (20 Hz via generated dispatcher).
 * Every ~20 ticks (1 s) probes SD: A:\Z50II\WL.SKIP -> SKIPPED; else
 * A:\Z50II\WL.PATCH -> stream-validate header/CRC -> PATCH_OK or ERROR.
 * Missing file = NONE (normal stock path); every failure is fail-closed (no
 * patch execution / registration of any kind). Already PATCH_OK -> no more I/O.
 *
 * Stage 3: after PATCH_OK the loader loads the module (stage-3 contract in
 * z502_module.h): heap buffer + re-read + CRC, RO-executable alias mapping
 * (z502_alias.h), cache sync, then calls the module init() through the alias.
 * Load failures are fail-closed and set LDIAG_F_ABANDON (no retry until reboot).
 * Success: module ticks are dispatched from z502_loader_tick at 20 Hz. */
void z502_loader_tick(void);

#endif /* Z502_LOADER_H */
