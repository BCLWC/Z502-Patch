/* z502-patch — Custom Electronic Shutter Sound Pro (Z50II C1.03).
 *
 * Pure-RO freestanding AArch64 module (zero .data, zero .bss).
 *
 * Features in native Setup -> Camera Sounds (0x2D3 -> 0x2D5):
 *   1. "Shutter Sound": Stock / Z8 A / Leica M + up to 5 named SD WAVs
 *   2. "SD Sounds 6-14" (auto-hidden when <=5 WAVs on card): up to 9 MORE named SD WAVs (total 14!)
 *   3. "Electronic shutter volume": independent Level 1..3 persisted in 0x0F0B
 *   4. Instant 1-shot audio preview via shutter PCM API 0x40E2C590(6, 1, NULL) on menu selection
 *   5. Zero-lag architecture: SD scan/read runs ONCE on UI thread; 10 Hz CaptureService
 *      performs zero ongoing SD polling in steady state.
 */
#include "shutter_sound.h"
#include "shutter_pcm.h"
#include "z502_mem.h"
#include "z502_persist.h"
#include "z502_ui_api.h"

_Static_assert(Z502_SHUTTER_PCM_BYTES == Z502_SHUTTER_PRESET_BYTES,
               "Preset PCM size mismatch");
_Static_assert(Z502_SHUTTER_BYTES_Z8A <= Z502_SHUTTER_PRESET_MAX_BYTES,
               "Z8 A preset exceeds max size");

typedef unsigned long (*z502_heap_alloc_fn)(unsigned int bytes, unsigned int pool);
typedef int (*z502_file_open_fn)(const char *path, unsigned int flags, unsigned int mode);
typedef int (*z502_file_read_fn)(int fd, void *dst, unsigned int bytes, unsigned int *actual);
typedef int (*z502_file_close_fn)(int fd);
typedef unsigned int (*z502_dir_open_fn)(const char *path, int *fd);
typedef unsigned int (*z502_dir_next_fn)(int fd, void *entry);
typedef unsigned int (*z502_dir_close_fn)(int fd);
typedef unsigned int (*z502_sound_play_fn)(unsigned int sound_id, unsigned int flags, void *callback);

#define SH_FILE_OPEN    ((z502_file_open_fn)(unsigned long)FW_FN_FILE_OPEN)
#define SH_FILE_READ    ((z502_file_read_fn)(unsigned long)FW_FN_FILE_READ)
#define SH_FILE_CLOSE   ((z502_file_close_fn)(unsigned long)FW_FN_FILE_CLOSE)
#define SH_DIR_OPEN     ((z502_dir_open_fn)(unsigned long)FW_FN_DIR_OPEN)
#define SH_DIR_NEXT     ((z502_dir_next_fn)(unsigned long)FW_FN_DIR_NEXT)
#define SH_DIR_CLOSE    ((z502_dir_close_fn)(unsigned long)FW_FN_DIR_CLOSE)
#define SH_SOUND_PLAY   ((z502_sound_play_fn)(unsigned long)FW_FN_SHUTTER_PCM_PLAY)
#define SH_FILE_MODE_RO 0x20u

#define SH_DIR_ENTRY_BYTES 0x220u
#define SH_DIR_NAME_OFF    0x0Eu
#define SH_DIR_ATTR_OFF    0x20Eu
#define SH_DIR_FOLDER_BIT  0x10u
#define SH_DIR_END         0x80000030u

#define Z502_DRAM_VALID_LO    0x0A00000000UL
#define Z502_DRAM_VALID_HI    0x0A40000000UL

#define SH_WAV_MAX_SKIP            65536u
#define SH_WAV_TARGET_RATE         48000u
#define SH_BOOT_SD_MAX_TRIES       3u
#define SH_BOOT_SD_INIT_WAIT_TICKS 10u /* 1.0 s deferred boot SD load -> zero startup hitch */
#define SH_BOOT_SD_WAIT_TICKS      15u
#define SH_PREVIEW_SOUND_ID        6u  /* type 0 -> dynamic slot 7 (redirected to custom_pcm) */

static const char k_dir_custom[]    = "A:\\CUSTOM_SOUND";
static const char k_prefix_custom[] = "A:\\CUSTOM_SOUND\\";
static const char k_dir_root[]      = "A:\\";
static const char k_prefix_root[]   = "A:\\";

static inline void shutter_dmb(void) {
#if defined(__aarch64__)
    __asm__ volatile("dmb ishst" ::: "memory");
#else
    __asm__ volatile("" ::: "memory");
#endif
}

static inline unsigned int ks_get_sd_status(unsigned int ks) {
    return (ks >> Z502_SHUTTER_KS_SD_SHIFT) & Z502_SHUTTER_KS_SD_MASK;
}

static inline void ks_set_sd_status(volatile z502_shutter_anchor_t *a, unsigned int st) {
    unsigned int ks = a->key_state;
    ks = (ks & ~(Z502_SHUTTER_KS_SD_MASK << Z502_SHUTTER_KS_SD_SHIFT)) |
         ((st & Z502_SHUTTER_KS_SD_MASK) << Z502_SHUTTER_KS_SD_SHIFT);
    a->key_state = ks;
}

static inline unsigned int ks_get_vol(unsigned int ks) {
    unsigned int v = (ks >> Z502_SHUTTER_KS_VOL_SHIFT) & Z502_SHUTTER_KS_VOL_MASK;
    return (v >= Z502_SHUTTER_VOL_MIN && v <= Z502_SHUTTER_VOL_MAX) ? v : Z502_SHUTTER_DEFAULT_VOL;
}

static inline void ks_set_vol(volatile z502_shutter_anchor_t *a, unsigned int vol) {
    unsigned int ks = a->key_state;
    if (vol < Z502_SHUTTER_VOL_MIN || vol > Z502_SHUTTER_VOL_MAX) {
        vol = Z502_SHUTTER_DEFAULT_VOL;
    }
    ks = (ks & ~(Z502_SHUTTER_KS_VOL_MASK << Z502_SHUTTER_KS_VOL_SHIFT)) |
         ((vol & Z502_SHUTTER_KS_VOL_MASK) << Z502_SHUTTER_KS_VOL_SHIFT);
    a->key_state = ks;
}

static inline unsigned int ks_get_applied_vol(unsigned int ks) {
    return (ks >> Z502_SHUTTER_KS_AVOL_SHIFT) & Z502_SHUTTER_KS_AVOL_MASK;
}

static inline void ks_set_applied_vol(volatile z502_shutter_anchor_t *a, unsigned int vol) {
    unsigned int ks = a->key_state;
    ks = (ks & ~(Z502_SHUTTER_KS_AVOL_MASK << Z502_SHUTTER_KS_AVOL_SHIFT)) |
         ((vol & Z502_SHUTTER_KS_AVOL_MASK) << Z502_SHUTTER_KS_AVOL_SHIFT);
    a->key_state = ks;
}

/* 8 dB steps so Level 1..3 stay audibly distinct on the body speaker.
 * Level 3 is unity and keeps the original PCM bit-exact. */
static unsigned int shutter_vol_gain_q15(unsigned int vol) {
    if (vol <= 1u) return 5193u;   /* -16 dB */
    if (vol == 2u) return 13045u;  /*  -8 dB */
    return 32767u;
}

static int shutter_scale_s16(int sample, unsigned int gain_q15) {
    int v = (sample * (int)gain_q15) / 32767;
    if (v > 32767) v = 32767;
    if (v < -32768) v = -32768;
    return v;
}

static void shutter_scale_pcm(volatile unsigned char *pcm, unsigned int bytes, unsigned int vol) {
    unsigned int gain = shutter_vol_gain_q15(vol);
    unsigned int i;
    if (gain >= 32767u) return;
    for (i = 0u; i + 1u < bytes; i += 2u) {
        int s = (int)(short)((unsigned int)pcm[i] | ((unsigned int)pcm[i + 1u] << 8u));
        s = shutter_scale_s16(s, gain);
        pcm[i] = (unsigned char)(s & 0xFF);
        pcm[i + 1u] = (unsigned char)((s >> 8) & 0xFF);
    }
}

static unsigned int shutter_scaled_word(const unsigned char *src, unsigned int off, unsigned int vol) {
    unsigned int gain = shutter_vol_gain_q15(vol);
    int s0 = (int)(short)((unsigned int)src[off] | ((unsigned int)src[off + 1u] << 8u));
    int s1 = (int)(short)((unsigned int)src[off + 2u] | ((unsigned int)src[off + 3u] << 8u));
    unsigned int u0;
    unsigned int u1;
    s0 = shutter_scale_s16(s0, gain);
    s1 = shutter_scale_s16(s1, gain);
    u0 = (unsigned int)(unsigned short)(short)s0;
    u1 = (unsigned int)(unsigned short)(short)s1;
    return (u0 & 0xFFu) | ((u0 >> 8u) << 8u) | ((u1 & 0xFFu) << 16u) | ((u1 >> 8u) << 24u);
}

static unsigned int persist_load_mode(void) {
    unsigned int lo = z502_persist_get_field(Z502_PERSIST_SHUTTER_SHIFT,
                                             Z502_PERSIST_SHUTTER_MASK,
                                             Z502_SHUTTER_MODE_DEFAULT);
    unsigned int hi = z502_persist_get_field(Z502_PERSIST_SHUTTER_HI_SHIFT,
                                             Z502_PERSIST_SHUTTER_HI_MASK, 0u);
    unsigned int m = lo | (hi << 2u);
    return (m <= Z502_SHUTTER_MODE_MAX) ? m : Z502_SHUTTER_MODE_DEFAULT;
}

static void persist_save_mode(unsigned int mode) {
    z502_persist_set_field(Z502_PERSIST_SHUTTER_SHIFT, Z502_PERSIST_SHUTTER_MASK, mode & 3u);
    z502_persist_set_field(Z502_PERSIST_SHUTTER_HI_SHIFT, Z502_PERSIST_SHUTTER_HI_MASK, (mode >> 2u) & 7u);
    z502_persist_set_field(Z502_PERSIST_SHUTTER_CFG_SHIFT, Z502_PERSIST_SHUTTER_CFG_MASK, 1u);
}

static unsigned int persist_load_vol(void) {
    unsigned int v = z502_persist_get_field(Z502_PERSIST_SHUTTER_VOL_SHIFT,
                                            Z502_PERSIST_SHUTTER_VOL_MASK, 0u);
    return (v >= Z502_SHUTTER_VOL_MIN && v <= Z502_SHUTTER_VOL_MAX) ? v : Z502_SHUTTER_DEFAULT_VOL;
}

static void persist_save_vol(unsigned int vol) {
    if (vol < Z502_SHUTTER_VOL_MIN || vol > Z502_SHUTTER_VOL_MAX) {
        vol = Z502_SHUTTER_DEFAULT_VOL;
    }
    z502_persist_set_field(Z502_PERSIST_SHUTTER_VOL_SHIFT, Z502_PERSIST_SHUTTER_VOL_MASK, vol);
}

static unsigned int ld16le(const unsigned char *p) {
    return (unsigned int)p[0] | ((unsigned int)p[1] << 8u);
}

static unsigned int ld32le(const unsigned char *p) {
    return (unsigned int)p[0] | ((unsigned int)p[1] << 8u) |
           ((unsigned int)p[2] << 16u) | ((unsigned int)p[3] << 24u);
}

static short ld_s16le(const unsigned char *p) {
    return (short)((unsigned short)p[0] | ((unsigned short)p[1] << 8u));
}

static void st_s16le_vol(volatile unsigned char *p, int v) {
    if (v > 32767) v = 32767;
    if (v < -32768) v = -32768;
    p[0] = (unsigned char)(v & 0xFF);
    p[1] = (unsigned char)((v >> 8) & 0xFF);
}

static unsigned int align_up(unsigned int v, unsigned int a) {
    return ((v + a - 1u) / a) * a;
}

static unsigned char ascii_lower(unsigned char c) {
    return (c >= 'A' && c <= 'Z') ? (unsigned char)(c + ('a' - 'A')) : c;
}

static int forbidden_name_char(unsigned int c) {
    return c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' ||
           c == '"' || c == '<' || c == '>' || c == '|';
}

static unsigned int str_len_max(const char *s, unsigned int lim) {
    unsigned int n = 0u;
    while (n < lim && s[n] != '\0') ++n;
    return n;
}

static int cmp_name_nocase(const char *a, const char *b) {
    unsigned int i;
    for (i = 0u; i < Z502_SHUTTER_RAW_NAME_MAX; ++i) {
        unsigned char ca = ascii_lower((unsigned char)a[i]);
        unsigned char cb = ascii_lower((unsigned char)b[i]);
        if (ca != cb) return (ca < cb) ? -1 : 1;
        if (ca == 0u) return 0;
    }
    return 0;
}

static void copy_cstr(char *dst, const char *src, unsigned int cap) {
    unsigned int i = 0u;
    if (cap == 0u) return;
    while (i + 1u < cap && src[i] != '\0') {
        dst[i] = src[i];
        ++i;
    }
    dst[i] = '\0';
}

static unsigned int shutter_crc32_fast(const unsigned char *data, unsigned int len) {
    unsigned int crc = 0xFFFFFFFFu;
    unsigned int i, b;
    for (i = 0u; i < len; ++i) {
        crc ^= (unsigned int)data[i];
        for (b = 0u; b < 8u; ++b) {
            unsigned int mask = (unsigned int)(-(int)(crc & 1u));
            crc = (crc >> 1u) ^ (0xEDB88320u & mask);
        }
    }
    return ~crc;
}

static void shutter_publish_diag(volatile const z502_shutter_anchor_t *a,
                                 volatile const z502_shutter_ram_t *ram) {
    volatile z502_gate_state_t *g = z502_gate_state();
    unsigned int redir = ram ? (ram->ext.slots_redirected & 0xFFu) : 0u;
    unsigned int crc = ram ? ram->ext.active_pcm_crc32 : 0u;
    g->aux0 = (a->applied_mode & 0xFu) |
              ((a->mode & 0xFu) << 4u) |
              (redir << 8u) |
              ((a->apply_count & 0xFFu) << 16u) |
              ((a->error & 0xFFu) << 24u);
    g->aux1 = crc;
}

static void shutter_init_anchor_if_needed(volatile z502_shutter_anchor_t *a) {
    unsigned int cfg;
    if (a->magic == Z502_SHUTTER_MAGIC && a->version == Z502_SHUTTER_VERSION) {
        return;
    }
    z502_zero_vol((volatile unsigned char *)(unsigned long)FW_SHUTTER_ANCHOR_VA,
                  (unsigned int)sizeof(z502_shutter_anchor_t));
    a->version = Z502_SHUTTER_VERSION;
    cfg = z502_persist_get_field(Z502_PERSIST_SHUTTER_CFG_SHIFT,
                                 Z502_PERSIST_SHUTTER_CFG_MASK, 0u);
    a->mode = (cfg != 0u) ? persist_load_mode() : Z502_SHUTTER_MODE_DEFAULT;
    a->applied_mode = Z502_SHUTTER_MODE_STOCK;
    ks_set_vol(a, persist_load_vol());
    if (a->mode >= Z502_SHUTTER_SD_BASE) {
        ks_set_sd_status(a, Z502_SHUTTER_SD_PENDING);
    }
    shutter_dmb();
    a->magic = Z502_SHUTTER_MAGIC;
}

static volatile z502_shutter_ram_t *shutter_ensure_ram(volatile z502_shutter_anchor_t *a) {
    unsigned long raw, aligned;
    z502_heap_alloc_fn alloc_fn;
    volatile z502_shutter_ram_t *ram;

    if (a->ram_va != 0ul) {
        return (volatile z502_shutter_ram_t *)a->ram_va;
    }
    if (a->error != Z502_SHUTTER_ERR_NONE) {
        return (volatile z502_shutter_ram_t *)0;
    }
    alloc_fn = (z502_heap_alloc_fn)(unsigned long)FW_FN_HEAP_ALLOC;
    raw = alloc_fn((unsigned int)(sizeof(z502_shutter_ram_t) + 64u),
                   (unsigned int)FW_HEAP_POOL_DEFAULT);
    if (raw == 0ul) {
        raw = alloc_fn((unsigned int)(sizeof(z502_shutter_ram_t) + 64u), 1u);
    }
    if (raw == 0ul) {
        a->error = Z502_SHUTTER_ERR_ALLOC;
        return (volatile z502_shutter_ram_t *)0;
    }
    aligned = (raw + 63ul) & ~63ul;
    if (aligned < Z502_DRAM_VALID_LO ||
        aligned + (unsigned long)sizeof(z502_shutter_ram_t) > Z502_DRAM_VALID_HI) {
        a->error = Z502_SHUTTER_ERR_RANGE;
        return (volatile z502_shutter_ram_t *)0;
    }
    z502_zero_vol((volatile unsigned char *)aligned, (unsigned int)sizeof(z502_shutter_ram_t));
    ram = (volatile z502_shutter_ram_t *)aligned;
    ram->ext.persist_loaded = 1u;
    ram->ext.boot_sd_wait = SH_BOOT_SD_INIT_WAIT_TICKS;
    shutter_dmb();
    a->ram_va = aligned;
    return ram;
}

/* ---- Directory scanner (exact Z50II 0x402E5F4C / 0x402E5FFC / 0x402E604C ABI) ---- */

static int parse_dir_entry_name(const unsigned char *entry, char out_name[Z502_SHUTTER_RAW_NAME_MAX]) {
    int wide = (entry[SH_DIR_NAME_OFF] != 0u || entry[SH_DIR_NAME_OFF + 1u] != 0u);
    unsigned int i;
    for (i = 0u; i < Z502_SHUTTER_RAW_NAME_MAX; ++i) {
        unsigned int c;
        if (!wide && i >= 13u) return 0;
        c = wide ? ((unsigned int)entry[SH_DIR_NAME_OFF + 2u * i] |
                    ((unsigned int)entry[SH_DIR_NAME_OFF + 2u * i + 1u] << 8u))
                 : (unsigned int)entry[i];
        if (c == 0u) {
            out_name[i] = '\0';
            return (i != 0u && out_name[0] != '.');
        }
        if (c < 32u || c > 126u || forbidden_name_char(c) || i == Z502_SHUTTER_RAW_NAME_MAX - 1u) {
            return 0;
        }
        out_name[i] = (char)c;
    }
    return 0;
}

static int is_wav_filename(const char *name) {
    unsigned int len = str_len_max(name, Z502_SHUTTER_RAW_NAME_MAX);
    return len >= 5u && name[len - 4u] == '.' &&
           ascii_lower((unsigned char)name[len - 3u]) == 'w' &&
           ascii_lower((unsigned char)name[len - 2u]) == 'a' &&
           ascii_lower((unsigned char)name[len - 1u]) == 'v';
}

static void format_wav_labels(const char *raw_name,
                              char disp[Z502_SHUTTER_DISP_NAME_MAX],
                              char shrt[Z502_SHUTTER_SHORT_NAME_MAX]) {
    unsigned int len = str_len_max(raw_name, Z502_SHUTTER_RAW_NAME_MAX);
    unsigned int base_len = (len >= 4u) ? (len - 4u) : len;
    unsigned int i;
    unsigned int dlen = (base_len < Z502_SHUTTER_DISP_NAME_MAX - 1u)
                        ? base_len : (Z502_SHUTTER_DISP_NAME_MAX - 1u);
    unsigned int slen = (base_len < 9u) ? base_len : 9u;
    for (i = 0u; i < dlen; ++i) disp[i] = raw_name[i];
    disp[dlen] = '\0';
    for (i = 0u; i < slen; ++i) shrt[i] = raw_name[i];
    shrt[slen] = '\0';
}

static unsigned int scan_wav_dir(const char *dir_path,
                                 char names[Z502_SHUTTER_SD_MAX_SLOTS][Z502_SHUTTER_RAW_NAME_MAX],
                                 unsigned char *dma_entry_buf) {
    int fd = -1;
    unsigned int count = 0u;
    unsigned int iter;

    if (SH_DIR_OPEN(dir_path, &fd) != 0u || fd < 0) {
        return 0u;
    }

    for (iter = 0u; iter < 128u; ++iter) {
        char cand[Z502_SHUTTER_RAW_NAME_MAX];
        unsigned int status, i;

        z502_zero_vol((volatile unsigned char *)dma_entry_buf, SH_DIR_ENTRY_BYTES);
        z502_mem_dcache_civac(dma_entry_buf, SH_DIR_ENTRY_BYTES);
        status = SH_DIR_NEXT(fd, dma_entry_buf);
        z502_mem_dcache_civac(dma_entry_buf, SH_DIR_ENTRY_BYTES);

        if (status == SH_DIR_END || status != 0u) break;
        if ((dma_entry_buf[SH_DIR_ATTR_OFF] & SH_DIR_FOLDER_BIT) != 0u) continue;
        if (!parse_dir_entry_name(dma_entry_buf, cand)) continue;
        if (!is_wav_filename(cand)) continue;

        for (i = 0u; i < count; ++i) {
            if (cmp_name_nocase(names[i], cand) == 0) break;
        }
        if (i != count) continue;

        if (count < Z502_SHUTTER_SD_MAX_SLOTS) {
            copy_cstr(names[count], cand, Z502_SHUTTER_RAW_NAME_MAX);
            count += 1u;
        } else if (cmp_name_nocase(cand, names[Z502_SHUTTER_SD_MAX_SLOTS - 1u]) < 0) {
            copy_cstr(names[Z502_SHUTTER_SD_MAX_SLOTS - 1u], cand, Z502_SHUTTER_RAW_NAME_MAX);
        } else {
            continue;
        }
        for (i = count - 1u; i > 0u; --i) {
            if (cmp_name_nocase(names[i - 1u], names[i]) > 0) {
                char tmp[Z502_SHUTTER_RAW_NAME_MAX];
                copy_cstr(tmp, names[i - 1u], Z502_SHUTTER_RAW_NAME_MAX);
                copy_cstr(names[i - 1u], names[i], Z502_SHUTTER_RAW_NAME_MAX);
                copy_cstr(names[i], tmp, Z502_SHUTTER_RAW_NAME_MAX);
            } else {
                break;
            }
        }
    }

    (void)SH_DIR_CLOSE(fd);
    return count;
}

static void shutter_scan_sd_catalog(volatile z502_shutter_ram_t *ram) {
    char tmp_names[Z502_SHUTTER_SD_MAX_SLOTS][Z502_SHUTTER_RAW_NAME_MAX];
    unsigned char *entry_buf = (unsigned char *)(unsigned long)&ram->io_buf[0];
    unsigned int cnt;
    unsigned int use_root = 0u;
    unsigned int i;

    cnt = scan_wav_dir(k_dir_custom, tmp_names, entry_buf);
    if (cnt == 0u) {
        cnt = scan_wav_dir(k_dir_root, tmp_names, entry_buf);
        use_root = 1u;
    }

    ram->cat.count = cnt;
    ram->cat.use_root = use_root;
    for (i = 0u; i < cnt; ++i) {
        char disp[Z502_SHUTTER_DISP_NAME_MAX];
        char shrt[Z502_SHUTTER_SHORT_NAME_MAX];
        format_wav_labels(tmp_names[i], disp, shrt);
        copy_cstr((char *)(unsigned long)ram->cat.raw_names[i], tmp_names[i], Z502_SHUTTER_RAW_NAME_MAX);
        copy_cstr((char *)(unsigned long)ram->cat.disp_names[i], disp, Z502_SHUTTER_DISP_NAME_MAX);
        copy_cstr((char *)(unsigned long)ram->cat.short_names[i], shrt, Z502_SHUTTER_SHORT_NAME_MAX);
    }
    ram->cat.scanned = 1u;
    shutter_dmb();
}

/* ---- DMA-coherent 8 KiB buffered WAV reader + mono/resampler -> 48 kHz stereo ---- */

typedef struct dma_reader {
    int            fd;
    unsigned char *io_buf;
    unsigned int   pos;
    unsigned int   len;
    int            eof;
} dma_reader_t;

static void dma_reader_init(dma_reader_t *r, int fd, unsigned char *io_buf) {
    r->fd = fd;
    r->io_buf = io_buf;
    r->pos = 0u;
    r->len = 0u;
    r->eof = 0;
}

static int dma_reader_refill(dma_reader_t *r) {
    unsigned int got = 0u;
    if (r->eof) return 0;
    z502_mem_dcache_civac(r->io_buf, Z502_SHUTTER_IO_BUF_BYTES);
    if (SH_FILE_READ(r->fd, r->io_buf, Z502_SHUTTER_IO_BUF_BYTES, &got) < 0 ||
        got == 0u || got > Z502_SHUTTER_IO_BUF_BYTES) {
        r->eof = 1;
        r->pos = 0u;
        r->len = 0u;
        return 0;
    }
    z502_mem_dcache_civac(r->io_buf, got);
    r->pos = 0u;
    r->len = got;
    return 1;
}

static int dma_read_bytes(dma_reader_t *r, unsigned char *dst, unsigned int n) {
    unsigned int done = 0u;
    while (done < n) {
        unsigned int avail, take, i;
        if (r->pos >= r->len) {
            if (!dma_reader_refill(r)) return 0;
        }
        avail = r->len - r->pos;
        take = (n - done < avail) ? (n - done) : avail;
        if (dst) {
            for (i = 0u; i < take; ++i) dst[done + i] = r->io_buf[r->pos + i];
        }
        r->pos += take;
        done += take;
    }
    return 1;
}

static int dma_next_frame(dma_reader_t *r, unsigned int *rem_bytes, unsigned int channels,
                          int *out_l, int *out_r) {
    unsigned int fsz = channels * 2u;
    unsigned char fb[4];
    if (*rem_bytes < fsz) return 0;
    if (!dma_read_bytes(r, fb, fsz)) {
        *rem_bytes = 0u;
        return 0;
    }
    *rem_bytes -= fsz;
    if (channels == 1u) {
        int s = (int)ld_s16le(fb);
        *out_l = s;
        *out_r = s;
    } else {
        *out_l = (int)ld_s16le(fb);
        *out_r = (int)ld_s16le(fb + 2u);
    }
    return 1;
}

static void build_sd_file_path(char out[96], volatile const z502_shutter_ram_t *ram, unsigned int sd_idx) {
    const char *prefix = ram->cat.use_root ? k_prefix_root : k_prefix_custom;
    unsigned int p = 0u, j = 0u;
    while (prefix[p] != '\0' && p < 30u) {
        out[p] = prefix[p];
        ++p;
    }
    while (j < Z502_SHUTTER_RAW_NAME_MAX - 1u && p < 95u) {
        char c = ram->cat.raw_names[sd_idx][j++];
        if (c == '\0') break;
        out[p++] = c;
    }
    out[p] = '\0';
}

static unsigned int shutter_load_sd_slot(volatile z502_shutter_ram_t *ram, unsigned int sd_idx) {
    char path[96];
    int fd;
    dma_reader_t r;
    unsigned char hdr[16];
    unsigned int have_fmt = 0u, channels = 0u, rate = 0u, data_bytes = 0u;
    unsigned int chunk_idx, out_bytes = 0u, play_bytes = 0u;
    unsigned char *pcm_dst = (unsigned char *)(unsigned long)&ram->custom_pcm[0];

    if (sd_idx >= ram->cat.count) {
        return Z502_SHUTTER_SD_NOT_FOUND;
    }

    build_sd_file_path(path, ram, sd_idx);
    fd = SH_FILE_OPEN(path, 0u, SH_FILE_MODE_RO);
    if (fd < 0) {
        return Z502_SHUTTER_SD_NOT_FOUND;
    }

    dma_reader_init(&r, fd, (unsigned char *)(unsigned long)&ram->io_buf[0]);

    if (!dma_read_bytes(&r, hdr, 12u) ||
        ld32le(hdr) != 0x46464952u ||
        ld32le(hdr + 8u) != 0x45564157u) {
        (void)SH_FILE_CLOSE(fd);
        return Z502_SHUTTER_SD_BAD_WAV;
    }

    for (chunk_idx = 0u; chunk_idx < 32u; ++chunk_idx) {
        unsigned int cid, csz;
        if (!dma_read_bytes(&r, hdr, 8u)) {
            (void)SH_FILE_CLOSE(fd);
            return Z502_SHUTTER_SD_BAD_WAV;
        }
        cid = ld32le(hdr);
        csz = ld32le(hdr + 4u);

        if (cid == 0x20746D66u) {
            unsigned int audio_fmt, bps, extra;
            if (csz < 16u || (csz - 16u) > SH_WAV_MAX_SKIP || !dma_read_bytes(&r, hdr, 16u)) {
                (void)SH_FILE_CLOSE(fd);
                return Z502_SHUTTER_SD_BAD_WAV;
            }
            audio_fmt = ld16le(hdr + 0u);
            channels  = ld16le(hdr + 2u);
            rate      = ld32le(hdr + 4u);
            bps       = ld16le(hdr + 14u);
            extra = (csz - 16u) + (csz & 1u);
            if (extra > SH_WAV_MAX_SKIP || (extra > 0u && !dma_read_bytes(&r, (unsigned char *)0, extra))) {
                (void)SH_FILE_CLOSE(fd);
                return Z502_SHUTTER_SD_BAD_WAV;
            }
            if (audio_fmt != 1u || bps != 16u || (channels != 1u && channels != 2u) ||
                rate < 8000u || rate > 96000u) {
                (void)SH_FILE_CLOSE(fd);
                return Z502_SHUTTER_SD_BAD_WAV;
            }
            have_fmt = 1u;
        } else if (cid == 0x61746164u) {
            if (!have_fmt || csz < 4u) {
                (void)SH_FILE_CLOSE(fd);
                return Z502_SHUTTER_SD_BAD_WAV;
            }
            data_bytes = csz;
            break;
        } else {
            if (csz > SH_WAV_MAX_SKIP) {
                (void)SH_FILE_CLOSE(fd);
                return Z502_SHUTTER_SD_BAD_WAV;
            }
            unsigned int skip = csz + (csz & 1u);
            if (skip > SH_WAV_MAX_SKIP || (skip > 0u && !dma_read_bytes(&r, (unsigned char *)0, skip))) {
                (void)SH_FILE_CLOSE(fd);
                return Z502_SHUTTER_SD_BAD_WAV;
            }
        }
    }

    if (data_bytes == 0u) {
        (void)SH_FILE_CLOSE(fd);
        return Z502_SHUTTER_SD_BAD_WAV;
    }

    if (rate == SH_WAV_TARGET_RATE && channels == 2u) {
        unsigned int want = (data_bytes > Z502_SHUTTER_PCM_BUF_BYTES)
                            ? Z502_SHUTTER_PCM_BUF_BYTES : data_bytes;
        want &= ~3u;
        while (out_bytes < want) {
            unsigned int avail, take, i;
            if (r.pos >= r.len) {
                if (!dma_reader_refill(&r)) break;
            }
            avail = r.len - r.pos;
            take = (want - out_bytes < avail) ? (want - out_bytes) : avail;
            for (i = 0u; i < take; ++i) pcm_dst[out_bytes + i] = r.io_buf[r.pos + i];
            r.pos += take;
            out_bytes += take;
        }
        out_bytes &= ~3u;
    } else if (rate == SH_WAV_TARGET_RATE && channels == 1u) {
        unsigned int rem = data_bytes;
        int l = 0, rv = 0;
        while (out_bytes + 4u <= Z502_SHUTTER_PCM_BUF_BYTES &&
               dma_next_frame(&r, &rem, 1u, &l, &rv)) {
            st_s16le_vol(&ram->custom_pcm[out_bytes + 0u], l);
            st_s16le_vol(&ram->custom_pcm[out_bytes + 2u], rv);
            out_bytes += 4u;
        }
    } else {
        unsigned int rem = data_bytes;
        int prev_l = 0, prev_r = 0, cur_l = 0, cur_r = 0;
        unsigned long long pos_scaled = 0ULL;
        unsigned int in_idx = 0u;
        unsigned int max_frames = Z502_SHUTTER_PCM_BUF_BYTES / 4u;
        unsigned int out_frames = 0u;

        if (dma_next_frame(&r, &rem, channels, &prev_l, &prev_r)) {
            if (!dma_next_frame(&r, &rem, channels, &cur_l, &cur_r)) {
                cur_l = prev_l;
                cur_r = prev_r;
            }
            while (out_frames < max_frames) {
                unsigned int need_idx = (unsigned int)(pos_scaled / (unsigned long long)SH_WAV_TARGET_RATE);
                unsigned int frac = (unsigned int)(pos_scaled % (unsigned long long)SH_WAV_TARGET_RATE);
                int ok = 1;
                while (in_idx < need_idx) {
                    prev_l = cur_l;
                    prev_r = cur_r;
                    in_idx += 1u;
                    if (!dma_next_frame(&r, &rem, channels, &cur_l, &cur_r)) {
                        ok = 0;
                        break;
                    }
                }
                if (!ok) break;
                {
                    long long inv = (long long)(SH_WAV_TARGET_RATE - frac);
                    long long f   = (long long)frac;
                    int ol = (int)(((long long)prev_l * inv + (long long)cur_l * f) / (long long)SH_WAV_TARGET_RATE);
                    int or_ = (int)(((long long)prev_r * inv + (long long)cur_r * f) / (long long)SH_WAV_TARGET_RATE);
                    st_s16le_vol(&ram->custom_pcm[out_bytes + 0u], ol);
                    st_s16le_vol(&ram->custom_pcm[out_bytes + 2u], or_);
                    out_bytes += 4u;
                    out_frames += 1u;
                }
                pos_scaled += (unsigned long long)rate;
            }
        }
    }

    (void)SH_FILE_CLOSE(fd);

    if (out_bytes < Z502_SHUTTER_SD_MIN_BYTES) {
        return Z502_SHUTTER_SD_BAD_WAV;
    }

    play_bytes = align_up(out_bytes, Z502_SHUTTER_DMA_ALIGN);
    if (play_bytes > Z502_SHUTTER_PCM_BUF_BYTES) {
        play_bytes = Z502_SHUTTER_PCM_BUF_BYTES;
    }
    if (play_bytes > out_bytes) {
        z502_zero_vol(&ram->custom_pcm[out_bytes], play_bytes - out_bytes);
    }
    shutter_scale_pcm(&ram->custom_pcm[0], play_bytes, ks_get_vol(z502_shutter_anchor()->key_state));
    z502_mem_dcache_civac(pcm_dst, play_bytes);

    ram->ext.sd_sample_rate = rate;
    ram->ext.sd_pcm_len = play_bytes;
    ram->ext.sd_loads += 1u;
    ram->ext.sd_pcm_gen += 1u;
    ram->ext.active_pcm_crc32 = shutter_crc32_fast(pcm_dst, (play_bytes < 8192u) ? play_bytes : 8192u) ^ play_bytes;
    shutter_dmb();
    return Z502_SHUTTER_SD_OK;
}

/* ---- Audio slot redirection & Firmware control sync ---- */

static void shutter_sync_slot_backups(volatile z502_shutter_ram_t *ram) {
    volatile const z502_shutter_slot_desc_t *hw =
        (volatile const z502_shutter_slot_desc_t *)(unsigned long)FW_SND_SLOT_BASE_VA;
    unsigned long pcm_va = (unsigned long)&ram->custom_pcm[0];
    unsigned int mask = ram->ext.slots_backed_up;
    unsigned int i;
    for (i = 0u; i < (unsigned int)FW_SND_SLOT_COUNT; ++i) {
        unsigned long cur_ptr = hw[i].ptr;
        unsigned int cur_len = hw[i].byte_len;
        if (cur_ptr != 0ul && cur_len > 0u && cur_ptr != pcm_va) {
            ram->orig_slots[i].ptr = cur_ptr;
            ram->orig_slots[i].byte_len = cur_len;
            ram->orig_slots[i].reserved = hw[i].reserved;
            mask |= (1u << i);
        }
    }
    if (mask != ram->ext.slots_backed_up) {
        shutter_dmb();
        ram->ext.slots_backed_up = mask;
    }
}

static void shutter_redirect_dynamic_slots(volatile z502_shutter_ram_t *ram, unsigned int pcm_len) {
    volatile z502_shutter_slot_desc_t *hw =
        (volatile z502_shutter_slot_desc_t *)(unsigned long)FW_SND_SLOT_BASE_VA;
    unsigned long pcm_va = (unsigned long)&ram->custom_pcm[0];
    unsigned int mask = 0u;
    unsigned int i;
    for (i = 0u; i < (unsigned int)FW_SND_SLOT_COUNT; ++i) {
        hw[i].ptr = pcm_va;
        hw[i].byte_len = pcm_len;
        mask |= (1u << i);
    }
    ram->ext.slots_redirected = mask;
    ram->ext.active_pcm_len = pcm_len;
    shutter_dmb();
    z502_mem_dcache_clean((const void *)(unsigned long)FW_SND_SLOT_BASE_VA,
                          (unsigned long)(FW_SND_SLOT_COUNT * sizeof(z502_shutter_slot_desc_t)));
}

static void shutter_restore_dynamic_slots(volatile z502_shutter_ram_t *ram) {
    unsigned int redir = ram->ext.slots_redirected;
    unsigned int backed = ram->ext.slots_backed_up;
    volatile z502_shutter_slot_desc_t *hw =
        (volatile z502_shutter_slot_desc_t *)(unsigned long)FW_SND_SLOT_BASE_VA;
    unsigned int i;
    if (redir == 0u) return;
    for (i = 0u; i < (unsigned int)FW_SND_SLOT_COUNT; ++i) {
        if (((redir >> i) & 1u) == 0u) continue;
        if ((backed >> i) & 1u) {
            hw[i].ptr = ram->orig_slots[i].ptr;
            hw[i].byte_len = ram->orig_slots[i].byte_len;
        } else {
            hw[i].ptr = 0ul;
            hw[i].byte_len = 0u;
        }
    }
    ram->ext.slots_redirected = 0u;
    ram->ext.active_pcm_len = 0u;
    shutter_dmb();
    z502_mem_dcache_clean((const void *)(unsigned long)FW_SND_SLOT_BASE_VA,
                          (unsigned long)(FW_SND_SLOT_COUNT * sizeof(z502_shutter_slot_desc_t)));
}

/** 判断当前是否处于全电子快门连拍，只有这时才需要扬声器电子快门音。 */
__attribute__((used))
static unsigned int shutter_hsfc_is_electronic(void) {
    unsigned int md = *(volatile const unsigned int *)(unsigned long)FW_HSFC_MODE_VA;
    /* Z50II 仅 C30=3、C15=6：无机械帘幕，需电子快门音 */
    return (md == 3u || md == 6u) ? 1u : 0u;
}

/** 读取释放模式类别：单张=0，连拍（含 C15/C30）=1，自拍=4；拍不拍、重启都不改变。 */
static unsigned int shutter_drive_category(void) {
    return *(volatile const unsigned int *)(unsigned long)FW_DRIVE_CATEGORY_VA;
}

/** 当前是否应按全电子连拍播放电子快门音。
 * HSFC 在单张/自拍会残留 3 或 6，必须先用释放模式类别限定为连拍，
 * 再在连拍类别下按 HSFC 的 C15=6、C30=3 判断。 */
static unsigned int shutter_want_electronic_click(volatile z502_shutter_ram_t *ram) {
    (void)ram;
    if (shutter_drive_category() != FW_DRIVE_CATEGORY_CONTINUOUS) {
        return 0u;
    }
    return shutter_hsfc_is_electronic();
}

static void shutter_sync_fw_controls(volatile const z502_shutter_anchor_t *a,
                                     volatile z502_shutter_ram_t *ram,
                                     unsigned int preview) {
    volatile unsigned int *p_en = (volatile unsigned int *)(unsigned long)FW_PROP_SHUTTER_EN_VA;
    volatile unsigned int *p_type = (volatile unsigned int *)(unsigned long)FW_PROP_SHUTTER_TYPE_VA;
    volatile unsigned int *p_vol = (volatile unsigned int *)(unsigned long)FW_SND_SHUTTER_VOL_VA;
    volatile const unsigned int *p_silent = (volatile const unsigned int *)(unsigned long)FW_PROP_SILENT_VA;
    unsigned int target_vol = Z502_SHUTTER_VOL_MAX; /* PCM carries the 1..3 steps */
    (void)a;

    if (!ram->saved_ctrl.valid) {
        /* 若采样时电子音开关已被打开，不能把 1 当成机械快门的原厂值 */
        ram->saved_ctrl.shutter_en = (*p_en == 1u) ? 0u : *p_en;
        ram->saved_ctrl.shutter_type = *p_type;
        ram->saved_ctrl.shutter_vol = *p_vol;
        shutter_dmb();
        ram->saved_ctrl.valid = 1u;
    }

    if (*p_silent == 1u) {
        if (*p_en != 0u) {
            *p_en = 0u;
            shutter_dmb();
        }
        return;
    }

    /* 机械/电子前帘靠物理快门发声；菜单试听仍允许出声。
     * 单张/自拍由释放模式类别排除；连拍类别下 C15/C30 以 HSFC 为准；
     * 强制电子快门开启（Word4 标志或原厂 d6 电子模式寄存器为 2）时允许电子音。 */
    if (preview == 0u && ram->preview_hold_ticks == 0u &&
        shutter_want_electronic_click(ram) == 0u &&
        *(volatile const unsigned int *)(unsigned long)FW_PROP_ES_MODE_VA != 2u &&
        z502_persist_get_field_w4(Z502_PERSIST_W4_FORCE_ES_SHIFT,
                                  Z502_PERSIST_W4_FORCE_ES_MASK, 0u) == 0u) {
        *p_en = ram->saved_ctrl.shutter_en;
        *p_type = ram->saved_ctrl.shutter_type;
        *p_vol = ram->saved_ctrl.shutter_vol;
        shutter_dmb();
        return;
    }

    if (*p_en != 1u) *p_en = 1u;
    if (*p_type != 0u) *p_type = 0u;
    if (*p_vol != target_vol) *p_vol = target_vol;
    shutter_dmb();
}

static void shutter_restore_fw_controls(volatile z502_shutter_ram_t *ram) {
    volatile unsigned int *p_en = (volatile unsigned int *)(unsigned long)FW_PROP_SHUTTER_EN_VA;
    volatile unsigned int *p_type = (volatile unsigned int *)(unsigned long)FW_PROP_SHUTTER_TYPE_VA;
    volatile unsigned int *p_vol = (volatile unsigned int *)(unsigned long)FW_SND_SHUTTER_VOL_VA;
    if (!ram->saved_ctrl.valid) return;
    *p_en = ram->saved_ctrl.shutter_en;
    *p_type = ram->saved_ctrl.shutter_type;
    *p_vol = ram->saved_ctrl.shutter_vol;
    ram->saved_ctrl.valid = 0u;
    shutter_dmb();
}

static int shutter_needs_reapply(volatile const z502_shutter_ram_t *ram, unsigned int mode) {
    static const unsigned int k_probe_offs[8] = {
        0u, 64u, 512u, 1536u, 3072u, 4608u, 6144u, 7680u,
    };
    volatile const unsigned char *buf = &ram->custom_pcm[0];
    volatile const z502_shutter_slot_desc_t *hw =
        (volatile const z502_shutter_slot_desc_t *)(unsigned long)FW_SND_SLOT_BASE_VA;
    unsigned long pcm_va = (unsigned long)buf;
    unsigned int redir = ram->ext.slots_redirected;
    unsigned int exp_len = (mode >= Z502_SHUTTER_SD_BASE)
                           ? ram->ext.sd_pcm_len
                           : k_z502_shutter_preset_bytes[mode - 1u];
    unsigned int k, i;

    if (exp_len == 0u) return 1;

    if (mode >= Z502_SHUTTER_MODE_Z8A && mode <= Z502_SHUTTER_MODE_LEICA) {
        const unsigned char *pcm = k_z502_shutter_presets[mode - 1u];
        for (k = 0u; k < 8u; ++k) {
            unsigned int off = k_probe_offs[k];
            unsigned int exp;
            unsigned int got;
            if (off + 3u >= exp_len) {
                continue;
            }
            exp = shutter_scaled_word(pcm, off, ks_get_vol(z502_shutter_anchor()->key_state));
            got = *(volatile const unsigned int *)(unsigned long)(buf + off);
            if (got != exp) return 1;
        }
        if (exp_len >= 4u) {
            unsigned int tail = exp_len - 4u;
            unsigned int exp = shutter_scaled_word(pcm, tail, ks_get_vol(z502_shutter_anchor()->key_state));
            unsigned int got = *(volatile const unsigned int *)(unsigned long)(buf + tail);
            if (got != exp) return 1;
        }
    }

    for (i = 0u; i < (unsigned int)FW_SND_SLOT_COUNT; ++i) {
        if (hw[i].ptr != pcm_va ||
            hw[i].byte_len != exp_len ||
            ((redir >> i) & 1u) == 0u) {
            return 1;
        }
    }
    return 0;
}

static void shutter_apply_preset(volatile const z502_shutter_anchor_t *a,
                                 volatile z502_shutter_ram_t *ram,
                                 unsigned int mode) {
    const unsigned char *pcm = k_z502_shutter_presets[mode - 1u];
    unsigned int pcm_len = k_z502_shutter_preset_bytes[mode - 1u];
    z502_copy_to_vol(&ram->custom_pcm[0], pcm, pcm_len);
    shutter_scale_pcm(&ram->custom_pcm[0], pcm_len, ks_get_vol(a->key_state));
    z502_mem_dcache_clean((const void *)(unsigned long)&ram->custom_pcm[0],
                          pcm_len);
    shutter_sync_slot_backups(ram);
    shutter_redirect_dynamic_slots(ram, pcm_len);
    ram->preview_hold_ticks = 0u;
    shutter_sync_fw_controls(a, ram, 0u);
    ram->ext.active_pcm_crc32 = shutter_crc32_fast(
        (const unsigned char *)(unsigned long)&ram->custom_pcm[0], pcm_len);
}

static void shutter_apply_sd_slots(volatile const z502_shutter_anchor_t *a,
                                   volatile z502_shutter_ram_t *ram) {
    unsigned int pcm_len = ram->ext.sd_pcm_len;
    if (pcm_len == 0u) return;
    shutter_sync_slot_backups(ram);
    shutter_redirect_dynamic_slots(ram, pcm_len);
    ram->preview_hold_ticks = 0u;
    shutter_sync_fw_controls(a, ram, 0u);
    ram->ext.applied_sd_gen = ram->ext.sd_pcm_gen;
    ram->ext.active_pcm_crc32 = shutter_crc32_fast(
        (const unsigned char *)(unsigned long)&ram->custom_pcm[0],
        (pcm_len < 8192u) ? pcm_len : 8192u) ^ pcm_len;
}

static void shutter_restore_stock(volatile z502_shutter_ram_t *ram) {
    unsigned int zero_len = ram->ext.active_pcm_len;
    if (zero_len == 0u || zero_len > Z502_SHUTTER_PRESET_MAX_BYTES) {
        zero_len = Z502_SHUTTER_PRESET_MAX_BYTES;
    }
    shutter_restore_dynamic_slots(ram);
    ram->preview_hold_ticks = 0u;
    shutter_restore_fw_controls(ram);
    z502_zero_vol(&ram->custom_pcm[0], zero_len);
    ram->ext.active_pcm_crc32 = 0u;
}

static void shutter_maybe_play_preview(volatile z502_shutter_anchor_t *a,
                                       volatile z502_shutter_ram_t *ram) {
    volatile const unsigned int *p_silent = (volatile const unsigned int *)(unsigned long)FW_PROP_SILENT_VA;
    if ((a->key_state & Z502_SHUTTER_KS_PREVIEW_BIT) == 0u) return;
    if (!ram || a->applied_mode == Z502_SHUTTER_MODE_STOCK || *p_silent == 1u) {
        a->key_state &= ~Z502_SHUTTER_KS_PREVIEW_BIT;
        shutter_dmb();
        return;
    }
    /* 槽位尚未切到当前 PCM 时保留试听标记，等下一拍再播 */
    if (ram->ext.slots_redirected == 0u || ram->ext.active_pcm_len == 0u) return;
    a->key_state &= ~Z502_SHUTTER_KS_PREVIEW_BIT;
    ram->preview_hold_ticks = Z502_SHUTTER_PREVIEW_HOLD_TICKS;
    shutter_dmb();
    shutter_sync_fw_controls(a, ram, 1u);
    /* 走原厂电子快门 PCM 槽播放接口 0x40E2C590(6, 1, NULL)：w1=1 为单次播放，w1=0 会循环 */
    (void)SH_SOUND_PLAY(SH_PREVIEW_SOUND_ID, 1u, (void *)0);
    ram->ext.preview_plays += 1u;
}

static void shutter_poll_hotkey(volatile z502_shutter_anchor_t *a,
                                volatile z502_shutter_ram_t *ram) {
    volatile const unsigned int *keys = (volatile const unsigned int *)(unsigned long)FW_KEYS_STATE_VA;
    unsigned int sw0 = keys[0];
    unsigned int sw1 = keys[1];
    int combo = ((sw0 & Z502_KEY_SW0_AEL_MASK) != 0u) &&
                ((sw1 & Z502_KEY_SW1_REC_MASK) != 0u) &&
                ((sw0 & Z502_KEY_SW0_HALF_MASK) == 0u);
    unsigned int ks = a->key_state;
    unsigned int upper = ks & ~0x1FFu;
    unsigned int hold = ks & 0xFFu;
    unsigned int latched = (ks >> 8u) & 1u;

    if (!combo) {
        if ((ks & 0x1FFu) != 0u) a->key_state = upper;
        return;
    }
    if (latched != 0u) return;

    if (hold < 255u) hold += 1u;
    if (hold >= Z502_SHUTTER_HOLD_TICKS) {
        unsigned int total_modes = Z502_SHUTTER_BUILTIN_COUNT + (ram ? ram->cat.count : 0u);
        unsigned int next_mode = (a->mode + 1u) % total_modes;
        a->key_state = upper | hold | 0x100u;
        a->mode = next_mode;
        if (next_mode >= Z502_SHUTTER_SD_BASE && ram) {
            ram->ext.sd_busy = 1u;
            shutter_dmb();
            unsigned int res = shutter_load_sd_slot(ram, next_mode - Z502_SHUTTER_SD_BASE);
            ks_set_sd_status(a, res);
            ram->ext.sd_busy = 0u;
        }
        persist_save_mode(next_mode);
        if (ram) ram->ext.persist_saves += 1u;
        shutter_dmb();
    } else {
        a->key_state = upper | hold;
    }
}

/* ---- Shared UI-thread selection helper ---- */

static void shutter_select_mode_from_ui(unsigned int target_mode) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    shutter_init_anchor_if_needed(a);
    if (target_mode > Z502_SHUTTER_MODE_MAX) target_mode = Z502_SHUTTER_MODE_STOCK;
    ram = shutter_ensure_ram(a);

    if (target_mode >= Z502_SHUTTER_SD_BASE && ram) {
        unsigned int res;
        ram->ext.sd_busy = 1u;
        shutter_dmb();
        if (!ram->cat.scanned) {
            shutter_scan_sd_catalog(ram);
        }
        res = shutter_load_sd_slot(ram, target_mode - Z502_SHUTTER_SD_BASE);
        ks_set_sd_status(a, res);
        a->mode = target_mode;
        ram->ext.boot_sd_tries = SH_BOOT_SD_MAX_TRIES;
        if (res == Z502_SHUTTER_SD_OK) {
            a->key_state |= Z502_SHUTTER_KS_PREVIEW_BIT;
        }
        ram->ext.sd_busy = 0u;
    } else {
        a->mode = target_mode;
        ks_set_sd_status(a, Z502_SHUTTER_SD_IDLE);
        if (target_mode != Z502_SHUTTER_MODE_STOCK) {
            a->key_state |= Z502_SHUTTER_KS_PREVIEW_BIT;
        }
    }

    persist_save_mode(target_mode);
    if (ram) ram->ext.persist_saves += 1u;
    shutter_dmb();
}

/* ---- Primary Menu Row: "Shutter Sound" (0..3 built-in + SD WAVs 1..5) ---- */

__attribute__((used))
void z502_shutter_sound_menu_open(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    shutter_init_anchor_if_needed(a);
    ram = shutter_ensure_ram(a);
    if (!ram || ram->ext.sd_busy != 0u) return;
    ram->ext.sd_busy = 1u;
    shutter_dmb();
    shutter_scan_sd_catalog(ram);
    ram->ext.sd_busy = 0u;
    shutter_dmb();
}

__attribute__((used))
unsigned int z502_shutter_sound_menu_count(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    unsigned int sd_show = 0u;
    shutter_init_anchor_if_needed(a);
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;
    if (ram) {
        sd_show = (ram->cat.count > Z502_SHUTTER_SD_BANK1_MAX)
                  ? Z502_SHUTTER_SD_BANK1_MAX : ram->cat.count;
    }
    return Z502_SHUTTER_BUILTIN_COUNT + sd_show;
}

__attribute__((used))
unsigned int z502_shutter_sound_menu_get(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    shutter_init_anchor_if_needed(a);
    if (a->mode < Z502_SHUTTER_SD_BASE + Z502_SHUTTER_SD_BANK1_MAX) {
        return a->mode;
    }
    return 0u; /* bank2 active -> cursor defaults cleanly when opening bank1 */
}

__attribute__((used))
const char *z502_shutter_sound_menu_option_label(unsigned int idx) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    if (idx < Z502_SHUTTER_SD_BASE) return (const char *)0;
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;
    if (ram && (idx - Z502_SHUTTER_SD_BASE) < ram->cat.count) {
        return (const char *)(unsigned long)ram->cat.disp_names[idx - Z502_SHUTTER_SD_BASE];
    }
    return (const char *)0;
}

__attribute__((used))
const char *z502_shutter_sound_menu_short(unsigned int idx) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    unsigned int actual;
    (void)idx;
    shutter_init_anchor_if_needed(a);
    actual = a->mode;
    if (actual < Z502_SHUTTER_SD_BASE) return (const char *)0;
    if (ks_get_sd_status(a->key_state) == Z502_SHUTTER_SD_BAD_WAV) {
        return (fw_ui_language() == FW_LANG_ZH) ? "\xE6\x97\xA0\xE6\xB3\x95\xE6\x92\xAD\xE6\x94\xBE" : "Error";
    }
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;
    if (ram && (actual - Z502_SHUTTER_SD_BASE) < ram->cat.count) {
        return (const char *)(unsigned long)ram->cat.short_names[actual - Z502_SHUTTER_SD_BASE];
    }
    return (fw_ui_language() == FW_LANG_ZH)
           ? "\xE5\xAD\x98\xE5\x82\xA8\xE5\x8D\xA1\xE5\xA3\xB0\xE9\x9F\xB3"
           : "Card sound";
}

__attribute__((used))
void z502_shutter_sound_menu_pick(unsigned int idx) {
    if (idx >= Z502_SHUTTER_SD_BASE + Z502_SHUTTER_SD_BANK1_MAX) {
        idx = Z502_SHUTTER_MODE_STOCK;
    }
    shutter_select_mode_from_ui(idx);
}

/* ---- Overflow Menu Row: "SD Sounds 6-14" (auto-hidden when <=5 WAVs) ---- */

__attribute__((used))
unsigned int z502_shutter_sound_sd2_visible(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    shutter_init_anchor_if_needed(a);
    ram = shutter_ensure_ram(a);
    if (!ram) return 0u;
    if (!ram->cat.scanned && ram->ext.sd_busy == 0u) {
        ram->ext.sd_busy = 1u;
        shutter_dmb();
        shutter_scan_sd_catalog(ram);
        ram->ext.sd_busy = 0u;
        shutter_dmb();
    }
    return (ram->cat.count > Z502_SHUTTER_SD_BANK1_MAX) ? 1u : 0u;
}

__attribute__((used))
void z502_shutter_sound_sd2_open(void) {
    z502_shutter_sound_menu_open();
}

__attribute__((used))
unsigned int z502_shutter_sound_sd2_count(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    shutter_init_anchor_if_needed(a);
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;
    if (ram && ram->cat.count > Z502_SHUTTER_SD_BANK1_MAX) {
        unsigned int extra = ram->cat.count - Z502_SHUTTER_SD_BANK1_MAX;
        return (extra <= Z502_SHUTTER_SD_BANK2_MAX) ? extra : Z502_SHUTTER_SD_BANK2_MAX;
    }
    return 1u;
}

__attribute__((used))
unsigned int z502_shutter_sound_sd2_get(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    unsigned int base2 = Z502_SHUTTER_SD_BASE + Z502_SHUTTER_SD_BANK1_MAX;
    shutter_init_anchor_if_needed(a);
    if (a->mode >= base2 && a->mode <= Z502_SHUTTER_MODE_MAX) {
        return a->mode - base2;
    }
    return 0u;
}

__attribute__((used))
const char *z502_shutter_sound_sd2_option_label(unsigned int idx) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    unsigned int sd_idx = Z502_SHUTTER_SD_BANK1_MAX + idx;
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;
    if (ram && sd_idx < ram->cat.count) {
        return (const char *)(unsigned long)ram->cat.disp_names[sd_idx];
    }
    return (const char *)0;
}

__attribute__((used))
const char *z502_shutter_sound_sd2_short(unsigned int idx) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    unsigned int base2 = Z502_SHUTTER_SD_BASE + Z502_SHUTTER_SD_BANK1_MAX;
    (void)idx;
    shutter_init_anchor_if_needed(a);
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;
    if (a->mode >= base2 && a->mode <= Z502_SHUTTER_MODE_MAX) {
        if (ks_get_sd_status(a->key_state) == Z502_SHUTTER_SD_BAD_WAV) {
            return (fw_ui_language() == FW_LANG_ZH) ? "\xE6\x97\xA0\xE6\xB3\x95\xE6\x92\xAD\xE6\x94\xBE" : "Error";
        }
        if (ram && (a->mode - Z502_SHUTTER_SD_BASE) < ram->cat.count) {
            return (const char *)(unsigned long)ram->cat.short_names[a->mode - Z502_SHUTTER_SD_BASE];
        }
    }
    return (const char *)0;
}

__attribute__((used))
void z502_shutter_sound_sd2_pick(unsigned int idx) {
    unsigned int target = Z502_SHUTTER_SD_BASE + Z502_SHUTTER_SD_BANK1_MAX + idx;
    if (target <= Z502_SHUTTER_MODE_MAX) {
        shutter_select_mode_from_ui(target);
    }
}

/* ---- Independent Menu Row: "Electronic shutter volume" (Level 1..3) ---- */

__attribute__((used))
unsigned int z502_shutter_sound_vol_get(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    shutter_init_anchor_if_needed(a);
    return ks_get_vol(a->key_state) - Z502_SHUTTER_VOL_MIN; /* 0..2 -> Level 1..3 */
}

__attribute__((used))
void z502_shutter_sound_vol_pick(unsigned int idx) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    unsigned int vol = idx + Z502_SHUTTER_VOL_MIN;
    shutter_init_anchor_if_needed(a);
    if (vol < Z502_SHUTTER_VOL_MIN || vol > Z502_SHUTTER_VOL_MAX) {
        vol = Z502_SHUTTER_DEFAULT_VOL;
    }
    ks_set_vol(a, vol);
    persist_save_vol(vol);
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;
    if (ram && a->mode >= Z502_SHUTTER_SD_BASE) {
        unsigned int res;
        ram->ext.sd_busy = 1u;
        shutter_dmb();
        res = shutter_load_sd_slot(ram, a->mode - Z502_SHUTTER_SD_BASE);
        ks_set_sd_status(a, res);
        ram->ext.sd_busy = 0u;
        shutter_dmb();
    }
    if (a->mode != Z502_SHUTTER_MODE_STOCK) {
        a->key_state |= Z502_SHUTTER_KS_PREVIEW_BIT;
    }
    if (ram) ram->ext.persist_saves += 1u;
    shutter_dmb();
}

__attribute__((used))
void z502_shutter_sound_set_mode(unsigned int mode, int save_persist) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    shutter_init_anchor_if_needed(a);
    if (mode > Z502_SHUTTER_MODE_MAX) mode = Z502_SHUTTER_MODE_STOCK;
    if (save_persist) {
        shutter_select_mode_from_ui(mode);
    } else {
        a->mode = mode;
        shutter_dmb();
    }
    z502_shutter_sound_tick();
}

/* ---- 10 Hz CaptureService Periodic Tick (Zero SD polling in steady state!) ---- */

__attribute__((used))
void z502_shutter_sound_tick(void) {
    volatile z502_shutter_anchor_t *a = z502_shutter_anchor();
    volatile z502_shutter_ram_t *ram;
    unsigned int target;

    shutter_init_anchor_if_needed(a);
    ram = (a->ram_va != 0ul) ? (volatile z502_shutter_ram_t *)a->ram_va : (volatile z502_shutter_ram_t *)0;

    if (ram && ram->preview_hold_ticks != 0u) {
        ram->preview_hold_ticks -= 1u;
        shutter_dmb();
    }

    if (ram && ram->ext.sd_busy != 0u) {
        return;
    }

    shutter_poll_hotkey(a, ram);

    target = (a->mode <= Z502_SHUTTER_MODE_MAX) ? a->mode : Z502_SHUTTER_MODE_STOCK;

    if (target != Z502_SHUTTER_MODE_STOCK && !ram) {
        ram = shutter_ensure_ram(a);
        if (!ram) {
            shutter_publish_diag(a, (volatile const z502_shutter_ram_t *)0);
            return;
        }
    }

    if (target >= Z502_SHUTTER_SD_BASE) {
        unsigned int sd_st = ks_get_sd_status(a->key_state);

        if (sd_st == Z502_SHUTTER_SD_PENDING && ram->ext.sd_pcm_len == 0u) {
            if (ram->ext.boot_sd_tries < SH_BOOT_SD_MAX_TRIES) {
                if (ram->ext.boot_sd_wait > 0u) {
                    ram->ext.boot_sd_wait -= 1u;
                } else {
                    unsigned int res;
                    ram->ext.boot_sd_tries += 1u;
                    ram->ext.boot_sd_wait = SH_BOOT_SD_WAIT_TICKS;
                    ram->ext.sd_busy = 1u;
                    shutter_dmb();
                    shutter_scan_sd_catalog(ram);
                    res = shutter_load_sd_slot(ram, target - Z502_SHUTTER_SD_BASE);
                    ram->ext.sd_busy = 0u;
                    shutter_dmb();
                    if (res == Z502_SHUTTER_SD_OK || res == Z502_SHUTTER_SD_BAD_WAV ||
                        ram->ext.boot_sd_tries >= SH_BOOT_SD_MAX_TRIES) {
                        ks_set_sd_status(a, res);
                    }
                    sd_st = ks_get_sd_status(a->key_state);
                }
            }
        }

        if (sd_st == Z502_SHUTTER_SD_OK && ram->ext.sd_pcm_len > 0u) {
            unsigned int vol_now = ks_get_vol(a->key_state);
            if (a->applied_mode != target || ram->ext.applied_sd_gen != ram->ext.sd_pcm_gen ||
                ks_get_applied_vol(a->key_state) != vol_now) {
                if (ks_get_applied_vol(a->key_state) != vol_now &&
                    ram->ext.applied_sd_gen == ram->ext.sd_pcm_gen) {
                    unsigned int res;
                    ram->ext.sd_busy = 1u;
                    shutter_dmb();
                    res = shutter_load_sd_slot(ram, target - Z502_SHUTTER_SD_BASE);
                    ks_set_sd_status(a, res);
                    ram->ext.sd_busy = 0u;
                    shutter_dmb();
                    if (res != Z502_SHUTTER_SD_OK) {
                        shutter_publish_diag(a, ram);
                        return;
                    }
                }
                shutter_apply_sd_slots(a, ram);
                a->applied_mode = target;
                a->apply_count += 1u;
                ks_set_applied_vol(a, vol_now);
                ram->ext.verify_div = 0u;
                shutter_dmb();
            } else {
                unsigned int div = ram->ext.verify_div + 1u;
                if (div >= Z502_SHUTTER_VERIFY_DIV) {
                    ram->ext.verify_div = 0u;
                    if (shutter_needs_reapply(ram, target)) {
                        shutter_apply_sd_slots(a, ram);
                        a->apply_count += 1u;
                        ks_set_applied_vol(a, vol_now);
                        shutter_dmb();
                    } else {
                        shutter_sync_fw_controls(a, ram, 0u);
                    }
                } else {
                    ram->ext.verify_div = div;
                    shutter_sync_fw_controls(a, ram, 0u);
                }
            }
            shutter_maybe_play_preview(a, ram);
        } else if (a->applied_mode != Z502_SHUTTER_MODE_STOCK &&
                   (sd_st == Z502_SHUTTER_SD_BAD_WAV || sd_st == Z502_SHUTTER_SD_NOT_FOUND)) {
            shutter_restore_stock(ram);
            a->applied_mode = Z502_SHUTTER_MODE_STOCK;
            a->restore_count += 1u;
            a->key_state &= ~Z502_SHUTTER_KS_PREVIEW_BIT;
            shutter_dmb();
        }
        shutter_publish_diag(a, ram);
        return;
    }

    /* Built-in modes (Stock / Z8 A / Leica M) */
    if (target != a->applied_mode) {
        if (target == Z502_SHUTTER_MODE_STOCK) {
            if (ram) shutter_restore_stock(ram);
            a->applied_mode = Z502_SHUTTER_MODE_STOCK;
            a->restore_count += 1u;
            a->key_state &= ~Z502_SHUTTER_KS_PREVIEW_BIT;
        } else {
            shutter_apply_preset(a, ram, target);
            a->applied_mode = target;
            a->apply_count += 1u;
            ks_set_applied_vol(a, ks_get_vol(a->key_state));
        }
        if (ram) ram->ext.verify_div = 0u;
        shutter_dmb();
    } else if (target != Z502_SHUTTER_MODE_STOCK && ram) {
        unsigned int vol_now = ks_get_vol(a->key_state);
        if (ks_get_applied_vol(a->key_state) != vol_now) {
            shutter_apply_preset(a, ram, target);
            a->apply_count += 1u;
            ks_set_applied_vol(a, vol_now);
            ram->ext.verify_div = 0u;
            shutter_dmb();
        } else {
            unsigned int div = ram->ext.verify_div + 1u;
            if (div >= Z502_SHUTTER_VERIFY_DIV) {
                ram->ext.verify_div = 0u;
                if (shutter_needs_reapply(ram, target)) {
                    shutter_apply_preset(a, ram, target);
                    a->apply_count += 1u;
                    ks_set_applied_vol(a, vol_now);
                    shutter_dmb();
                } else {
                    shutter_sync_fw_controls(a, ram, 0u);
                }
            } else {
                ram->ext.verify_div = div;
                shutter_sync_fw_controls(a, ram, 0u);
            }
        }
    }

    if (ram) {
        shutter_maybe_play_preview(a, ram);
    }
    shutter_publish_diag(a, ram);
}
