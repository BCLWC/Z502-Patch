#ifndef Z502_ALIAS_H
#define Z502_ALIAS_H

#include "fw_api.h"

/* ---------------------------------------------------------------------------
 * Stage-3 read-only executable alias mapping (docs/reference/memory-map.md).
 *
 * Every stock RAM mapping on Z50II C1.03 is PXN=1 (execute-never); NOR is
 * read-only at EL1. A dynamically loaded module therefore runs through an
 * alias: fresh L2/L3 tables, built in RAM, reached through the stock L1 table
 * at free slot FW_MMU_ALIAS_L1_SLOT (VA FW_MMU_ALIAS_VA_BASE, unmapped at boot
 * per live page-table walk). Alias pages are AP=EL1-RO, attr=Normal(WB),
 * SH=ISH, AF=1, PXN=0, UXN=0. Stock mappings are never modified.
 *
 * alias_va(va) = FW_MMU_ALIAS_VA_BASE + (va & FW_MMU_ALIAS_OFF_MASK)
 *   (keeps bits [29:12], so L2/L3 indexes of the alias equal those of the PA;
 *    RAM mappings are identity, so pa == va; offsets inside a page preserved).
 *
 * Table pages come from one caller-provided heap block of
 * Z502_ALIAS_TABLES_BYTES bytes at unknown alignment; the L2/L3 tables are the
 * first 4 KiB-aligned pages inside that block (L2 at aligned+0x0000,
 * L3a at +0x1000, L3b at +0x2000). Table addresses must live in the
 * identity-mapped RAM window (PA == VA).
 * ------------------------------------------------------------------------- */
#define Z502_ALIAS_L2_L3_FLAGS  0x00000003ull  /* valid + table descriptor */
#define Z502_ALIAS_PAGE_FLAGS   0x0000078Dull  /* AF|SH=3|AP=EL1RO|attr3|valid (bit0) */
#define Z502_ALIAS_ERR_OK        0u
#define Z502_ALIAS_ERR_TTBR      1u  /* TTBR0 variable implausible */
#define Z502_ALIAS_ERR_HEAP_VA   2u  /* buffer/table VA outside identity RAM */
#define Z502_ALIAS_ERR_OCCUPIED  3u  /* alias L1 slot not free */
#define Z502_ALIAS_ERR_RANGE     4u  /* payload spans > 2 L3 regions (impossible <=1 MiB) */

/* One heap allocation covers L2+L3a+L3b plus the worst-case alignment waste
 * (the block itself comes from the stock heap at unknown alignment; the three
 * table pages are 4 KiB-aligned inside it). */
#define Z502_ALIAS_TABLES_BYTES  0x4000u

/* Build tables for [buf_va, buf_va+buf_len) and install the L1 slot entry.
 * tables_va: heap block of Z502_ALIAS_TABLES_BYTES bytes (identity RAM VA).
 * On success returns Z502_ALIAS_ERR_OK and the barrier+TLBI have been issued. */
unsigned int z502_alias_map(unsigned long tables_va, unsigned long buf_va, unsigned int buf_len);

/* Remove the alias L1 entry (no-op if already absent) and broadcast the TLBI. */
void z502_alias_unmap(void);

/* Alias address for a payload byte address (valid while the map is installed). */
unsigned long z502_alias_va_of(unsigned long va);

#endif /* Z502_ALIAS_H */
