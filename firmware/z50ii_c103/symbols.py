"""Nikon Z50II C1.03 target data: stock EG fingerprint, verified symbols, hook anchors.

Every anchor below was checked against eg2295_0103d0.bi (sha256 in package.json).
`fw_api.h` mirrors the C-facing subset; tests assert both stay in sync.
"""
from __future__ import annotations

from pathlib import Path

TARGET_DIR = Path(__file__).resolve().parent

MODEL = "Z50II"
FIRMWARE = "C1.03"

STOCK_FILENAME = "eg2295_0103d0.bi"
STOCK_SIZE = 80017781
STOCK_BASE_VA = 0x40160000
STOCK_DATA_OFFSET = 0x04856000        # EG .data file offset (0x0A02808000 -> 0x4856000)
STOCK_DATA_VA = 0x0A02808000          # EG .data RAM load VA (delta = 0x9FDFB2000)
STOCK_DATA_BYTES = 0x003F9975         # 0x4C4F975 - 0x4856000
STOCK_SHA256 = "824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8"

ZPLUGIN_FIRMWARE = 0x00010003
ZPLUGIN_REGION = 1
ZPLUGIN_VENDOR = "Nikon"
ZPLUGIN_MODEL = "Z50II"


class FW_DATA:
    """Verified RAM data addresses."""

    GATE_STATE_VA = 0x0A0340BF28      # candidate TEXT_INIT spare slot 0xC0 (51 B)
    GATE_STATE_SIZE = 51
    GATE_MAGIC = 0x5A353032           # "Z502" state-block magic
    GATE_ABI_VERSION = 3              # stage-1 ABI contract version (v3: abi/struct_size/region/bounds/error/disable)
    GATE_STRUCT_SIZE = 48             # sizeof(z502_gate_state_t) in runtime/z502_gate.h
    BOOT_CLEAR_BYTES = 204            # slots 0xC0..0xC3 (0x0a0340bf28..0x0a0340bff3) wiped at early boot/warm resume

    KEYS_STATE_VA = 0x0A0334166C      # 3 x u32 key-state words
    HEAP_MANAGER_VA = 0x0A03344590

    SND_SLOT_BASE_VA = 0x0A03A20360   # 8 dynamic sound slots, 16 B each
    SND_SLOT_COUNT = 8
    SND_SLOT7_PTR_VA = 0x0A03A203C0
    SND_SLOT7_LEN_VA = 0x0A03A203C8
    SND_SLOT6_PTR_VA = 0x0A03A203D0
    SND_SLOT6_LEN_VA = 0x0A03A203D8
    SND_BEEP_VOL_VA = 0x0A03A20250    # u32 beep volume (0=OFF, 1..3; read by 0x40e2dc40)
    SND_SHUTTER_VOL_VA = 0x0A03A20254 # u32 shutter volume (0=OFF, 1..5; read by 0x40e2dc58, checked at 0x40e2c608)

    SHUTTER_ANCHOR_VA = 0x0A0340BF60  # 8B-aligned anchor inside TEXT_INIT spare slot 0xC1 (0x0a0340bf5b..0x0a0340bf8d)
    SHUTTER_ANCHOR_SIZE = 40          # sizeof(z502_shutter_anchor_t) <= 46 B remaining in slot 0xC1

    MENU_FONT_REC_VA = 0x0A0340BF98   # 16B custom font record inside TEXT_INIT slot 0xC2 ((va - FONT_CACHE_VA) % 16 == 0)
    MENU_STATE_VA = 0x0A0340BFA8      # 48B z502_menu_state_t inside TEXT_INIT slots 0xC2+0xC3 (ends 0x0A0340BFD7)
    MENU_STATE_SIZE = 48

    RAW_PRECAP_STATE_VA = 0x0A0340BFD8  # 24B z502_raw_precap_state_t in spare slot 0xC3 (0x0A0340BFD8..0x0A0340BFEF <= 0x0A0340BFF3)
    RAW_PRECAP_STATE_SIZE = 24
    HSFC_MODE_VA = 0x0A03CE7A48         # u32 HSFC+ release mode (6=C15, 3=C30; hardware-verified in z502-precapture-c103)

    # ---- Smooth Battery Percentage HUD (v18, hardware-verified on Z50II C1.03) ----
    BATT_MV_VA = 0x0A03CAF3EC           # u32 live battery voltage in millivolts
    LV_INFO_BASE_VA = 0x0A03413BB8      # Live View shooting info (+0x58/+0x318 focal 0.1mm, +0x320 dist mm, +0x3C1 inf)
    HUD_BG_THEME_VA = 0x0A034145D9      # u8 display mode/theme (0=LCD, 1=EVF, 2=light info bg)
    HUD_WARM_MODE_VA = 0x0A03413D3B     # u8 warm/night HUD mode (1 = warm -> color 0x35)
    BATT_STATE_TEXT_SLOT = 0x12A        # TEXT_INIT slot 298 (51 B buf in STYLE_WORDS[298]+8; zero overlap with 0xC0..0xC3)
    BATT_HUD_TEXT_SLOT = 0x12B          # TEXT_INIT slot 299 (bound by SLOT_ADDRS for HUD text draw)
    FWVER_BADGE_TEXT_SLOT = 294         # TEXT_INIT slot 294 (0x2EB [CF] badge; strictly above MENU_SLOT_MAX=293)
    FWVER_TEXT_SLOT = 295               # TEXT_INIT slot 295 (0x2EB status + Shutter Count)

    # ---- Hidden InvenSense ICM-42605 6-axis IMU & Gyroflow .gcsv logger (byte-verified C1.03) ----
    IMU_I2C_HANDLE_VA = 0x0A02F5FD70    # u32 I2C bus handle for onboard IMU (0x68 ICM-42605)
    IMU_IS_ICM_VA = 0x0A02F5FD74        # u8 == 1 when onboard chip is ICM-42605 (vs legacy 0x1D accel)
    GYRO_ANCHOR_TEXT_SLOT = 0x128       # TEXT_INIT slot 296 (51 B buf in STYLE_WORDS[296]+8; 8B-aligned anchor)

    # ---- Multi-Face Priority AF & Live CV Frame Probe (byte-verified C1.03) ----
    FACE_PRIO_ANCHOR_TEXT_SLOT = 0x129  # TEXT_INIT slot 297 (51 B buf in STYLE_WORDS[297]+8; 8B-aligned anchor)

    # ---- Nikon Zf In-Camera Still-JPEG Film Grain (byte-verified C1.03) ----
    FILM_GRAIN_ANCHOR_TEXT_SLOT = 0x125 # TEXT_INIT slot 293 (51 B buf in STYLE_WORDS[293]+8; 8B-aligned anchor)
    CV_SVC_STATE_VA = 0x0A03CF34F0      # CvAlgorithmService singleton (+0x9B0 = 0xB84 B SelectionList)
    CV_SELECTION_LIST_VA = 0x0A03CF3EA0 # 0x0A03CF34F0 + 0x9B0
    SUBJECT_DB_PTR_VA = 0x0A03CF5258    # SubjectDb** (returned by 0x40FBAE04)
    SS_STATE_VA = 0x0A049CC430          # SubjectSelectService singleton (+0x1564/+0x1568/+0x159C)
    SS_COORD_BOUNDS_VA = 0x0A049D7E80   # u16[2] (coord_w, coord_h) written by 0x410D06E4
    BATT_SLOT_ADDRS = (
        0x0A02837BC4,                   # 0xA02837B08 + 0xBC (view 0x15 item[2]+0x1C)
        0x0A02837D54,                   # 0xA02837C98 + 0xBC (view 0x16 item[2]+0x1C)
        0x0A02837EE4,                   # 0xA02837E28 + 0xBC (view 0x17 item[2]+0x1C)
        0x0A02838074,                   # 0xA02837FB8 + 0xBC (view 0x18 item[2]+0x1C)
    )

    PROP_SHUTTER_EN_VA = 0x0A03E7CD88       # setting 0x220A
    PROP_SHUTTER_TYPE_VA = 0x0A03E70D28     # setting 0x02001BBA
    PROP_SILENT_VA = 0x0A03E70D08           # setting 0x06001BB2
    PROP_SOUND_FLAGS_VA = 0x0A03E7D18C      # setting 0x2505
    PROP_0X06001B63_VA = 0x0A03E70780

    PERSIST_WORD1_CANDIDATE_VA = 0x0A03E6A1C4  # item 0x0F0B (1 B in u32 cell)
    PERSIST_WORD2_CANDIDATE_VA = 0x0A03E6A218  # item 0x0F20 (1 B in u32 cell)
    PERSIST_WORD3_CANDIDATE_VA = 0x0A03E6A248  # item 0x0F2C (1 B in u32 cell in 0x43eb5a60)
    PERSIST_WORD4_CANDIDATE_VA = 0x0A03E6A3D4  # item 0x0F4B (1 B in u32 cell in 0x43eb5d48)

    # ---- EXPEED 7 IPU subject-detection model pool (PCNNP), byte-verified C1.03 ----
    AI_MODELS_STATE_VA = 0x0A0340BFF0   # u32 sync word in last 4 B of slot 0xC3 (inside BOOT_CLEAR range)
    AI_MODELS_STATE_SIZE = 4
    IPU_POOL_BASE_PTR_VA = 0x0A02F9B8B8 # u64 pool base (stored by 0x40c9ac88; stock pool 0x0a00200000)
    IPU_DESC_PTR_VA = 0x0A02F9B938      # u64 desc = pool + 0x7E0000 (getter 0x40c9b870)
    IPU_LOAD_CNT_VA = 0x0A02F9B940      # u32 loaded-model counter (0x40c9ae5c, done when > 14)
    IPU_MTX_SVC_VA = 0x0A02F98B88       # u32 handle of "MTX_IPUSVC" (0x428c0000, created at 0x40c99aa8)
    IPU_POOL_BYTES = 0x0134C000         # desc+0x98 layout_end = 0xAEC000 + 0x860000 (0x40c9b4cc)
    IPU_POOL_LO = 0x0A00000000
    IPU_POOL_HI = 0x0A20000000
    IPU_MIN_LOAD_COUNT = 15
    IPU_PCNNP_TABLE_VA = 0x0A028135C0   # 10 x 0x18 B (rom_start, rom_end, aligned_span)

    CYCLIC_TABLE_VA = 0x0A0357A420    # runtime cyclic-timer callback table, 7 slots x 0x18 B
    CYCLIC_SLOT_COUNT = 7
    CYCLIC_SLOT_STRIDE = 0x18         # +0x00 u8 active, +0x08 fn, +0x10 arg
    CYCLIC_EVENT_ID = 70              # eSyscCommandId_CyclicTimer (dispatch table entry 0x43e7e908)

    # ---- stage 3 (dynamic SD patches) ----
    LOADER_DIAG_VA = 0x0A0340BF5B     # TEXT_INIT spare slot 0xC1 (51 B, RW RAM, untouched by stock)
    LOADER_DIAG_SIZE = 51
    MMU_TTBR0_VAR_VA = 0x0A028001A8   # boot code loads TTBR0_EL1 from here (0x401605b0)
    MMU_ALIAS_VA_BASE = 0x0A40000000  # free L1 slot 0x029 (VA 0x0a40000000..0x0a7fffffff, unmapped at boot)
    MMU_ALIAS_L1_SLOT = 0x029
    MMU_ALIAS_OFF_MASK = 0x3FFFF000   # alias_va = base + (pa & mask); keeps L2/L3 indexes
    HEAP_POOL_DEFAULT = 0             # stock file subsystem allocates with pool 0 (call-site evidence)

    # Stock MMU service (docs/reference/stage3-redesign.md §8).
    MMU_MAP_CONTEXT_VA = 0x0A04D18E00
    MMU_FRESH_VA_CANDIDATE = 0x0A40000000  # slot 0x029; caller must check at run time

    # ---- Native UI Menu Catalog & Firmware Version (0x2EB) (docs/reference/menu-catalog.md) ----
    UI_PAGE_TABLE_VA = 0x0A028F77B8       # 1-indexed native page array, 1,742 entries x 0x60 B
    UI_PAGE_COUNT = 1742
    UI_PAGE_STRIDE = 0x60

    # 29-language UTF-16LE string tables (EN=1, ZH_CN=8)
    LANG_OFFSET_PTRS_VA = 0x43215F00      # .rodata u64[29] -> per-lang u32 offset table
    LANG_BLOB_PTRS_VA = 0x438B13B0        # .rodata u64[29] -> per-lang UTF-16LE blob
    LANG_EN_INDEX = 1
    LANG_ZH_INDEX = 8

    # Dynamic text slot & font cache tables
    STYLE_WORDS_VA = 0x0A034015F8         # 24 B per dynamic text slot (0..299), font idx at +16
    FONT_CACHE_VA = 0x0A03403218          # 16 B per font record

    # Menu widget IDs & text styles (Z50II-specific: differ from Z5 II!)
    MENU_TITLE_WIDGET = 0x07FB            # Leaf sub-page title widget ID (0x114 elems[1])
    MENU_VALUE_WIDGET = 0x4AB0            # Row right-column value widget (Z5 II was 0x4B19)
    MENU_CHEVRON_WIDGET = 0x4AB1          # Row trailing '>' chevron widget
    MENU_BADGE_WIDGET = 0x4AB4            # Custom Settings (0x18A) left badge widget (Z5 II was 0x4B1D)
    MENU_REF_LABEL_ID = 1269              # 0x04F5 "Video file type" native font reference (Z5 II was 1268)
    MENU_ITEM_ID_BASE = 0x4B00            # 19200: guaranteed unused across all 1,742 pages & widgets
    TEXT_STYLE_TITLE = 3
    TEXT_STYLE_LABEL = 4
    TEXT_STYLE_VALUE = 0x46               # Native compact right-aligned row value style

    # Clean list leaf sub-page header & viewport geometry (from Video leaf 0x114)
    SUB_HDR_CLEAN_LIST = 0x80001008
    SUB_GEOM_CLEAN_20 = 0x02C4003A004C0000
    SUB_GEOM_CLEAN_28 = 0x02C4003A004C01E0
    SUB_GEOM_CLEAN_30 = 0x00000000000001E0
    EVENT_TERM_CODE = 1015                # 0x3F7 event transition table terminator
    OK_EVENT_CODE = 690                   # 0x2B2 OK/Enter event code
    POP_PAGE_CODE = 0x06CF                # Pop-back page target (Z5 II was 0x6E3)
    STAY_PAGE_CODE = 0x06CE               # Stay-on-page target

    # Photo Shooting Menu (0x01A) & Photo leaf sub-page (0x0BC)
    PHOTO_PAGE_ID = 0x01A
    PHOTO_PAGE_VA = 0x0A028CE378
    PHOTO_ROWS_PTR_VA = 0x0A028CE388
    PHOTO_EVENTS_PTR_VA = 0x0A028CE390
    PHOTO_COUNT_VA = 0x0A028CE398
    STOCK_PHOTO_ROWS = 0x43CB4D98
    STOCK_PHOTO_EVENTS = 0x43CB5630
    STOCK_PHOTO_COUNT = 50
    PHOTO_ENTRY_PTR_VA = 0x0A028E8640
    PHOTO_REFRESH_PTR_VA = 0x0A028E8660

    SUB_PHOTO_PAGE_ID = 0x0BC
    SUB_PHOTO_PAGE_VA = 0x0A028D1618
    SUB_PHOTO_ENTRY_PTR_VA = 0x0A028EA198

    # Video Recording Menu (0x105) & canonical Video leaf sub-page (0x114)
    VIDEO_PAGE_ID = 0x105
    VIDEO_PAGE_VA = 0x0A028C1998
    VIDEO_ROWS_PTR_VA = 0x0A028C19A8
    VIDEO_EVENTS_PTR_VA = 0x0A028C19B0
    VIDEO_COUNT_VA = 0x0A028C19B8
    STOCK_VIDEO_ROWS = 0x43ACEE70
    STOCK_VIDEO_EVENTS = 0x43ACF658
    STOCK_VIDEO_COUNT = 46
    VIDEO_ENTRY_PTR_VA = 0x0A028EAB20
    VIDEO_REFRESH_PTR_VA = 0x0A028EAB40

    OPEN_SUBPAGE = 0x114
    SUB_PAGE_VA = 0x0A028C1E48
    SUB_ELEMENTS_VA = 0x0A028C1E50
    SUB_ITEMS_VA = 0x0A028C1E58
    SUB_EVENTS_VA = 0x0A028C1E60
    SUB_COUNT_VA = 0x0A028C1E68
    SUB_ENTRY_PTR_VA = 0x0A028EAE68
    STOCK_SUB_ELEMENTS = 0x43AD31C8
    STOCK_SUB_ITEMS = 0x43AD32D8
    STOCK_SUB_EVENTS = 0x43AD3330
    STOCK_SUB_COUNT = 2

    # Custom Settings Unified List a..g (0x18A) & Custom leaf sub-page (0x23F)
    CUSTOM_LIST_PAGE_ID = 0x18A
    CUSTOM_LIST_PAGE_VA = 0x0A028B9018
    CUSTOM_LIST_ROWS_PTR_VA = 0x0A028B9028
    CUSTOM_LIST_EVENTS_PTR_VA = 0x0A028B9030
    CUSTOM_LIST_COUNT_VA = 0x0A028B9038
    STOCK_CUSTOM_LIST_ROWS = 0x4396B1D8
    STOCK_CUSTOM_LIST_EVENTS = 0x4396C1A8
    STOCK_CUSTOM_LIST_COUNT = 92
    CUSTOM_LIST_ENTRY_PTR_VA = 0x0A028EC150
    CUSTOM_LIST_REFRESH_PTR_VA = 0x0A028EC170

    SUB_CUSTOM_PAGE_ID = 0x23F
    SUB_CUSTOM_PAGE_VA = 0x0A028BC8A8
    SUB_CUSTOM_ENTRY_PTR_VA = 0x0A028ECFD8

    # Setup Menu (0x297), Camera Sounds (0x2D3), & Setup leaf sub-page (0x2D5)
    SETUP_PAGE_ID = 0x297
    SETUP_PAGE_VA = 0x0A028CB858
    SETUP_ROWS_PTR_VA = 0x0A028CB868
    SETUP_EVENTS_PTR_VA = 0x0A028CB870
    SETUP_COUNT_VA = 0x0A028CB878
    STOCK_SETUP_ROWS = 0x43C366F8
    STOCK_SETUP_EVENTS = 0x43C36F90
    STOCK_SETUP_COUNT = 50
    SETUP_ENTRY_PTR_VA = 0x0A028EEA18
    SETUP_REFRESH_PTR_VA = 0x0A028EEA38

    CAMERA_SOUNDS_PAGE_ID = 0x2D3
    CAMERA_SOUNDS_PAGE_VA = 0x0A028CCB18
    CAMERA_SOUNDS_ROWS_PTR_VA = 0x0A028CCB28
    CAMERA_SOUNDS_EVENTS_PTR_VA = 0x0A028CCB30
    CAMERA_SOUNDS_COUNT_VA = 0x0A028CCB38
    STOCK_CAMERA_SOUNDS_ROWS = 0x43C42988
    STOCK_CAMERA_SOUNDS_EVENTS = 0x43C42A90
    STOCK_CAMERA_SOUNDS_COUNT = 6
    CAMERA_SOUNDS_ENTRY_PTR_VA = 0x0A028EF1E8
    CAMERA_SOUNDS_REFRESH_PTR_VA = 0x0A028EF208

    SUB_SETUP_PAGE_ID = 0x2D5
    SUB_SETUP_PAGE_VA = 0x0A028CCBB8
    SUB_SETUP_ENTRY_PTR_VA = 0x0A028EF238

    # Setup -> Firmware Version (0x2EB) (Z5 II was 0x2ED)
    FWVER_PAGE_ID = 0x2EB
    FWVER_PAGE_VA = 0x0A028CD298
    FWVER_ENTRY_PTR_VA = 0x0A028EFAD0     # Stock value: FWVER_ENTRY (0x405B293C)
    FWVER_REFRESH_PTR_VA = 0x0A028EFAF0   # Stock value: FWVER_REFRESH (0x405B339C)
    FWVER_ELEMENTS_VA = 0x43C472C0
    FWVER_BADGE_WID = 0x0CFD              # (143,254)-(183,290): aligned under [C] 0x1035
    FWVER_TEXT_WID = 0x105A               # (236,262)-(652,290): 416px wide status line
    FWVER_STYLE_BADGE = 0x0208            # Compact white-box badge font
    FWVER_STYLE_TEXT = 0x0228             # Compact status text font
    FWVER_PROP_UPDATE = 0x0111            # Non-zero only on SD update confirm screen
    FWVER_COLOR_BLACK = 0x00
    FWVER_COLOR_WHITE = 0x3A


class FW_FUNCS:
    """Verified firmware function entry points."""

    HEAP_ALLOC = 0x40D31130
    HEAP_FREE = 0x40D31170
    DCACHE_CVAC = 0x40D305E0          # (va, len): clean-only dc cvac + dsb sy (< 0x88000 range loop)
    DCACHE_CIVAC = 0x40D3070C
    DCACHE_CLEAN = 0x40D306F0         # (va, len): clean+invalidate dc civac + dsb sy (< 0x88000 range loop)
    HW_JPEG_ENCODE = 0x40E4B7B8       # uint64_t (uint32_t engine_id, void *params) -> 1 on OK
    OS_MTX_UNLOCK = 0x40D31388        # (u32 *handle)
    OS_MTX_LOCK = 0x40D3139C          # (u32 *handle) -> 1 on success (blocking)
    OS_MTX_TIMEDLOCK = 0x40D313C0     # (u32 *handle, tmo) -> 1 on success; tmo 0 = poll (cbz w1 @0x401803cc)
    OS_SLEEP_MS = 0x40D32374          # (u32 ms) (snor-investigation: 0x40d32374(10) poll loop)
    MUX_MEMCPY = 0x40CE61F8           # MP4/MOV muxer memcpy(dst, src, len)
    POSTURE_GET_VEC = 0x40C8BFA0      # void (u32 vec[3]): live gravity/posture vector
    POSTURE_GET_ID = 0x40C8BC4C       # u32 (void): live camera posture id
    POSTURE_TO_ORIENT = 0x40E9C0C4    # u32 (u32 id, const u32 vec[3]) -> 0=0°,1=270°,2=90°
    FILE_OPEN = 0x402E2C60
    FILE_DISPATCH = 0x402E2AA0        # internal FS request dispatcher called by FILE_OPEN/CREAT/WRITE
    FILE_READ = 0x402E2D60
    FILE_WRITE = 0x402E2DCC           # int (int fd, const void *src, uint32_t bytes, uint32_t *actual)
    FILE_SEEK64 = 0x402E2EA8          # int (int fd, int64_t off, uint32_t whence, int64_t *pos) -> 1 on OK
    FILE_CREAT = 0x402E2F18           # int (const char *path, uint32_t attr=0x20) -> fd (create+trunc)
    FILE_UNLINK = 0x402E2FBC          # int (const char *path)
    FILE_CLOSE = 0x402E2CC0
    FILE_SIZE = 0x402E2E38
    I2C_LOCK = 0x40CA7978             # int (uint32_t handle) -> 0 on OK
    I2C_UNLOCK = 0x40CA7A60           # int (uint32_t handle) -> 0 on OK
    I2C_XFER = 0x40CA7B38             # int (uint32_t handle, void *req32) -> 0 on OK
    IMU_STOCK_READ = 0x40C8C450       # stock periodic IMU accel poll (called from 0x40C8E280)
    IMU_WRITE_REG = 0x40C8E158        # int (uint8_t reg, const uint8_t *data, uint32_t len) -> 1 on OK
    VIDEO_TKHD_WRITER = 0x40CF14EC    # Track-1 video tkhd writer (called once at movie stop from 0x40CF1060)
    VPU_CHECK_ENC_OPEN_PARAM = 0x40C414B8  # Wave5 CheckEncOpenParam(EncOpenParam *pop), unique caller 0x40C44D8C
    PA_TO_VA = 0x41151468                  # void *(uint64_t pa) -> EL1 VA (used in 0x40FB8CE0)
    CV_FRAME_INVAL = 0x40FB8CE0            # void (void *cv_in): invalidates 3-plane live CV frame
    CV_GET_SUBJECT_DB = 0x40FBAE04         # void *(void): returns *(SubjectDb**)0x0A03CF5258
    CV_COMMIT_SELECTION = 0x40FC666C       # void (void *commit_ctx): validates & commits SelectionList -> SubjectDb
    SS_GET_GROUP = 0x410C7CC0              # void *(void *db, int32_t gid): SubjectSelectService group lookup
    SS_MANUAL_SWITCH = 0x410CFED4          # int32_t (void *db, u32 dir, int32_t *out_gid, void *a3, void *a4)
    STILL_WRITER_MODE = 0x40881834         # uint32_t (void): called inside A2_STOCK_FILL on every still photo
    DIR_OPEN = 0x402E5F4C             # uint32_t (path, int32_t *fd) -> 0 on OK
    DIR_NEXT = 0x402E5FFC             # uint32_t (fd, entry_0x220) -> 0 on entry, 0x80000030 on end
    DIR_CLOSE = 0x402E604C            # uint32_t (fd) -> 0 on OK
    SETTINGS_GET = 0x40FE3B40         # wrapper 0x40fe1288
    SETTINGS_SET_BLOB = 0x40FE3C1C    # wrapper 0x40fe1348 (type 0xA only)
    SOUND_PLAY_API = 0x40E2CC14       # w0=sound_id, x1=callback (async)
    SHUTTER_SOUND_SUBMIT = 0x40FA5F04
    KEY_SCAN_HANDLER = 0x40D29800     # contains legacy input-event bl at 0x40d29ad0
    KEY_STATE_COMPARE = 0x40D29428
    CAPTURE_PERIODIC_HANDLER = 0x40F871D0  # CaptureService 100 ms (10 Hz) worker-task handler (event bit 19)
    CAPTURE_PERIODIC_CALLEE = 0x40FAB900   # void(100ms), unique direct caller is 0x40f871e0
    BATT_TEMP_SET = 0x40C8F558             # z52 fw_set_batt_temp equivalent (called from 0x40e85244)
    CYCLIC_TIMER_REGISTER = 0x40D6995C   # DEPRECATED: stock owns all 7 slots (0/1=SD card); DO NOT USE
    CYCLIC_TIMER_HANDLER = 0x40D69A7C    # DEPRECATED: eSyscCommandId_CyclicTimer (id 70) handler
    MMU_RANGE_UNMAPPED = 0x40172F4C      # (ctx, va, size, -1) -> nonzero iff unmapped
    MMU_MAP_EXISTING = 0x4016EB68        # (va, size, pa, flags): stock ROX code mapping uses flags=0x0f
    TLB_INVALIDATE_RANGE = 0x4016F178     # (va, size): tlbi vae1is + barriers
    ICACHE_SYNC_RANGE = 0x4016F27C        # (va, size): stock I-cache maintenance
    MMU_UNMAP_RANGE = 0x40172380          # (ctx, va, size, flush, -1): clears target PTE range

    # ---- Native UI Menu Handlers & Engine APIs (docs/reference/menu-catalog.md) ----
    UI_PHOTO_ENTRY = 0x405EDFDC           # Photo Shooting Menu (0x01A) entry
    UI_PHOTO_REFRESH = 0x405EE3C0         # Photo Shooting Menu (0x01A) refresh
    UI_SUB_PHOTO_ENTRY = 0x4060B6EC       # Photo leaf sub-page (0x0BC) entry
    UI_SUB_PHOTO_OK = 0x4060B700          # Photo leaf sub-page (0x0BC) stock OK
    UI_VIDEO_ENTRY = 0x4057FFAC           # Video Recording Menu (0x105) entry
    UI_VIDEO_REFRESH = 0x40580374         # Video Recording Menu (0x105) refresh
    UI_SUB_ENTRY = 0x40579CE8             # Video leaf sub-page (0x114) entry
    UI_SUB_OK = 0x40579D54                # Video leaf sub-page (0x114) stock OK
    UI_CUSTOM_LIST_ENTRY = 0x40526754     # Custom Settings unified list (0x18A) entry
    UI_CUSTOM_LIST_REFRESH = 0x405270F0   # Custom Settings unified list (0x18A) refresh
    UI_SUB_CUSTOM_ENTRY = 0x40543DC4      # Custom leaf sub-page (0x23F) entry
    UI_SUB_CUSTOM_OK = 0x40524B24         # Custom leaf sub-page (0x23F) stock OK
    UI_SETUP_ENTRY = 0x405AAA30           # Setup Menu (0x297) entry
    UI_SETUP_REFRESH = 0x405AAD28         # Setup Menu (0x297) refresh
    UI_CAMERA_SOUNDS_ENTRY = 0x405B5CEC   # Setup -> Camera Sounds (0x2D3) entry
    UI_CAMERA_SOUNDS_REFRESH = 0x405B5D70 # Setup -> Camera Sounds (0x2D3) refresh
    UI_SUB_SETUP_ENTRY = 0x405B6028       # Setup leaf sub-page (0x2D5) entry
    UI_SUB_SETUP_OK = 0x405B60AC          # Setup leaf sub-page (0x2D5) stock OK
    UI_FWVER_ENTRY = 0x405B293C           # Firmware Version (0x2EB) entry
    UI_FWVER_REFRESH = 0x405B339C         # Firmware Version (0x2EB) refresh

    UI_ROW_INDEX = 0x403B68B4             # int32_t (window, item_id) -> row idx or -1
    UI_HIDE_ROW = 0x403B9374              # void (window, row_idx, hide: 1=hide, 0=show)
    UI_MENU_SET_ITEM_DISABLED = 0x403B8EB4 # void (window, item_id, disabled)
    UI_PROP_GET = 0x403F5150              # uint32_t (prop_id)
    UI_PROP_SET = 0x403F5154              # void (prop_id, val)
    UI_FWVER_IS_UPDATE = 0x403F5138       # uint32_t (flag_id): 0x111 non-zero on update confirm
    UI_ROW_VALUE = 0x405186A0             # void *(window, item_id, child_widget_id)
    UI_TEXT_STORE = 0x403FB99C            # void (const char *ascii, uint32_t slot, uint32_t style)
    UI_TEXT_STORE_U16 = 0x403FBAD4        # void (const uint16_t *u16, uint32_t slot, uint32_t style)
    UI_TEXT_STORE_UTF8 = 0x403FBBC8       # void (const char *utf8, uint32_t slot, uint32_t style) -> UTF-16LE slot
    UI_WIDGET_SET_TEXT_MODE = 0x403FF35C  # void (widget, mode, id)
    UI_TEXT_BIND = 0x403FF5C4             # void (widget, slot)
    UI_WIDGET_FIND = 0x403A44E0           # void *(widget_id, wlist)
    UI_WIDGET_SHOW = 0x403FF38C           # void (widget, show)
    UI_WIDGET_SET_FG = 0x403FF3C4         # void (widget, idx, color)
    UI_WIDGET_SET_BG = 0x403FF3CC         # void (widget, idx, color)
    UI_WIDGET_CLEAR_TEXT = 0x403FF440     # void (widget)
    UI_ROW_ENABLE = 0x403FA778            # void (row_widget, disabled: 0=enable, 1=disable)
    UI_ENTRY_GUARD = 0x403B5208           # uint32_t () sub-page entry cursor guard
    UI_SET_CURSOR = 0x403B709C            # void (window, item_id)
    UI_SET_MARK = 0x403B710C              # uint64_t (window, item_id, on)
    UI_EVENT_GUARD_2AE = 0x403B90F8       # uint32_t () returns 0 (guard for event 0x2AE/0x2CB)
    UI_PARENT_GUARD = 0x403B9100          # uint32_t () stock parent transition guard
    UI_LANGUAGE = 0x40336F60              # uint32_t () current language index (0..28)
    UI_FONT_CACHE = 0x40337454            # uint64_t () returns FONT_CACHE_VA (0x0A03403218)
    UI_MENU_TEXT_GET = 0x40337540         # const uint16_t *(str_id)
    UI_FONT_FACE = 0x403375AC             # uint32_t (lang, label_id)
    UI_FONT_SIZE = 0x403376B0             # uint32_t (lang, label_id)
    UI_FONT_ALIGN = 0x40337774            # void (lang, label_id, uint8_t *h, uint8_t *v)

    # ---- C15/C30 14-bit RAW Pre-Release Capture (A2 table-free, hardware-verified on C1.03) ----
    A2_STOCK_MARK = 0x40F516D0            # Still request mark/admit (temporarily set M+0x28c=1 for C15/C30)
    A2_STOCK_KEEP = 0x4101F3E0            # Pool 0x3E raw frame release (skipped & stashed for marked frames)
    A2_STOCK_TIMER = 0x40C7CBF8           # GetTime(&t0) immediately after keep (restores stashed E to R+0x540)
    A2_STOCK_FILL = 0x40E7CA98            # Still writer descriptor fill (returns writer mode in w0)
    A2_STOCK_PRE_COUNT = 0x40F672CC       # uint32_t (d3_opt: 1..3) -> pre-release frame count for active HSFC mode

    # ---- Smooth Battery Percentage HUD (v18), Lens HUD, Shutter Count & OSD Frame Guides ----
    HUD_ICON_DRAW = 0x4041F6C4            # Stock battery icon draw callee on views 0x15..0x18
    HUD_TEXT_DRAW = 0x4042B620            # void (group=0xC, view_id, item=2, const char *txt, uint32_t color)
    OSD_DRAW_RECT = 0x4042B088            # void (const int16_t rect[4], uint32_t color)
    OSD_FLUSH = 0x403FF198                # void (uint32_t is_evf)
    CAM_INFO_GET = 0x40E9190C             # uint32_t (uint32_t id); 0x4905 = EXIF 0x00A7 Total Shutter Releases
    ISP_CROP_BUILD = 0x410360B4           # void (const void *cfg, void *out_struct) still/video ISP crop builder


class FW_HOOKS:
    """(call site VA, original callee VA) pairs verified by pre-image word."""

    CAPTURE_PERIODIC_TICK = (0x40F871E0, 0x40FAB900)  # `bl 0x40fab900`, word 0x940091c8, inside 10 Hz CaptureService task handler 0x40f871d0
    KEY_SCAN_TICK = (0x40D29AD0, 0x40D29428)          # legacy input-event only (`bl 0x40d29428`, word 0x97fffe56)
    EARLY_BOOT_INIT = (0x40161168, 0x40160778)        # `bl 0x40160778`, word 0x97fffd84, inside EL1 early init 0x40161144 (CPU0 path from entry 0x40160000 -> 0x401602b0 b 0x40161144)

    # C15/C30 RAW Pre-Release Capture (A2 direct-BL sites verified against c103-a2-five-role-map.json)
    A2_MARK_SITES = (
        (0x40F510C4, 0x40F516D0),
        (0x40F514B4, 0x40F516D0),
        (0x40F5698C, 0x40F516D0),
        (0x40F56AE0, 0x40F516D0),
        (0x40F5733C, 0x40F516D0),
        (0x40F57480, 0x40F516D0),
        (0x40F60398, 0x40F516D0),
    )
    A2_KEEP_SITE = (0x40E74760, 0x4101F3E0)
    A2_RESTORE_SITE = (0x40E7476C, 0x40C7CBF8)
    A2_FILL_SITES = (
        (0x40E7CA3C, 0x40E7CA98),
        (0x40E7CF58, 0x40E7CA98),
    )
    # V1.2 Pre-Release Burst frame count callers (unique 2 BL sites -> 0x40F672CC)
    A2_PRE_COUNT_SITES = (
        (0x40F62C40, 0x40F672CC),
        (0x40F64DB8, 0x40F672CC),
    )

    # Smooth Battery Percentage HUD (v18: views 0x15..0x18 photo/video LCD/EVF)
    BATT_HUD_BL_SITES = (
        (0x404241B0, 0x4041F6C4),
        (0x404243A8, 0x4041F6C4),
        (0x40424594, 0x4041F6C4),
        (0x40424740, 0x4041F6C4),
    )
    # MP4/MOV video track (Track 1) tkhd 36-byte transformation matrix copy
    VIDEO_TKHD_MATRIX_SITE = (0x40CF1E7C, 0x40CE61F8)
    # Hidden ICM-42605 200 Hz gyro wakeup & Gyroflow .gcsv sidecar logger
    GYRO_IMU_POLL_SITE = (0x40C8B450, 0x40C8C450)
    GYRO_FILE_OPEN_SITE = (0x402E2CA8, 0x402E2AA0)
    GYRO_FILE_CREAT_SITE = (0x402E2F58, 0x402E2AA0)
    GYRO_MOVIE_STOP_SITE = (0x40CF1060, 0x40CF14EC)
    # Wave5 H.265/H.264 VPU_EncOpen -> CheckEncOpenParam(EncOpenParam *pop) unique call site
    VIDEO_BITRATE_SITE = (0x40C44D8C, 0x40C414B8)
    # Multi-Face Priority AF (SubjectSelectService 0x410C0B94 / 0x410C0AA8), CV Frame & Shutter Enroll
    FACE_CV_FRAME_SITE = (0x40FB8E20, 0x40FB8CE0)
    FACE_SS_SELECT_SITE = (0x410C0B94, 0x410C7CC0)
    FACE_SS_MANUAL_SITE = (0x410C0AA8, 0x410CFED4)
    FACE_SHUTTER_ENROLL_SITE = (0x40E7CAC4, 0x40881834)
    # Live View OSD Rec-Frame flush (view 0x01) & Lens Focal Length HUD (view 0x3B)
    OSD_REC_FLUSH_SITE = (0x40422210, 0x403FF198)
    LENS_FOCAL_HUD_SITE = (0x40428B74, 0x4042B620)
    # Still-photo ISP crop descriptor builder (8 BL sites -> 0x410360B4)
    PHOTO_CROP_SITES = (
        (0x41027B18, 0x410360B4),
        (0x41028810, 0x410360B4),
        (0x41028BA8, 0x410360B4),
        (0x41029100, 0x410360B4),
        (0x41029D60, 0x410360B4),
        (0x41029F40, 0x410360B4),
        (0x41029F68, 0x410360B4),
        (0x4102A46C, 0x410360B4),
    )
    # Still-JPEG hardware encoder callsites (BL 0x40E4B7B8); intentionally omits Job 2 (0x40E7A7E8 NEF preview)
    # and Job 6 (0x40E7B570 160x120 thumbnail) so .NEF RAW stays 100% untouched with zero err 85 risk.
    FILM_GRAIN_JPEG_SITES = (
        (0x40E79E58, 0x40E4B7B8),  # Job 1: Main full-res JPEG
        (0x40E7AA68, 0x40E4B7B8),  # Job 3: Secondary MPF preview embedded in .JPG
        (0x40E7B0EC, 0x40E4B7B8),  # Job 4: Medium JPEG
        (0x40E7B380, 0x40E4B7B8),  # Job 5: Small JPEG
        (0x40E7E1EC, 0x40E4B7B8),  # Job 7: Alternate/single Main JPEG
    )
    BATT_HUD_NOP_SITES = (
        (0x40424224, 0x97FFED28),
        (0x40424414, 0x97FFECAC),
        (0x40424600, 0x97FFEC31),
        (0x404247A4, 0x97FFEBC8),
    )
    BATT_EVF_WORD_PATCHES = (
        (0x4041C3B4, 0xD2888817, 0xD2888897),
        (0x4041C4C8, 0xF100235F, 0xF100135F),
        (0x4041C510, 0x71001D3F, 0x71000D3F),
        (0x4041F094, 0xD2888809, 0xD2888889),
        (0x4041F0C8, 0x71001D5F, 0x71000D5F),
        (0x4042B464, 0xD2888800, 0xD2888880),
        (0x4042B474, 0x321D03E1, 0x52800081),
        (0x4042C3A4, 0xD2888800, 0xD2888880),
        (0x4042C3B8, 0x321D03E1, 0x52800081),
    )
