#ifndef Z502_FEAT_SHUTTER_SOUND_H
#define Z502_FEAT_SHUTTER_SOUND_H

#include "fw_api.h"
#include "z502_gate.h"

#define Z502_SHUTTER_MAGIC          0x5A353053u /* "Z50S" */
#define Z502_SHUTTER_VERSION        4u

/* Stock (0) + up to 8 user-supplied named SD card WAVs (1..8) on a single 9-option menu page.
 * All built-in PCM presets removed so users supply their own WAVs in A:\CUSTOM_SOUND\ (or A:\). */
#define Z502_SHUTTER_MODE_STOCK     0u
#define Z502_SHUTTER_BUILTIN_COUNT  1u
#define Z502_SHUTTER_SD_BASE        1u
#define Z502_SHUTTER_SD_MAX_SLOTS   8u  /* modes 1..8 shown in single "Shutter Sound" page */
#define Z502_SHUTTER_MODE_MAX       (Z502_SHUTTER_SD_BASE + Z502_SHUTTER_SD_MAX_SLOTS - 1u) /* 8 */
#define Z502_SHUTTER_MODE_DEFAULT   Z502_SHUTTER_MODE_STOCK

/* User-configurable shutter volume (1..5; default 5 = max gain for small body speaker) */
#define Z502_SHUTTER_VOL_MIN        1u
#define Z502_SHUTTER_VOL_MAX        5u
#define Z502_SHUTTER_DEFAULT_VOL    5u

#define Z502_SHUTTER_PCM_BUF_BYTES  196608u /* 192 KiB (1024 * 192 B = 1.024 s @ 48 kHz stereo) */
#define Z502_SHUTTER_IO_BUF_BYTES   8192u   /* 8 KiB 64B-aligned DMA read buffer */
#define Z502_SHUTTER_SD_MIN_BYTES   64u
#define Z502_SHUTTER_DMA_ALIGN      192u    /* Audio Manager 1 ms (48 stereo frames) alignment */

/* 10 Hz CaptureService periodic tick -> verify every 5 ticks (0.5 s) */
#define Z502_SHUTTER_VERIFY_DIV     5u

/* Hotkey cycle: hold AE-L/AF-L (SW0 bit13) + REC (SW1 bit13) without half-press (SW0 bit31) */
#define Z502_KEY_SW0_AEL_MASK       0x00002000u
#define Z502_KEY_SW0_HALF_MASK      0x80000000u
#define Z502_KEY_SW1_REC_MASK       0x00002000u
#define Z502_SHUTTER_HOLD_TICKS     4u

/* SD WAV status (stored in anchor->key_state[19:16]) & volume (anchor->key_state[23:20]) */
#define Z502_SHUTTER_SD_IDLE        0u
#define Z502_SHUTTER_SD_PENDING     1u
#define Z502_SHUTTER_SD_OK          2u
#define Z502_SHUTTER_SD_NOT_FOUND   3u
#define Z502_SHUTTER_SD_BAD_WAV     4u

#define Z502_SHUTTER_KS_SD_SHIFT    16u
#define Z502_SHUTTER_KS_SD_MASK     0xFu
#define Z502_SHUTTER_KS_VOL_SHIFT   20u
#define Z502_SHUTTER_KS_VOL_MASK    0xFu
#define Z502_SHUTTER_KS_PREVIEW_BIT (1u << 24u)

/* Error codes (recorded in anchor->error and gate->aux0[31:24]) */
#define Z502_SHUTTER_ERR_NONE       0u
#define Z502_SHUTTER_ERR_ALLOC      1u
#define Z502_SHUTTER_ERR_RANGE      2u

#define Z502_SHUTTER_RAW_NAME_MAX   64u
#define Z502_SHUTTER_DISP_NAME_MAX  32u
#define Z502_SHUTTER_SHORT_NAME_MAX 12u

/* Verified Z50II C1.03 dynamic audio slot descriptor (stride 0x10 at 0x0A03A20360) */
typedef struct z502_shutter_slot_desc {
    unsigned long ptr;      /* +0x00: PCM buffer VA (DRAM) */
    unsigned int  byte_len; /* +0x08: PCM buffer byte length */
    unsigned int  reserved; /* +0x0C: stock flags/padding */
} z502_shutter_slot_desc_t;

_Static_assert(sizeof(z502_shutter_slot_desc_t) == 16u, "slot descriptor must be 16 bytes");

/* Fixed 40-byte anchor in TEXT_INIT spare slot 0xC1 (0x0A0340BF60, 8B aligned).
 * Cleared on cold boot and warm resume by z502_gate_boot_clear(). */
typedef struct z502_shutter_anchor {
    unsigned int  magic;          /* +0x00: Z502_SHUTTER_MAGIC */
    unsigned int  version;        /* +0x04: Z502_SHUTTER_VERSION */
    unsigned long ram_va;         /* +0x08: 64B-aligned z502_shutter_ram_t* (allocated once) */
    unsigned int  mode;           /* +0x10: requested mode (0=Stock, 1..8=SD WAV) */
    unsigned int  applied_mode;   /* +0x14: currently applied mode (0..8) */
    unsigned int  apply_count;    /* +0x18: number of custom PCM applies */
    unsigned int  restore_count;  /* +0x1C: number of restores to stock */
    unsigned int  key_state;      /* +0x20: [7:0] hold, [8] latch, [19:16] sd_st, [23:20] vol, [24] preview */
    unsigned int  error;          /* +0x24: 0=none, 1=alloc fail, 2=bad range */
} z502_shutter_anchor_t;

_Static_assert(sizeof(z502_shutter_anchor_t) == FW_SHUTTER_ANCHOR_SIZE,
               "shutter anchor size must match FW_SHUTTER_ANCHOR_SIZE");
_Static_assert((FW_SHUTTER_ANCHOR_VA & 7u) == 0u,
               "shutter anchor must be 8-byte aligned");

/* Saved stock shutter-sound controls (16 B) */
typedef struct z502_shutter_saved_ctrl {
    unsigned int shutter_en;   /* +0x00: saved setting 0x220A (0x0A03E7CD88) */
    unsigned int shutter_type; /* +0x04: saved setting 0x02001BBA (0x0A03E70D28) */
    unsigned int shutter_vol;  /* +0x08: saved volume (0x0A03A20254) */
    unsigned int valid;        /* +0x0C: 1 once saved */
} z502_shutter_saved_ctrl_t;

/* Extended runtime status kept inside the 64B-aligned WB DRAM block (64 B) */
typedef struct z502_shutter_ext {
    unsigned int active_pcm_crc32; /* +0x00 */
    unsigned int slots_backed_up;  /* +0x04 */
    unsigned int slots_redirected; /* +0x08 */
    unsigned int verify_div;       /* +0x0C */
    unsigned int persist_loaded;   /* +0x10 */
    unsigned int persist_saves;    /* +0x14 */
    unsigned int active_pcm_len;   /* +0x18 */
    unsigned int sd_pcm_len;       /* +0x1C */
    unsigned int sd_pcm_gen;       /* +0x20 */
    unsigned int applied_sd_gen;   /* +0x24 */
    unsigned int sd_busy;          /* +0x28 */
    unsigned int boot_sd_tries;    /* +0x2C */
    unsigned int boot_sd_wait;     /* +0x30 */
    unsigned int sd_loads;         /* +0x34 */
    unsigned int preview_plays;    /* +0x38: count of live menu preview plays */
    unsigned int sd_sample_rate;   /* +0x3C */
} z502_shutter_ext_t;

/* Scanned SD card WAV filename catalog for up to 8 files (padded to 64B = 896 B = 0x380) */
typedef struct z502_shutter_sd_cat {
    unsigned int  count;                                                       /* 0..8 */
    unsigned int  use_root;                                                    /* 0=A:\CUSTOM_SOUND\, 1=A:\ */
    unsigned int  scanned;                                                     /* 1 once scanned */
    unsigned int  pad0;
    char          raw_names[Z502_SHUTTER_SD_MAX_SLOTS][Z502_SHUTTER_RAW_NAME_MAX];     /* 512 B */
    char          disp_names[Z502_SHUTTER_SD_MAX_SLOTS][Z502_SHUTTER_DISP_NAME_MAX];   /* 256 B */
    char          short_names[Z502_SHUTTER_SD_MAX_SLOTS][Z502_SHUTTER_SHORT_NAME_MAX]; /* 96 B */
    unsigned char pad1[16];                                                    /* pad to 896 B */
} z502_shutter_sd_cat_t;

/* Complete 64B-aligned WB DRAM block (~205 KiB), allocated on first SD WAV use */
typedef struct z502_shutter_ram {
    z502_shutter_ext_t        ext;                                 /* +0x0000..+0x003F (64 B) */
    z502_shutter_slot_desc_t  orig_slots[FW_SND_SLOT_COUNT];       /* +0x0040..+0x00BF (128 B) */
    z502_shutter_saved_ctrl_t saved_ctrl;                          /* +0x00C0..+0x00CF (16 B) */
    unsigned char             pad_ctrl[48];                        /* +0x00D0..+0x00FF */
    z502_shutter_sd_cat_t     cat;                                 /* +0x0100..+0x047F (896 B) */
    unsigned char             io_buf[Z502_SHUTTER_IO_BUF_BYTES];   /* +0x0480..+0x247F (8 KiB, 64B aligned) */
    unsigned char             custom_pcm[Z502_SHUTTER_PCM_BUF_BYTES]; /* +0x2480..+0x3247F (192 KiB, 64B aligned) */
} z502_shutter_ram_t;

_Static_assert(sizeof(z502_shutter_ext_t) == 64u, "ext size");
_Static_assert(sizeof(z502_shutter_sd_cat_t) == 896u, "sd_cat size");
_Static_assert((__builtin_offsetof(z502_shutter_ram_t, io_buf) & 63u) == 0u,
               "io_buf must be 64-byte aligned for DMA");
_Static_assert((__builtin_offsetof(z502_shutter_ram_t, custom_pcm) & 63u) == 0u,
               "custom_pcm must be 64-byte aligned for Audio Manager DMA");
_Static_assert(__builtin_offsetof(z502_shutter_ram_t, custom_pcm) == 0x2480u,
               "custom_pcm offset check");

static inline volatile z502_shutter_anchor_t *z502_shutter_anchor(void) {
    return (volatile z502_shutter_anchor_t *)(unsigned long)FW_SHUTTER_ANCHOR_VA;
}

void         z502_shutter_sound_tick(void);
void         z502_shutter_sound_set_mode(unsigned int mode, int save_persist);

/* Single Menu Row: "Shutter Sound" (Stock + up to 8 user SD WAVs) */
unsigned int z502_shutter_sound_menu_get(void);
void         z502_shutter_sound_menu_open(void);
unsigned int z502_shutter_sound_menu_count(void);
const char  *z502_shutter_sound_menu_option_label(unsigned int idx);
const char  *z502_shutter_sound_menu_short(unsigned int idx);
void         z502_shutter_sound_menu_pick(unsigned int idx);

/* Independent volume row: "Shutter Volume" (Level 1..5, persisted in 0x0F0B) */
unsigned int z502_shutter_sound_vol_get(void);
void         z502_shutter_sound_vol_pick(unsigned int idx);

#endif /* Z502_FEAT_SHUTTER_SOUND_H */
