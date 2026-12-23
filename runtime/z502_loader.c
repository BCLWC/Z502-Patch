/* z502-patch — stage-2 minimal resident Loader: WL.PATCH validation + SD probe.
 *
 * Pure-RO freestanding code. This is the stable baseline restored after the
 * stage-3 dynamic-module prototype caused a hardware regression.
 *
 * Guarantees:
 *   - no heap allocation
 *   - no page-table edits, TLBI or executable aliases
 *   - no payload execution or callback registration
 *   - every failure path is fail-closed and leaves stock behaviour untouched
 */
#include "z502_loader.h"

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef int s32;

typedef s32 (*z502_open_fn)(const char *path, u32 a, u32 mode);
typedef s32 (*z502_read_fn)(s32 fd, void *dst, u32 bytes, u32 *actual);
typedef s32 (*z502_close_fn)(s32 fd);

#define LN_OPEN  ((z502_open_fn)(unsigned long)FW_FN_FILE_OPEN)
#define LN_READ  ((z502_read_fn)(unsigned long)FW_FN_FILE_READ)
#define LN_CLOSE ((z502_close_fn)(unsigned long)FW_FN_FILE_CLOSE)

#define LN_READ_CHUNK  128u
#define LN_RETRY_TICKS 20u    /* 20 Hz tick -> about one probe per second */
#define LN_MODE_RO     0x20u

static const char ln_path_skip[]  = "A:\\Z50II\\WL.SKIP";
static const char ln_path_patch[] = "A:\\Z50II\\WL.PATCH";

static u32 ld32le(const u8 *p) {
    return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24);
}

static u64 ld64le(const u8 *p) {
    return (u64)ld32le(p) | ((u64)ld32le(p + 4) << 32);
}

u32 z502_loader_crc32_update(u32 crc, const u8 *data, u32 len) {
    u32 i, b;
    for (i = 0u; i < len; ++i) {
        crc ^= (u32)data[i];
        for (b = 0u; b < 8u; ++b) {
            crc = (crc >> 1u) ^ ((crc & 1u) ? 0xEDB88320u : 0u);
        }
    }
    return crc;
}

u32 z502_loader_crc32(const u8 *data, u32 len) {
    return z502_loader_crc32_update(0xFFFFFFFFu, data, len) ^ 0xFFFFFFFFu;
}

u32 z502_loader_check_header(const u8 *hdr) {
    u32 format, abi, lid, hsize, plen, total;
    if (ld64le(hdr) != (u64)Z502_WLP_MAGIC) return Z502_LOADER_ERR_MAGIC;
    format = ld32le(hdr + 8);
    abi = ld32le(hdr + 12);
    lid = ld32le(hdr + 16);
    hsize = ld32le(hdr + 20);
    plen = ld32le(hdr + 24);
    total = ld32le(hdr + 32);
    if (format != (u32)Z502_WLP_FORMAT_VERSION) return Z502_LOADER_ERR_FORMAT;
    if (abi != (u32)Z502_LOADER_ABI_VERSION) return Z502_LOADER_ERR_ABI;
    if (lid != (u32)Z502_LOADER_ID) return Z502_LOADER_ERR_ID;
    if (hsize != (u32)Z502_WLP_HEADER_SIZE) return Z502_LOADER_ERR_HDR_SIZE;
    if (plen > (u32)Z502_WLP_MAX_PAYLOAD) return Z502_LOADER_ERR_TOO_BIG;
    if (total != hsize + plen) return Z502_LOADER_ERR_LEN;
    return Z502_LOADER_OK;
}

u32 z502_loader_validate(const u8 *image, u32 image_len) {
    u32 err, plen, total, crc_want;
    if (image_len < (u32)Z502_WLP_HEADER_SIZE) return Z502_LOADER_ERR_LEN;
    err = z502_loader_check_header(image);
    if (err != Z502_LOADER_OK) return err;
    plen = ld32le(image + 24);
    total = ld32le(image + 32);
    crc_want = ld32le(image + 28);
    if (image_len != total) return Z502_LOADER_ERR_LEN;
    if (z502_loader_crc32(image + Z502_WLP_HEADER_SIZE, plen) != crc_want) {
        return Z502_LOADER_ERR_CRC;
    }
    return Z502_LOADER_OK;
}

static void ln_set_status(volatile z502_gate_state_t *s, u32 state, u32 error, u32 payload_len) {
    s->aux0 = (state & 0xFFu) | ((error & 0xFFu) << 8);
    s->aux1 = payload_len;
}

void z502_loader_record(u32 state, u32 error, u32 payload_len) {
    ln_set_status(z502_gate_state(), state, error, payload_len);
}

static int ln_read_exact(s32 fd, u8 *dst, u32 bytes) {
    u32 total = 0u;
    while (total < bytes) {
        u32 want = bytes - total;
        u32 got = 0u;
        if (want > LN_READ_CHUNK) want = LN_READ_CHUNK;
        if (LN_READ(fd, dst + total, want, &got) < 0 || got == 0u || got > want) return 0;
        total += got;
    }
    return 1;
}

static void ln_probe(volatile z502_gate_state_t *s) {
    s32 fd;
    u8 hdr[Z502_WLP_HEADER_SIZE];
    u8 buf[LN_READ_CHUNK];
    u32 err, plen, want_crc, crc, remaining;

    /* WL.SKIP has priority: never open WL.PATCH when it exists. */
    fd = LN_OPEN(ln_path_skip, 0u, LN_MODE_RO);
    if (fd >= 0) {
        (void)LN_CLOSE(fd);
        ln_set_status(s, Z502_LOADER_ST_SKIPPED, 0u, 0u);
        return;
    }

    fd = LN_OPEN(ln_path_patch, 0u, LN_MODE_RO);
    if (fd < 0) {
        ln_set_status(s, Z502_LOADER_ST_NONE, 0u, 0u);
        return;
    }

    if (!ln_read_exact(fd, hdr, (u32)Z502_WLP_HEADER_SIZE)) {
        (void)LN_CLOSE(fd);
        ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_LEN, 0u);
        return;
    }
    err = z502_loader_check_header(hdr);
    if (err != Z502_LOADER_OK) {
        (void)LN_CLOSE(fd);
        ln_set_status(s, Z502_LOADER_ST_ERROR, err, 0u);
        return;
    }

    plen = ld32le(hdr + 24);
    want_crc = ld32le(hdr + 28);
    crc = 0xFFFFFFFFu;
    remaining = plen;
    while (remaining > 0u) {
        u32 want = remaining > LN_READ_CHUNK ? LN_READ_CHUNK : remaining;
        u32 got = 0u;
        if (LN_READ(fd, buf, want, &got) < 0 || got == 0u || got > want) {
            (void)LN_CLOSE(fd);
            ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_LEN, 0u);
            return;
        }
        crc = z502_loader_crc32_update(crc, buf, got);
        remaining -= got;
    }
    crc ^= 0xFFFFFFFFu;

    {   /* The file must end exactly after header + payload. */
        u32 extra = 1u;
        if (LN_READ(fd, buf, 1u, &extra) >= 0 && extra != 0u) {
            (void)LN_CLOSE(fd);
            ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_LEN, 0u);
            return;
        }
    }
    (void)LN_CLOSE(fd);

    if (crc != want_crc) {
        ln_set_status(s, Z502_LOADER_ST_ERROR, Z502_LOADER_ERR_CRC, 0u);
        return;
    }
    ln_set_status(s, Z502_LOADER_ST_PATCH_OK, 0u, plen);
}

void z502_loader_tick(void) {
    volatile z502_gate_state_t *s = z502_gate_state();
    u32 a0 = s->aux0;
    u32 state = a0 & 0xFFu;
    u32 retry;

    /* Validation-only loader: PATCH_OK is terminal for this boot. */
    if (state == (u32)Z502_LOADER_ST_PATCH_OK) return;

    retry = ((a0 >> 16) & 0xFFFFu) + 1u;
    if (retry < (u32)LN_RETRY_TICKS) {
        s->aux0 = (a0 & 0xFFFFu) | (retry << 16);
        return;
    }
    s->aux0 = a0 & 0xFFFFu;
    ln_probe(s);
}
