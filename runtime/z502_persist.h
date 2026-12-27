#ifndef Z502_PERSIST_H
#define Z502_PERSIST_H

#include "fw_api.h"

/* ---------------------------------------------------------------------------
 * Stage-1 minimal SNOR persistence helper for settings item 0x0F0B.
 *
 * Word1 = RAM mirror of item 0x0F0B at FW_PERSIST_WORD1_CAND_VA
 * (0x0a03e6a1c4). Hardware-verified on Z50II C1.03 (persist_probe experiment):
 * the stock normal power-off flow saves and restores the FULL 32-bit cell, so
 * writing the RAM mirror is enough; an explicit flush call is NOT required for
 * persistence across a normal power cycle.
 *
 * Layout of the 32-bit word (same as z52-patch persist format, verified here):
 *   bits  0.. 7 : stock Nikon setting byte (preserved; never modified by us)
 *   bits  8..23 : 16-bit payload:
 *                   bits 13..15 = magic 0xA000 (101b)
 *                   bits  0..12 = 13-bit field payload
 *   bits 24..31 : CRC-8 (poly 0x07) over the 16-bit payload (2 bytes, LE order)
 *
 * Word1 field allocation (13 bits):
 *   bit  0      Z502_PERSIST_F_GATE_OFF       reserved: request gate pass-through.
 *   bit  1      Z502_PERSIST_BATT_MODE        battery HUD format (0=Percent %, default; 1=Voltage V)
 *   bits 2..3   Z502_PERSIST_SHUTTER_MODE     shutter_sound mode low 2 bits (0..3)
 *   bit  4      Z502_PERSIST_SHUTTER_CFG      1 once user explicitly selected a mode (0 -> default Stock)
 *   bits 5..7   Z502_PERSIST_SHUTTER_HI       shutter_sound mode high 3 bits (5-bit mode 0..31: 3..16=14 SD WAVs)
 *   bits 8..10  Z502_PERSIST_SHUTTER_VOL      electronic shutter volume (0=default 2, 1..3=Level 1..3)
 *   bit  11     Z502_PERSIST_HIGH_SPEED_RAW       C15/C30 High-Speed RAW enable (0=OFF, 1=ON)
 *   bit  12     Z502_PERSIST_HIGH_SPEED_RAW_CFG       1 once user explicitly toggled High-Speed RAW (0 -> default OFF)
 *
 * Word2 = RAM mirror of item 0x0F20 at FW_PERSIST_WORD2_CAND_VA
 * (0x0a03e6a218, identical type=0 len=1 1-byte-in-u32 cell in 0x43eb5938).
 * Same magic (0xA000) + CRC-8 (poly 0x07) layout, providing 13 additional bits:
 *   bits 0..1   Z502_PERSIST_W2_HIGH_SPEED_RAW_BURST  High-Speed RAW burst tier (0=Stock, 1=2x, 2=Max)
 *   bits 2..4   Z502_PERSIST_W2_AI_BIRD       Legacy Bird AF model (1=V4, 2=V3, 3=V2, 4=V3 Cal);
 *                                             migrated once into Word4 AI_BIRD_ID and cleared
 *   bits 5..7   Z502_PERSIST_W2_AI_OTHER      Other AF models preset (0=Stock, 1=All, 2=Animal,
 *                                             3=Airplane, 4=People+Vehicle)
 *   bits 8..10  Z502_PERSIST_W2_VIDEO_ORIENT  Video recording orientation (0=Off, 1=Auto,
 *                                             2=90 CW, 3=270 CCW, 4=180)
 *   bits 11..12 Z502_PERSIST_W2_GYRO_GCSV     Gyroflow 200 Hz IMU mode (0=Off, 1=Embed .MOV,
 *                                             2=Sidecar .gcsv, 3=Both)
 *
 * Word3 = RAM mirror of item 0x0F2C at FW_PERSIST_WORD3_CAND_VA
 * (0x0a03e6a248, identical type=0 len=1 1-byte-in-u32 cell in 0x43eb5a60).
 * Same magic (0xA000) + CRC-8 (poly 0x07) layout, providing 13 additional bits:
 *   bits 0..2   Z502_PERSIST_W3_VIDEO_BITRATE Video encoder bitrate scale (0=Stock 1.0x,
 *                                             1=0.5x, 2=0.75x, 3=1.25x, 4=1.5x, 5=2.0x)
 *   bits 3..5   Z502_PERSIST_W3_FACE_PRIO     Multi-face priority AF (0=Off, 1=Left, 2=Right, 3=Largest)
 *   bits 6..8   Z502_PERSIST_W3_FRAME_GUIDE   Live View frame guides (0=Off, 1=9:16, 2=2.39:1,
 *                                             3=2.35:1, 4=1:1, 5=4:5)
 *   bits 9..10  Z502_PERSIST_W3_LENS_HUD      Lens Focal/Focus Distance HUD (0=Off, 1=Focal,
 *                                             2=Dist, 3=Focal+Dist)
 *   bits 11..12 Z502_PERSIST_W3_PHOTO_CROP    Still-photo custom image area (0=Stock,
 *                                             1=XPan 65:24, 2=2.39:1, 3=4:5 Portrait)
 *
 * Word4 = RAM mirror of item 0x0F4B at FW_PERSIST_WORD4_CAND_VA
 * (0x0a03e6a3d4, type=0 len=1 1-byte-in-u32 cell in 0x43eb5d40).
 * Same magic + CRC-8 layout:
 *   bit  0      Z502_PERSIST_W4_FORCE_ES       Force electronic shutter (0=Off default, 1=On)
 *   bits 1..2   Z502_PERSIST_W4_SAVE_ES_MODE   Saved stock 0x0600058B while force is active
 *   bits 3..4   Z502_PERSIST_W4_SAVE_D6_TYPE   Saved stock 0x06001526 while force is active
 *   bit  5      Z502_PERSIST_W4_FORCE_ES_SAVED 1 once stock d6 values have been saved
 *   bits 6..12  Z502_PERSIST_W4_AI_BIRD_ID    Bird model registry id (0=Stock, 1..8)
 * ------------------------------------------------------------------------- */
#define Z502_PERSIST_WORD1_VA             FW_PERSIST_WORD1_CAND_VA /* 0x0a03e6a1c4 */
#define Z502_PERSIST_WORD2_VA             FW_PERSIST_WORD2_CAND_VA /* 0x0a03e6a218 */
#define Z502_PERSIST_WORD3_VA             FW_PERSIST_WORD3_CAND_VA /* 0x0a03e6a248 */
#define Z502_PERSIST_WORD4_VA             FW_PERSIST_WORD4_CAND_VA /* 0x0a03e6a3d4 */
#define Z502_PERSIST_MAGIC_MASK           0xE000u
#define Z502_PERSIST_MAGIC_VAL            0xA000u
#define Z502_PERSIST_F_GATE_OFF_SHIFT     0u
#define Z502_PERSIST_F_GATE_OFF_MASK      0x1u
#define Z502_PERSIST_BATT_MODE_SHIFT      1u
#define Z502_PERSIST_BATT_MODE_MASK       0x1u
#define Z502_PERSIST_SHUTTER_SHIFT        2u
#define Z502_PERSIST_SHUTTER_MASK         0x3u
#define Z502_PERSIST_SHUTTER_CFG_SHIFT    4u
#define Z502_PERSIST_SHUTTER_CFG_MASK     0x1u
#define Z502_PERSIST_SHUTTER_HI_SHIFT     5u
#define Z502_PERSIST_SHUTTER_HI_MASK      0x7u
#define Z502_PERSIST_SHUTTER_VOL_SHIFT    8u
#define Z502_PERSIST_SHUTTER_VOL_MASK     0x7u
#define Z502_PERSIST_HIGH_SPEED_RAW_SHIFT     11u
#define Z502_PERSIST_HIGH_SPEED_RAW_MASK      0x1u
#define Z502_PERSIST_HIGH_SPEED_RAW_CFG_SHIFT     12u
#define Z502_PERSIST_HIGH_SPEED_RAW_CFG_MASK      0x1u

/* Word2 (item 0x0F20) bit fields */
#define Z502_PERSIST_W2_HIGH_SPEED_RAW_BURST_SHIFT 0u
#define Z502_PERSIST_W2_HIGH_SPEED_RAW_BURST_MASK  0x3u
#define Z502_PERSIST_W2_AI_BIRD_SHIFT      2u
#define Z502_PERSIST_W2_AI_BIRD_MASK       0x7u
#define Z502_PERSIST_W2_AI_OTHER_SHIFT     5u
#define Z502_PERSIST_W2_AI_OTHER_MASK      0x7u
#define Z502_PERSIST_W2_VIDEO_ORIENT_SHIFT 8u
#define Z502_PERSIST_W2_VIDEO_ORIENT_MASK  0x7u
#define Z502_PERSIST_W2_GYRO_GCSV_SHIFT    11u
#define Z502_PERSIST_W2_GYRO_GCSV_MASK     0x3u

/* Word3 (item 0x0F2C) bit fields */
#define Z502_PERSIST_W3_VIDEO_BITRATE_SHIFT 0u
#define Z502_PERSIST_W3_VIDEO_BITRATE_MASK  0x7u
#define Z502_PERSIST_W3_FACE_PRIO_SHIFT     3u
#define Z502_PERSIST_W3_FACE_PRIO_MASK      0x7u
#define Z502_PERSIST_W3_FRAME_GUIDE_SHIFT   6u
#define Z502_PERSIST_W3_FRAME_GUIDE_MASK    0x7u
#define Z502_PERSIST_W3_LENS_HUD_SHIFT      9u
#define Z502_PERSIST_W3_LENS_HUD_MASK       0x3u
#define Z502_PERSIST_W3_PHOTO_CROP_SHIFT    11u
#define Z502_PERSIST_W3_PHOTO_CROP_MASK     0x3u

/* Word4 (item 0x0F4B) bit fields. Payload bits 13..15 remain magic 0xA000. */
#define Z502_PERSIST_W4_FORCE_ES_SHIFT      0u
#define Z502_PERSIST_W4_FORCE_ES_MASK       0x1u
#define Z502_PERSIST_W4_SAVE_ES_MODE_SHIFT  1u
#define Z502_PERSIST_W4_SAVE_ES_MODE_MASK   0x3u
#define Z502_PERSIST_W4_SAVE_D6_TYPE_SHIFT  3u
#define Z502_PERSIST_W4_SAVE_D6_TYPE_MASK   0x3u
#define Z502_PERSIST_W4_FORCE_ES_SAVED_SHIFT 5u
#define Z502_PERSIST_W4_FORCE_ES_SAVED_MASK  0x1u
#define Z502_PERSIST_W4_AI_BIRD_ID_SHIFT     6u
#define Z502_PERSIST_W4_AI_BIRD_ID_MASK      0x7Fu

_Static_assert(Z502_PERSIST_W4_FORCE_ES_SAVED_SHIFT + 1u == Z502_PERSIST_W4_AI_BIRD_ID_SHIFT,
               "Word4 layout: force_es fields must end before AI bird id");
_Static_assert(Z502_PERSIST_W4_AI_BIRD_ID_SHIFT + 7u == 13u,
               "Word4 layout: AI bird id must fit payload bits 0..12");
_Static_assert(Z502_PERSIST_W4_AI_BIRD_ID_MASK == ((1u << 7u) - 1u),
               "Word4 layout: AI bird id mask width");

unsigned int z502_persist_crc8_16(unsigned int payload);
int          z502_persist_decode_word(unsigned int word, unsigned short *out_payload);
unsigned int z502_persist_encode_word(unsigned int old_word, unsigned short payload);
int          z502_persist_read_word1(unsigned short *out_payload);
unsigned int z502_persist_get_field(unsigned int shift, unsigned int mask, unsigned int default_val);
void         z502_persist_set_field(unsigned int shift, unsigned int mask, unsigned int val);
int          z502_persist_read_word2(unsigned short *out_payload);
unsigned int z502_persist_get_field_w2(unsigned int shift, unsigned int mask, unsigned int default_val);
void         z502_persist_set_field_w2(unsigned int shift, unsigned int mask, unsigned int val);
int          z502_persist_read_word3(unsigned short *out_payload);
unsigned int z502_persist_get_field_w3(unsigned int shift, unsigned int mask, unsigned int default_val);
void         z502_persist_set_field_w3(unsigned int shift, unsigned int mask, unsigned int val);
int          z502_persist_read_word4(unsigned short *out_payload);
unsigned int z502_persist_get_field_w4(unsigned int shift, unsigned int mask, unsigned int default_val);
void         z502_persist_set_field_w4(unsigned int shift, unsigned int mask, unsigned int val);

#endif /* Z502_PERSIST_H */
