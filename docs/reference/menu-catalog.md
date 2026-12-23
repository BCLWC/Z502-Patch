# Z50II C1.03 Native UI Menu Catalog & Engine Reference

> **Status**: Byte-verified offline against stock `eg2295_0103d0.bi`
> (SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`)
> and guarded by `tests/test_menu_catalog.py` + `tests/test_menu_kit.py`.
> **Hardware-verified on Z50II C1.03 (2026-12-23)** via `build/shutter_sound/Z50II-C103-shutter_sound.zplugin`
> (SHA-256 `b54ff73a84e0a2b7cbb139a4bd699da95b46ab888aaf1fbc4ea37d848981c886`):
> Setup -> Firmware Version (`0x2EB`) status line (`0x0CFD`/`0x105A`), Setup -> Camera Sounds (`0x2D3`) custom row + leaf sub-page (`0x2D5`) selection, font rendering, live shutter sound switch, normal shooting, and power-cycle persistence (`0x0F0B`) all passed on real camera hardware.

## 1. EG Binary `.data` Segment Mapping

Native UI page descriptors and handler tables reside in the firmware `.data` segment, which is copied from EG into RAM at early boot:

| Segment | EG File Offset | Virtual Address (VA) | Size | Translation |
| --- | --- | --- | --- | --- |
| `.text` + `.rodata` | `0x00000000..0x04855FFF` | `0x40160000..0x449B5FFF` | `0x04856000` | `off = va - 0x40160000` |
| `.data` | `0x04856000..0x04C4F974` | `0x0A02808000..0x0A02C01974` | `0x003F9975` | `off = va - 0x0A02808000 + 0x04856000` (`va - 0x9FDFB2000`) |

This means static `.zplugin` patches can directly patch `.data` handler pointers (`entry_ptr_va`, `refresh_ptr_va`) and page descriptors (`rows_ptr_va`, `events_ptr_va`, `count_va`) in EG without consuming any `.text` BL hook sites.

## 2. Native Page Table & Descriptor Layout

- **Page table base**: `0x0A028F77B8` (1-indexed, `1,742` pages, stride `0x60` B):
  `entry(pid) = 0x0A028F77B8 + (pid - 1) * 0x60`
  - `+0x00`: `ident` (`(pid << 16) | kind`, e.g. `0x002D30002`)
  - `+0x28`: `handler` pointer (`+0x00 entry`, `+0x20 refresh`)
  - `+0x50`: `desc` pointer (`+0x00 hdr`, `+0x08 elems`, `+0x10 rows`, `+0x18 events`, `+0x20 u16 count | viewport`, `+0x28..+0x30 viewport`)
- **Row struct**: 44 bytes (`11 x u32`): `r[0]=label_str_or_slot`, `r[4]=flags`, `r[5]=value_slot`, `r[6]=item_id`, `r[10]=style/height`.
- **Event transition table**: array of 32-byte `<4Q>` entries `(event, handler, guard, target_page)`, terminated by `event == 0x3F7` (`1015`).
  - `OK_EVENT_CODE = 0x2B2` (`690`), plus `0x2B7` / `0x2DA`
  - `STAY_PAGE_CODE = 0x06CE`, **`POP_PAGE_CODE = 0x06CF`**

## 3. Verified Target Parent Pages & Domain-Isolated Leaf Sub-Pages

### Parent Menu Targets (`MENU_TARGET_META`)

| Target | Page ID | `desc` VA | `rows` VA | `events` VA | Stock Rows | `entry` VA (`ptr`) | `refresh` VA (`ptr`) | Template Row |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `photo` | `0x01A` | `0x0A028CE378` | `0x43CB4D98` | `0x43CB5630` | 50 | `0x405EDFDC` (`0x0A028E8640`) | `0x405EE3C0` (`0x0A028E8660`) | `[9]` Tone mode (`0x2C6A -> 0x2C`) |
| `video` | `0x105` | `0x0A028C1998` | `0x43ACEE70` | `0x43ACF658` | 46 | `0x4057FFAC` (`0x0A028EAB20`) | `0x40580374` (`0x0A028EAB40`) | `[9]` Hidden (`0x2FF8 -> 0x114`) |
| `custom` | `0x18A` | `0x0A028B9018` | `0x4396B1D8` | `0x4396C1A8` | 92 | `0x40526754` (`0x0A028EC150`) | `0x405270F0` (`0x0A028EC170`) | `[87]` Brightness (`0x3498 -> 0x220`); reuse hidden `[76]` (`0x3434`, cat `g`) |
| `setup` | `0x297` | `0x0A028CB858` | `0x43C366F8` | `0x43C36F90` | 50 | `0x405AAA30` (`0x0A028EEA18`) | `0x405AAD28` (`0x0A028EEA38`) | `[29]` Camera sounds (`0x3797 -> 0x2D3`) |
| `camera_sounds` | `0x2D3` | `0x0A028CCB18` | `0x43C42988` | `0x43C42A90` | 6 | `0x405B5CEC` (`0x0A028EF1E8`) | `0x405B5D70` (`0x0A028EF208`) | `[2]` Hidden shutter type (`0x39AB -> 0x2D5`, force `r10=0x2`) |

### Leaf Sub-Pages (`MENU_SUB_DOMAINS`)

| Domain | Page ID | `desc` VA | `entry` VA (`ptr`) | Stock `OK` VA | Notes |
| --- | --- | --- | --- | --- | --- |
| `photo` | `0x0BC` | `0x0A028D1618` | `0x4060B6EC` (`0x0A028EA198`) | `0x4060B700` | Overwrite `hdr` + viewport from `0x114` when active |
| `video` | `0x114` | `0x0A028C1E48` | `0x40579CE8` (`0x0A028EAE68`) | `0x40579D54` | Canonical clean list layout (`hdr=0x80001008`, `elems=0x43AD31C8`, title wid `0x07FB`) |
| `custom` | `0x23F` | `0x0A028BC8A8` | `0x40543DC4` (`0x0A028ECFD8`) | `0x40524B24` | Overwrite `hdr` + viewport from `0x114` when active |
| `setup` | `0x2D5` | `0x0A028CCBB8` | `0x405B6028` (`0x0A028EF238`) | `0x405B60AC` | Hidden shutter-sound type leaf; ideal for `shutter_sound` menu |

### Setup -> Firmware Version (`0x2EB`)

- `desc = 0x0A028CD298`, `elems = 0x43C472C0` (54 elements)
- `entry = 0x405B293C` (`entry_ptr_va = 0x0A028EFAD0`), `refresh = 0x405B339C` (`refresh_ptr_va = 0x0A028EFAF0`)
- Bottom row status widgets (zero overlap with stock `[C]` `0x1035/0x1036` or `[LF]` `0x1037/0x1038`):
  - Badge widget **`0x0CFD`**: rect `(143, 254)..(183, 290)` (`40 x 36`, left-aligned under `[C]`)
  - Status text widget **`0x105A`**: rect `(236, 262)..(652, 290)` (`416 x 28`, full-width status line)
  - Styles: `badge = 0x0208`, `text = 0x0228`; colors: `black = 0x00`, `white = 0x3A`; update-screen guard: `fw_fwver_is_update(0x0111) != 0`.

## 4. Verified UI & Font Engine APIs

| Symbol | Address | Signature / Notes |
| --- | --- | --- |
| `UI_TEXT_STORE` | `0x403FB99C` | `void (const char *text, uint32_t slot, uint32_t style)` — max 50 B, writes `STYLE_WORDS_VA (0x0A034015F8)` stride `0x18` |
| `UI_TEXT_BIND` | `0x403FF5C4` | `void (void *widget, uint32_t slot)` |
| `UI_WIDGET_SET_TEXT_MODE` | `0x403FF35C` | `void (void *widget, uint32_t mode, uint32_t id)` |
| `UI_WIDGET_SHOW` | `0x403FF38C` | `void (void *widget, uint32_t show)` |
| `UI_WIDGET_SET_FG` / `BG` | `0x403FF3C4` / `0x403FF3CC` | `void (void *widget, uint32_t idx, uint32_t color)` |
| `UI_WIDGET_CLEAR_TEXT` | `0x403FF440` | `void (void *widget)` |
| `UI_WIDGET_FIND` | `0x403A44E0` | `void *(uint32_t wid, void *wlist)` (`wlist = (uint8_t *)window + 0x18`) |
| `UI_ROW_VALUE` | `0x405186A0` | `void *(void *window, uint32_t item_id, uint32_t child_wid)` (`0x4AB0` value, `0x4AB4` badge) |
| `UI_ROW_INDEX` | `0x403B68B4` | `int32_t (void *window, uint32_t item_id)` |
| `UI_HIDE_ROW` | `0x403B9374` | `void (void *window, uint32_t row_idx, uint32_t hide)` |
| `UI_ROW_ENABLE` | `0x403FA778` | `void (void *row_widget, uint32_t disabled)` (`0=enable`, `1=disable`) |
| `UI_MENU_SET_ITEM_DISABLED` | `0x403B8EB4` | `void (void *window, uint32_t item_id, uint32_t disabled)` (bitmap range `0x27D9..0x4AA1`) |
| `UI_ENTRY_GUARD` | `0x403B5208` | `uint32_t (void)` |
| `UI_SET_CURSOR` | `0x403B709C` | `void (void *window, uint32_t item_id)` |
| `UI_SET_MARK` | `0x403B710C` | `uint64_t (void *window, uint32_t item_id, uint32_t on)` |
| `UI_EVENT_GUARD_2AE` | `0x403B90F8` | `uint32_t (void)` returns 0 |
| `UI_PARENT_GUARD` | `0x403B9100` | `uint32_t (void)` stock parent transition guard |
| `UI_PROP_GET` / `SET` | `0x403F5150` / `0x403F5154` | UI property getter / setter |
| `UI_FWVER_IS_UPDATE` | `0x403F5138` | `uint32_t (uint32_t flag_id)` |
| `UI_LANGUAGE` | `0x40336F60` | `uint32_t (void)` (0..28; EN=1, ZH_CN=8) |
| `UI_FONT_CACHE` | `0x40337454` | `uint64_t (void)` returns `0x0A03403218` |
| `UI_FONT_FACE` / `SIZE` / `ALIGN` | `0x403375AC` / `0x403376B0` / `0x40337774` | Query native Latin font metrics (`lang=1, label_id=1269`) |

## 5. Critical Z50II vs Z5 II Differences (Do NOT Mix!)

| Item | Z5 II (C1.20) | Z50II (C1.03) | Why it matters |
| --- | --- | --- | --- |
| Camera Sounds / Setup Leaf | `0x2D5` / `0x2D7` | **`0x2D3` / `0x2D5`** | Patching wrong page ID corrupts unrelated Setup sub-pages |
| Firmware Version page | `0x2ED` | **`0x2EB`** | Wrong page handler otherwise |
| Firmware Version bottom widgets | `0x0CFE` / `0x105C` | **`0x0CFD` / `0x105A`** | On Z50II `0x0CFE` is right column and `0x105C` is only 128 px wide! |
| Row value / badge widget IDs | `0x4B19` / `0x4B1D` | **`0x4AB0` / `0x4AB4`** | Right-column values & `0x18A` badge hiding silently fail if wrong |
| Custom item ID base | `0x2F95` (12181) | **`0x4B00` (19200)** | `0x2F95` collides with stock Z50II items (`0x27D9..0x4AA1` dense) |
| `0x18A` g-category hidden row | `(76, 0x344E)` | **`(76, 0x3434)`** | Required for native `g Video` title bar on `0x18A` |
| Photo template row index | `8` (48 rows) | **`9` (50 rows)** | Z50II Photo menu has 50 rows; Tone mode is index 9 |
| Setup template row index | `30` (51 rows) | **`29` (50 rows)** | Camera sounds is index 29 on Z50II |
| Reference label ID ("Video file type") | `1268` (`0x4F4`) | **`1269` (`0x4F5`)** | Used by `z502_menu_apply_font_slot` for Latin font lookup |
| Pop-back page code | `0x06E3` | **`0x06CF`** | Sub-page OK transition return code |
