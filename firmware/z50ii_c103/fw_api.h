/* Nikon Z50II C1.03 target constants shared by camera-side C code.
 * Keep in sync with symbols.py (tests check). */
#ifndef Z502_FW_API_H
#define Z502_FW_API_H

#ifndef Z502_FW_BASE_VA
#define Z502_FW_BASE_VA 0x40160000ULL
#endif

/* ---- Verified RAM data ---- */
#define FW_GATE_STATE_VA          0x0A0340BF28ULL /* candidate TEXT_INIT spare slot 0xC0 */
#define FW_GATE_STATE_SIZE        51u
#define FW_GATE_MAGIC             0x5A353032u     /* "Z502" state-block magic */
#define FW_GATE_ABI_VERSION       3u              /* stage-1 ABI contract version */
#define FW_GATE_STRUCT_SIZE       48u             /* sizeof(z502_gate_state_t) */
#define FW_BOOT_CLEAR_BYTES       204u            /* slots 0xC0..0xC3 wiped at boot/warm resume */

#define FW_KEYS_STATE_VA          0x0A0334166CULL

#define FW_SND_SLOT_BASE_VA       0x0A03A20360ULL /* 8 dynamic slots, 16 B stride */
#define FW_SND_SLOT_COUNT         8u
#define FW_SND_SLOT7_PTR_VA       0x0A03A203C0ULL
#define FW_SND_SLOT7_LEN_VA       0x0A03A203C8ULL
#define FW_SND_SLOT6_PTR_VA       0x0A03A203D0ULL
#define FW_SND_SLOT6_LEN_VA       0x0A03A203D8ULL
#define FW_SND_BEEP_VOL_VA        0x0A03A20250ULL /* u32 beep volume (0=OFF, 1..3; 0x40e2dc40) */
#define FW_SND_SHUTTER_VOL_VA     0x0A03A20254ULL /* u32 shutter volume (0=OFF, 1..5; 0x40e2dc58) */

#define FW_SHUTTER_ANCHOR_VA      0x0A0340BF60ULL /* 8B-aligned anchor inside spare slot 0xC1 */
#define FW_SHUTTER_ANCHOR_SIZE    40u

#define FW_MENU_FONT_REC_VA       0x0A0340BF98ULL /* 16B font rec in slot 0xC2 ((va - FONT_CACHE_VA) % 16 == 0) */
#define FW_MENU_STATE_VA          0x0A0340BFA8ULL /* 48B z502_menu_state_t in slots 0xC2+0xC3 */
#define FW_MENU_STATE_SIZE        48u

#define FW_HIGH_SPEED_RAW_STATE_VA    0x0A0340BFD8ULL /* 24B z502_high_speed_raw_state_t in spare slot 0xC3 */
#define FW_HIGH_SPEED_RAW_STATE_SIZE  24u
#define FW_HSFC_MODE_VA           0x0A03CE7A48ULL /* u32 HSFC+ mode (6=C15, 3=C30, 5=C60/4=C120 firmware leftovers) */
#define FW_DRIVE_CATEGORY_VA      0x0A03CE79FCULL /* u32 release-mode category (0=single, 1=continuous incl. C15/C30, 4=self-timer) */
#define FW_DRIVE_CATEGORY_CONTINUOUS 1u           /* FW_DRIVE_CATEGORY_VA value for continuous release modes */

#define FW_BATT_MV_VA             0x0A03CAF3ECULL /* u32 live battery voltage (mV) */
#define FW_LV_INFO_BASE_VA        0x0A03413BB8ULL /* Live View shooting info (+0x58 focal, +0x316/0x318 alt focal, +0x320 focus dist mm, +0x3C1 inf) */
#define FW_HUD_BG_THEME_VA        0x0A034145D9ULL /* u8 display mode/theme (0=LCD, 1=EVF, 2=Info light) */
#define FW_HUD_WARM_MODE_VA       0x0A03413D3BULL /* u8 warm/night display mode (1=warm) */
#define FW_HUD_VIEW_TABLE_VA      0x429AE658ULL   /* u64 HUD view entries; entry+8 -> items (stride 0x50) */
#define FW_BATT_STATE_TEXT_SLOT   0x12Au          /* TEXT_INIT slot 298 (51B buf for smoothing state) */
#define FW_BATT_HUD_TEXT_SLOT     0x12Bu          /* TEXT_INIT slot 299 (HUD battery text slot) */
#define FW_FWVER_BADGE_TEXT_SLOT  294u            /* TEXT_INIT slot 294 (0x2EB [CF] badge; zero menu overlap) */
#define FW_FWVER_TEXT_SLOT        295u            /* TEXT_INIT slot 295 (0x2EB status + Shutter Count) */

/* ---- Hidden InvenSense ICM-42605 6-axis IMU & Gyroflow .gcsv logger ---- */
#define FW_IMU_I2C_HANDLE_VA      0x0A02F5FD70ULL /* u32 I2C bus handle for onboard IMU */
#define FW_IMU_IS_ICM_VA          0x0A02F5FD74ULL /* u8 == 1 when onboard IMU is ICM-42605 */
#define FW_GYRO_ANCHOR_TEXT_SLOT  0x128u          /* TEXT_INIT slot 296 (51B buf for gyro anchor) */

/* ---- Multi-Face Priority AF & Live CV Frame Probe ---- */
#define FW_FACE_PRIO_ANCHOR_SLOT  0x129u          /* TEXT_INIT slot 297 (51B buf for face_priority anchor) */
#define FW_CV_SVC_STATE_VA        0x0A03CF34F0ULL /* CvAlgorithmService singleton */
#define FW_CV_SELECTION_LIST_VA   0x0A03CF3EA0ULL /* 0x0A03CF34F0 + 0x9B0 (0xB84 B) */
#define FW_SUBJECT_DB_PTR_VA      0x0A03CF5258ULL /* SubjectDb** */
#define FW_SS_STATE_VA            0x0A049CC430ULL /* SubjectSelectService singleton */
#define FW_SS_COORD_BOUNDS_VA     0x0A049D7E80ULL /* u16[2] live (coord_w, coord_h) @ 0x410D06E4 */

#define FW_PROP_SHUTTER_EN_VA     0x0A03E7CD88ULL /* setting 0x220A */
#define FW_PROP_SHUTTER_TYPE_VA   0x0A03E70D28ULL /* setting 0x02001BBA */
#define FW_PROP_SILENT_VA         0x0A03E70D08ULL /* setting 0x06001BB2 */
#define FW_PROP_D6_SHUTTER_VA     0x0A03E6B368ULL /* setting 0x06001526 d6 shutter type */
#define FW_PROP_ES_MODE_VA        0x0A03E6506CULL /* setting 0x0600058B electronic shutter mode */
#define FW_PROP_DRIVE_GROUP_VA    0x0A03E64E48ULL /* setting 0x06000502 live release-mode group; 3=C15/C30 */
#define FW_DRIVE_GROUP_C15C30     3u              /* 0x06000502 value for C15/C30 electronic burst */
#define FW_PROP_SOUND_FLAGS_VA    0x0A03E7D18CULL /* setting 0x2505 */
#define FW_PROP_06001B63_VA       0x0A03E70780ULL

#define FW_PERSIST_WORD1_CAND_VA  0x0A03E6A1C4ULL /* item 0x0F0B (1 B in u32 cell) */
#define FW_PERSIST_WORD2_CAND_VA  0x0A03E6A218ULL /* item 0x0F20 (1 B in u32 cell) */
#define FW_PERSIST_WORD3_CAND_VA  0x0A03E6A248ULL /* item 0x0F2C (1 B in u32 cell) */
#define FW_PERSIST_WORD4_CAND_VA  0x0A03E6A3D4ULL /* item 0x0F4B (1 B in u32 cell) */

/* ---- EXPEED 7 IPU subject-detection model pool (PCNNP), byte-verified C1.03 ---- */
#define FW_AI_MODELS_STATE_VA     0x0A0340BFF0ULL /* u32 sync word: last 4 B of slot 0xC3 (boot-cleared) */
#define FW_AI_MODELS_STATE_SIZE   4u
#define FW_IPU_POOL_BASE_PTR_VA   0x0A02F9B8B8ULL /* u64 pool base (set by 0x40c9ac88; stock 0x0a00200000) */
#define FW_IPU_DESC_PTR_VA        0x0A02F9B938ULL /* u64 desc = pool + 0x7E0000 (getter 0x40c9b870) */
#define FW_IPU_LOAD_CNT_VA        0x0A02F9B940ULL /* u32 models loaded (loader 0x40c9ae5c caps at 15) */
#define FW_IPU_MTX_SVC_VA         0x0A02F98B88ULL /* u32 handle of "MTX_IPUSVC" (created 0x40c99aa8) */
#define FW_IPU_POOL_BYTES         0x0134C000u     /* desc+0x98 layout_end = 0xAEC000 + 0x860000 (0x40c9b4cc) */
#define FW_IPU_POOL_LO            0x0A00000000ULL
#define FW_IPU_POOL_HI            0x0A20000000ULL
#define FW_IPU_MIN_LOAD_COUNT     15u

/* ---- Verified firmware functions ---- */
#define FW_FN_HEAP_ALLOC          0x40D31130ULL /* w0=bytes, w1=pool */
#define FW_FN_HEAP_FREE           0x40D31170ULL
#define FW_FN_DCACHE_CIVAC        0x40D3070CULL
#define FW_FN_DCACHE_CLEAN        0x40D306F0ULL /* (va, len): used by stock IPU loader after model copy */
#define FW_FN_OS_MTX_UNLOCK       0x40D31388ULL /* (u32 *handle) */
#define FW_FN_OS_MTX_LOCK         0x40D3139CULL /* (u32 *handle) -> 1 on success (blocking) */
#define FW_FN_OS_MTX_TIMEDLOCK    0x40D313C0ULL /* (u32 *handle, int tmo) -> 1 on success; tmo 0 = poll */
#define FW_FN_OS_SLEEP_MS         0x40D32374ULL /* (u32 ms) */
#define FW_FN_MUX_MEMCPY          0x40CE61F8ULL /* MP4/MOV muxer memcpy(dst, src, len) */
#define FW_FN_POSTURE_GET_VEC     0x40C8BFA0ULL /* void (u32 vec[3]): live gravity/posture vector */
#define FW_FN_POSTURE_GET_ID      0x40C8BC4CULL /* u32 (void): live camera posture id */
#define FW_FN_POSTURE_TO_ORIENT   0x40E9C0C4ULL /* u32 (u32 id, const u32 vec[3]) -> 0=0°,1=270°,2=90° */
#define FW_FN_FILE_OPEN           0x402E2C60ULL
#define FW_FN_FILE_DISPATCH       0x402E2AA0ULL /* internal FS request dispatcher */
#define FW_FN_FILE_READ           0x402E2D60ULL
#define FW_FN_FILE_WRITE          0x402E2DCCULL /* int (fd, src, bytes, *actual) */
#define FW_FN_FILE_SEEK64         0x402E2EA8ULL /* int (fd, off64, whence, *pos64) -> 1 on OK */
#define FW_FN_FILE_CREAT          0x402E2F18ULL /* int (path, attr=0x20) -> fd */
#define FW_FN_FILE_UNLINK         0x402E2FBCULL /* int (path) */
#define FW_FN_FILE_CLOSE          0x402E2CC0ULL
#define FW_FN_FILE_SIZE           0x402E2E38ULL
#define FW_FN_I2C_LOCK            0x40CA7978ULL /* int (uint32_t handle) -> 0 on OK */
#define FW_FN_I2C_UNLOCK          0x40CA7A60ULL /* int (uint32_t handle) -> 0 on OK */
#define FW_FN_I2C_XFER            0x40CA7B38ULL /* int (uint32_t handle, void *req32) -> 0 on OK */
#define FW_FN_IMU_STOCK_READ      0x40C8C450ULL /* stock periodic IMU accel poll */
#define FW_FN_IMU_WRITE_REG       0x40C8E158ULL /* int (reg, data, len) -> 1 on OK */
#define FW_FN_VIDEO_TKHD_WRITER   0x40CF14ECULL /* Track-1 video tkhd writer at movie stop */
#define FW_FN_VPU_CHECK_ENC_PARAM 0x40C414B8ULL /* Wave5 CheckEncOpenParam(EncOpenParam *pop) */
#define FW_FN_PA_TO_VA            0x41151468ULL /* void *(uint64_t pa) -> EL1 VA */
#define FW_FN_CV_FRAME_INVAL      0x40FB8CE0ULL /* void (void *cv_in) */
#define FW_FN_CV_GET_SUBJECT_DB   0x40FBAE04ULL /* void *(void) -> SubjectDb* */
#define FW_FN_CV_COMMIT_SELECTION 0x40FC666CULL /* void (void *commit_ctx) */
#define FW_FN_SS_GET_GROUP        0x410C7CC0ULL /* void *(void *db, int32_t gid) */
#define FW_FN_SS_MANUAL_SWITCH    0x410CFED4ULL /* int32_t (db, dir, int32_t *out_gid, a3, a4) */
#define FW_FN_STILL_WRITER_MODE   0x40881834ULL /* uint32_t (void): called inside A2_STOCK_FILL */
#define FW_FN_DIR_OPEN            0x402E5F4CULL /* uint32_t (path, int32_t *fd) -> 0 */
#define FW_FN_DIR_NEXT            0x402E5FFCULL /* uint32_t (fd, entry_0x220) -> 0 | 0x80000030 */
#define FW_FN_DIR_CLOSE           0x402E604CULL /* uint32_t (fd) -> 0 */
#define FW_FN_SETTINGS_GET        0x40FE3B40ULL
#define FW_FN_SETTINGS_SET_BLOB   0x40FE3C1CULL
#define FW_FN_SOUND_PLAY_API      0x40E2CC14ULL
#define FW_FN_SHUTTER_PCM_PLAY    0x40E2C590ULL /* uint32_t (sound_id, flags, cb): msg 0x04100030 -> dynamic PCM slot */
#define FW_FN_SHUTTER_SUBMIT      0x40FA5F04ULL
#define FW_FN_KEY_SCAN_HANDLER        0x40D29800ULL
#define FW_FN_KEY_STATE_COMPARE       0x40D29428ULL
#define FW_FN_CAPTURE_PERIODIC_HANDLER 0x40F871D0ULL /* CaptureService 100 ms (10 Hz) task handler */
#define FW_FN_CAPTURE_PERIODIC_CALLEE  0x40FAB900ULL /* void(100ms), unique caller 0x40f871e0 */
#define FW_FN_BATT_TEMP_SET           0x40C8F558ULL /* z52 fw_set_batt_temp equivalent */
#define FW_FN_CYCLIC_REGISTER         0x40D6995CULL /* DEPRECATED: stock owns all 7 slots; DO NOT USE */
#define FW_FN_CYCLIC_HANDLER          0x40D69A7CULL /* DEPRECATED: CyclicTimer (id 70) handler */

#define FW_CYCLIC_TABLE_VA        0x0A0357A420ULL /* DEPRECATED: stock-owned 7-slot table; DO NOT WRITE */
#define FW_CYCLIC_SLOT_COUNT      7u
#define FW_CYCLIC_SLOT_STRIDE     0x18u

/* ---- Stage 3: dynamic SD patches (evidence in docs/reference/memory-map.md) ---- */
#define FW_LOADER_DIAG_VA         0x0A0340BF5BULL /* TEXT_INIT spare slot 0xC1, 51 B RW */
#define FW_LOADER_DIAG_SIZE       51u
#define FW_MMU_TTBR0_VAR_VA       0x0A028001A8ULL /* boot code loads TTBR0_EL1 from here */
#define FW_MMU_ALIAS_VA_BASE      0x0A40000000ULL /* free L1 slot 0x029, unmapped at boot */
#define FW_MMU_ALIAS_L1_SLOT      0x029u
#define FW_MMU_ALIAS_OFF_MASK     0x3FFFF000ULL
#define FW_HEAP_POOL_DEFAULT      0u

/*
 * Stock MMU mapping service, verified statically in stage3-redesign.md §8.
 * These functions own page-table selection, multi-CPU views and synchronization;
 * runtime code must not write L1/L2/L3 descriptors itself.
 */
#define FW_MMU_MAP_CONTEXT_VA           0x0A04D18E00ULL
#define FW_MMU_FRESH_VA_CANDIDATE       0x0A40000000ULL /* slot 0x029 candidate; check unmapped at run time */
#define FW_FN_MMU_RANGE_UNMAPPED        0x40172F4CULL /* (ctx, va, size, -1) -> nonzero iff range is unmapped */
#define FW_FN_MMU_MAP_EXISTING          0x4016EB68ULL /* (va, size, pa, flags): flags 0x0f = stock ROX code view */
#define FW_FN_TLB_INVALIDATE_RANGE      0x4016F178ULL /* (va, size): tlbi vae1is loop + barriers */
#define FW_FN_ICACHE_SYNC_RANGE         0x4016F27CULL /* (va, size): stock I-cache maintenance */
#define FW_FN_MMU_UNMAP_RANGE           0x40172380ULL /* (ctx, va, size, flush, -1): clear PTEs; does not free caller PA */

/* ---- Hook anchors ---- */
#define FW_HOOK_CAPTURE_PERIODIC_SITE   0x40F871E0ULL /* bl 0x40fab900, word 0x940091c8 (10 Hz task) */
#define FW_HOOK_CAPTURE_PERIODIC_CALLEE 0x40FAB900ULL
#define FW_HOOK_KEY_SCAN_TICK_SITE      0x40D29AD0ULL /* legacy input-event only: bl 0x40d29428 */
#define FW_HOOK_EARLY_BOOT_SITE         0x40161168ULL /* bl 0x40160778, word 0x97fffd84 (early init 0x40161144) */
#define FW_HOOK_EARLY_BOOT_CALLEE       0x40160778ULL

/* ---- Native UI Menu Descriptors & Firmware Version (0x2EB) (docs/reference/menu-catalog.md) ---- */
#define FW_PHOTO_PAGE_VA                0x0A028CE378ULL /* Photo Shooting Menu (0x01A) */
#define FW_SUB_PHOTO_PAGE_VA            0x0A028D1618ULL /* Photo leaf sub-page (0x0BC) */
#define FW_VIDEO_PAGE_VA                0x0A028C1998ULL /* Video Recording Menu (0x105) */
#define FW_SUB_PAGE_VA                  0x0A028C1E48ULL /* Video leaf sub-page (0x114) */
#define FW_CUSTOM_LIST_PAGE_VA          0x0A028B9018ULL /* Custom Settings a..g (0x18A) */
#define FW_SUB_CUSTOM_PAGE_VA           0x0A028BC8A8ULL /* Custom leaf sub-page (0x23F) */
#define FW_SETUP_PAGE_VA                0x0A028CB858ULL /* Setup Menu (0x297) */
#define FW_CAMERA_SOUNDS_PAGE_VA        0x0A028CCB18ULL /* Setup -> Camera Sounds (0x2D3) */
#define FW_SUB_SETUP_PAGE_VA            0x0A028CCBB8ULL /* Setup leaf sub-page (0x2D5) */

#define FW_STOCK_SUB_ELEMENTS           0x43AD31C8ULL
#define FW_STOCK_SUB_ITEMS              0x43AD32D8ULL
#define FW_STOCK_SUB_EVENTS             0x43AD3330ULL
#define FW_SUB_HDR_CLEAN_LIST           0x80001008ULL
#define FW_SUB_GEOM_CLEAN_20            0x02C4003A004C0000ULL
#define FW_SUB_GEOM_CLEAN_28            0x02C4003A004C01E0ULL
#define FW_SUB_GEOM_CLEAN_30            0x00000000000001E0ULL

#define FW_STYLE_WORDS_VA               0x0A034015F8ULL /* 24 B per dynamic text slot, font idx at +16 */
#define FW_FONT_CACHE_VA                0x0A03403218ULL /* 16 B per font record */

#define FW_MENU_TITLE_WIDGET            0x07FBu
#define FW_MENU_VALUE_WIDGET            0x4AB0u         /* Z50II value widget (Z5 II was 0x4B19) */
#define FW_MENU_CHEVRON_WIDGET          0x4AB1u
#define FW_MENU_BADGE_WIDGET            0x4AB4u         /* Z50II 0x18A badge widget (Z5 II was 0x4B1D) */
#define FW_LANG_EN                      1u
#define FW_LANG_ZH                      8u              /* Simplified Chinese UI language index */
#define FW_MENU_REF_LABEL_ID            1269u           /* 0x04F5 "Video file type" font reference */
#define FW_TEXT_STYLE_TITLE             3u
#define FW_TEXT_STYLE_LABEL             4u
#define FW_TEXT_STYLE_VALUE             0x46u

/* Setup -> Firmware Version page (0x2EB) bottom-row status widgets */
#define FW_FWVER_PAGE_VA                0x0A028CD298ULL
#define FW_FWVER_ENTRY_PTR_VA           0x0A028EFAD0ULL /* Stock: 0x405B293C */
#define FW_FWVER_BADGE_WID              0x0CFDu         /* (143,254)-(183,290): aligned under [C] 0x1035 */
#define FW_FWVER_TEXT_WID               0x105Au         /* (236,262)-(652,290): 416px wide status line */
#define FW_FWVER_STYLE_BADGE            0x0208u         /* Compact white-box badge font */
#define FW_FWVER_STYLE_TEXT             0x0228u         /* Compact status text font */
#define FW_FWVER_PROP_UPDATE            0x0111u         /* Non-zero only on SD update confirm screen */
#define FW_FWVER_COLOR_BLACK            0x00u
#define FW_FWVER_COLOR_WHITE            0x3Au

/* ---- Verified Native UI Menu & Font Engine Functions ---- */
#define FW_FN_UI_PHOTO_ENTRY            0x405EDFDCULL
#define FW_FN_UI_PHOTO_REFRESH          0x405EE3C0ULL
#define FW_FN_UI_SUB_PHOTO_ENTRY        0x4060B6ECULL
#define FW_FN_UI_SUB_PHOTO_OK           0x4060B700ULL
#define FW_FN_UI_VIDEO_ENTRY            0x4057FFACULL
#define FW_FN_UI_VIDEO_REFRESH          0x40580374ULL
#define FW_FN_UI_SUB_ENTRY              0x40579CE8ULL
#define FW_FN_UI_SUB_OK                 0x40579D54ULL
#define FW_FN_UI_CUSTOM_LIST_ENTRY      0x40526754ULL
#define FW_FN_UI_CUSTOM_LIST_REFRESH    0x405270F0ULL
#define FW_FN_UI_SUB_CUSTOM_ENTRY       0x40543DC4ULL
#define FW_FN_UI_SUB_CUSTOM_OK          0x40524B24ULL
#define FW_FN_UI_SETUP_ENTRY            0x405AAA30ULL
#define FW_FN_UI_SETUP_REFRESH          0x405AAD28ULL
#define FW_FN_UI_CAMERA_SOUNDS_ENTRY    0x405B5CECULL
#define FW_FN_UI_CAMERA_SOUNDS_REFRESH  0x405B5D70ULL
#define FW_FN_UI_SUB_SETUP_ENTRY        0x405B6028ULL
#define FW_FN_UI_SUB_SETUP_OK           0x405B60ACULL
#define FW_FN_UI_FWVER_ENTRY            0x405B293CULL
#define FW_FN_UI_FWVER_REFRESH          0x405B339CULL

#define FW_FN_UI_ROW_INDEX              0x403B68B4ULL
#define FW_FN_UI_HIDE_ROW               0x403B9374ULL
#define FW_FN_UI_MENU_SET_ITEM_DISABLED 0x403B8EB4ULL
#define FW_FN_UI_PROP_GET               0x403F5150ULL
#define FW_FN_UI_PROP_SET               0x403F5154ULL
#define FW_FN_UI_FWVER_IS_UPDATE        0x403F5138ULL
#define FW_FN_UI_ROW_VALUE              0x405186A0ULL
#define FW_FN_UI_TEXT_STORE             0x403FB99CULL
#define FW_FN_UI_TEXT_STORE_U16         0x403FBAD4ULL
#define FW_FN_UI_TEXT_STORE_UTF8        0x403FBBC8ULL
#define FW_FN_UI_WIDGET_SET_TEXT_MODE   0x403FF35CULL
#define FW_FN_UI_TEXT_BIND              0x403FF5C4ULL
#define FW_FN_UI_WIDGET_FIND            0x403A44E0ULL
#define FW_FN_UI_WIDGET_SHOW            0x403FF38CULL
#define FW_FN_UI_WIDGET_SET_FG          0x403FF3C4ULL
#define FW_FN_UI_WIDGET_SET_BG          0x403FF3CCULL
#define FW_FN_UI_WIDGET_CLEAR_TEXT      0x403FF440ULL
#define FW_FN_UI_ROW_ENABLE             0x403FA778ULL
#define FW_FN_UI_ENTRY_GUARD            0x403B5208ULL
#define FW_FN_UI_SET_CURSOR             0x403B709CULL
#define FW_FN_UI_SET_MARK               0x403B710CULL
#define FW_FN_UI_EVENT_GUARD_2AE        0x403B90F8ULL
#define FW_FN_UI_PARENT_GUARD           0x403B9100ULL
#define FW_FN_UI_LANGUAGE               0x40336F60ULL
#define FW_FN_UI_FONT_CACHE             0x40337454ULL
#define FW_FN_UI_MENU_TEXT_GET          0x40337540ULL
#define FW_FN_UI_FONT_FACE              0x403375ACULL
#define FW_FN_UI_FONT_SIZE              0x403376B0ULL
#define FW_FN_UI_FONT_ALIGN             0x40337774ULL

/* ---- C15/C30 14-bit RAW Pre-Release Capture (A2 table-free) ---- */
#define FW_FN_A2_STOCK_MARK             0x40F516D0ULL
#define FW_FN_A2_STOCK_KEEP             0x4101F3E0ULL
#define FW_FN_A2_STOCK_TIMER            0x40C7CBF8ULL
#define FW_FN_A2_STOCK_FILL             0x40E7CA98ULL
#define FW_FN_A2_STOCK_PRE_COUNT        0x40F672CCULL

/* ---- Smooth Battery Percentage HUD (v18), Lens HUD, Shutter Count & OSD Frame Guides ---- */
#define FW_FN_HUD_ICON_DRAW             0x4041F6C4ULL
#define FW_FN_HUD_TEXT_DRAW             0x4042B620ULL
#define FW_FN_OSD_DRAW_RECT             0x4042B088ULL /* void (const int16_t rect[4], uint32_t color) */
#define FW_FN_OSD_FLUSH                 0x403FF198ULL /* void (uint32_t is_evf) */
#define FW_FN_CAM_INFO_GET              0x40E9190CULL /* uint32_t (uint32_t id); 0x80000000 on error */
#define FW_CAM_INFO_SHUTTER_COUNT       0x4905u       /* EXIF 0x00A7 Total Shutter Releases */
#define FW_FN_ISP_CROP_BUILD            0x410360B4ULL /* void (const void *cfg, void *out_struct) */

#endif /* Z502_FW_API_H */
