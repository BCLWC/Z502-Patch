/* z502-patch — stage-1 minimal SNOR persistence helper (settings item 0x0F0B).
 *
 * Pure-RO freestanding code: only touches the settings RAM mirror word1 at
 * Z502_PERSIST_WORD1_VA (0x0a03e6a1c4); persistence across a normal power
 * cycle is performed by the stock power-off settings save (hardware-verified).
 */
#include "z502_persist.h"

typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long usize;

#define PERSIST_WORD1 ((volatile u32 *)(usize)Z502_PERSIST_WORD1_VA)
#define PERSIST_WORD2 ((volatile u32 *)(usize)Z502_PERSIST_WORD2_VA)
#define PERSIST_WORD3 ((volatile u32 *)(usize)Z502_PERSIST_WORD3_VA)
#define PERSIST_WORD4 ((volatile u32 *)(usize)Z502_PERSIST_WORD4_VA)

static u32 persist_get_cell(volatile u32 *cell, u32 shift, u32 mask, u32 default_val) {
    u16 payload = 0u;
    if (!z502_persist_decode_word(*cell, &payload)) return default_val;
    return ((u32)payload >> shift) & mask;
}

static void persist_set_cell(volatile u32 *cell, u32 shift, u32 mask, u32 val) {
#if defined(__aarch64__)
    u32 old, next, status;
    do {
        __asm__ volatile("ldaxr %w0, [%1]" : "=&r"(old) : "r"(cell) : "memory");
        u16 payload = (u16)Z502_PERSIST_MAGIC_VAL;
        (void)z502_persist_decode_word(old, &payload);
        payload = (u16)(((u32)payload & ~(mask << shift)) | ((val & mask) << shift));
        payload = (u16)(((u32)payload & ~(u32)Z502_PERSIST_MAGIC_MASK) | Z502_PERSIST_MAGIC_VAL);
        next = z502_persist_encode_word(old, payload);
        __asm__ volatile("stlxr %w0, %w1, [%2]" : "=&r"(status) : "r"(next), "r"(cell) : "memory");
    } while (status != 0u);
#else
    u32 old = *cell;
    u16 payload = (u16)Z502_PERSIST_MAGIC_VAL;
    (void)z502_persist_decode_word(old, &payload);
    payload = (u16)(((u32)payload & ~(mask << shift)) | ((val & mask) << shift));
    payload = (u16)(((u32)payload & ~(u32)Z502_PERSIST_MAGIC_MASK) | Z502_PERSIST_MAGIC_VAL);
    *cell = z502_persist_encode_word(old, payload);
#endif
}

u32 z502_persist_crc8_16(u32 payload) {
    u32 crc = 0u;
    u32 i, b;
    for (i = 0u; i < 2u; ++i) {
        crc ^= (payload >> (i * 8u)) & 0xFFu;
        for (b = 0u; b < 8u; ++b) {
            crc = ((crc << 1u) ^ ((crc & 0x80u) ? 0x07u : 0u)) & 0xFFu;
        }
    }
    return crc;
}

int z502_persist_decode_word(u32 word, u16 *out_payload) {
    u32 p = (word >> 8u) & 0xFFFFu;
    u32 chk = (word >> 24u) & 0xFFu;
    if (p == 0u) return 0;                                     /* factory empty */
    if ((p & Z502_PERSIST_MAGIC_MASK) != Z502_PERSIST_MAGIC_VAL) return 0;
    if (z502_persist_crc8_16(p) != chk) return 0;
    if (out_payload) *out_payload = (u16)p;
    return 1;
}

u32 z502_persist_encode_word(u32 old_word, u16 payload) {
    u32 p = ((u32)payload & ~(u32)Z502_PERSIST_MAGIC_MASK) | (u32)Z502_PERSIST_MAGIC_VAL;
    u32 chk = z502_persist_crc8_16(p);
    return (old_word & 0xFFu) | (p << 8u) | (chk << 24u);
}

int z502_persist_read_word1(u16 *out_payload) {
    return z502_persist_decode_word(*PERSIST_WORD1, out_payload);
}

u32 z502_persist_get_field(u32 shift, u32 mask, u32 default_val) {
    return persist_get_cell(PERSIST_WORD1, shift, mask, default_val);
}

void z502_persist_set_field(u32 shift, u32 mask, u32 val) {
    persist_set_cell(PERSIST_WORD1, shift, mask, val);
}

int z502_persist_read_word2(u16 *out_payload) {
    return z502_persist_decode_word(*PERSIST_WORD2, out_payload);
}

u32 z502_persist_get_field_w2(u32 shift, u32 mask, u32 default_val) {
    return persist_get_cell(PERSIST_WORD2, shift, mask, default_val);
}

void z502_persist_set_field_w2(u32 shift, u32 mask, u32 val) {
    persist_set_cell(PERSIST_WORD2, shift, mask, val);
}

int z502_persist_read_word3(u16 *out_payload) {
    return z502_persist_decode_word(*PERSIST_WORD3, out_payload);
}

u32 z502_persist_get_field_w3(u32 shift, u32 mask, u32 default_val) {
    return persist_get_cell(PERSIST_WORD3, shift, mask, default_val);
}

void z502_persist_set_field_w3(u32 shift, u32 mask, u32 val) {
    persist_set_cell(PERSIST_WORD3, shift, mask, val);
}

int z502_persist_read_word4(u16 *out_payload) {
    return z502_persist_decode_word(*PERSIST_WORD4, out_payload);
}

u32 z502_persist_get_field_w4(u32 shift, u32 mask, u32 default_val) {
    return persist_get_cell(PERSIST_WORD4, shift, mask, default_val);
}

void z502_persist_set_field_w4(u32 shift, u32 mask, u32 val) {
    persist_set_cell(PERSIST_WORD4, shift, mask, val);
}
