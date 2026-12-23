/* z502-patch — diagnostic feature: test whether the stock boot/power-off flow
 * persists the upper 24 bits of settings item 0x0F0B (RAM mirror
 * FW_PERSIST_WORD1_CAND_VA) without any explicit flush call.
 *
 * Each cold boot, once: decode a 16-bit payload {0xA000 magic | 13-bit counter}
 * from word1[31:8]; increment; write back in the z52 persist layout
 * (bits 0..7 stock byte preserved, bits 8..23 payload, bits 24..31 CRC8 poly 0x07).
 * If the next cold boot observes count+1, stock persisted the whole word by itself.
 */
#include "z502_gate.h"
#include "fw_api.h"

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long usize;

#define PROBE_PAYLOAD_MASK 0xE000u
#define PROBE_PAYLOAD_MAGIC 0xA000u
#define PROBE_COUNT_MASK 0x1FFFu

static u32 probe_crc8_16(u32 payload) {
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

static int probe_decode(u32 word, u32 *payload) {
    u32 p = (word >> 8u) & 0xFFFFu;
    u32 chk = (word >> 24u) & 0xFFu;
    if (p == 0u) return 0;
    if ((p & PROBE_PAYLOAD_MASK) != PROBE_PAYLOAD_MAGIC) return 0;
    if (probe_crc8_16(p) != chk) return 0;
    *payload = p;
    return 1;
}

__attribute__((used))
void z502_persist_probe_tick(void) {
    volatile z502_gate_state_t *s = z502_gate_state();
    volatile u32 *word = (volatile u32 *)(usize)FW_PERSIST_WORD1_CAND_VA;
    u32 old, payload = 0u, count = 0u, next;
    if (s->aux0 != 0u) return;  /* once per boot */
    old = *word;
    if (probe_decode(old, &payload)) count = payload & PROBE_COUNT_MASK;
    count = (count + 1u) & PROBE_COUNT_MASK;
    next = PROBE_PAYLOAD_MAGIC | count;
    *word = (old & 0xFFu) | (next << 8u) | (probe_crc8_16(next) << 24u);
    s->aux1 = count;
    s->aux0 = 1u;
}
