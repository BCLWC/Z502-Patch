# Z50II C1.03 自定义电子快门声与 SD 卡 WAV（`shutter_sound`）真机验收记录

> 状态：**已真机验证通过（2026-12-23）** — 独立快门音量 1–5、最多 14 个 SD 卡实名 WAV（双分页自动隐藏）、选完即刻试听（静音抑制）、流畅无卡顿、正常拍照与断电记忆。
> 注意：连着 macOS USB/PTP 时机内会锁快门，拔掉 USB 后正常拍摄。

## 最新真机验收版本（Pro 版：独立音量 + 14 个实名 SD WAV + 即时试听）
- 构建包：[Z50II-C103-shutter_sound.zplugin](../../build/shutter_sound/Z50II-C103-shutter_sound.zplugin)（48,297 B，纯只读 `.data=0, .bss=0`，SHA-256 `b1f9e3ae641894c59b6b0ede0856f155e4821fff66f7da6fef634185d9c183dc`）
- 底层地基：
  - 10 Hz 原生 `CaptureService` 周期挂点 `0x40f871e0 -> 0x40fab900`（零共享 `CyclicTimer` 触碰）
  - `0x40161168` 早期启动/暖唤醒 204 B 清零（`TEXT_INIT` 空闲槽 `0xC0..0xC3`）
  - `0x0F0B` 持久化扩展：5-bit 音色模式（bits 2..3 + bits 5..7，覆盖 4 内置 + 14 SD WAV）+ 3-bit 独立快门音量（bits 8..10，Level 1–5）；bits 11..12 仍保留空闲
- 原生 UI 集成（`设定菜单 -> 照相机声音 (0x2D3 -> 0x2D5)` 3 项原生菜单 + `0x2EB` 固件版本底行）：
  1. `Shutter Sound`（`0x4B00`，槽 280/281）：4 档内置（`Stock / Leica M / Classic DSLR / Film SLR`）+ SD 卡第 1–5 个真实 WAV 文件名（主行右侧同时支持展示分页 2 的生效文件名）
  2. `SD Sounds 6-14`（`0x4B0A`，槽 282/283）：`is_visible_fn` 自动隐藏（≤ 5 个 WAV 时隐藏，6–14 个时显示第 6–14 个实名 WAV）
  3. `Shutter Volume`（`0x4B14`，槽 284/285）：`Level 1..Level 5 (Max)`，同步 `SND_SHUTTER_VOL_VA (0x0A03A20254)`
  - 即时试听：通过原厂快门 PCM 槽接口 `0x40E2C590(6, 1, NULL)`（单次播放）在切换非原厂音色或音量时触发 1 次试播，静音模式自动抑制
- SD 卡 WAV 关键硬件要点（2026-12-23 实机定位修复）：
  - 目录遍历：`0x402E5F4C / 0x402E5FFC / 0x402E604C`，优先扫描 `A:\CUSTOM_SOUND`，回退 `A:\`，过滤文件夹和 macOS `._*.wav`
  - 零卡顿架构：目录扫描与 WAV 加载仅在 UI 线程 `on_open` / `on_pick` 一次性执行，不在 `CaptureService` 10 Hz 任务里做持续 SD 轮询
  - DMA 一致性：`FILE_READ` / `DIR_NEXT` 前后执行 `DC CIVAC`，PCM 长度向上对齐 `192 B`（1 ms Audio Manager DMA 边界），支持 16-bit PCM 单/双声道及 8~96 kHz 纯整数线性重采样至 48 kHz 立体声（最长 192 KiB ≈ 1.02 s）

## 历史里程碑快照
- **2026-12-23 动态实名 WAV 初版**：43,433 B（SHA-256 `99d59a513d60de695f8c533f63a8d008d6e104a80cdacde849123eff3812a038`），4 内置 + 最多 5 个 SD 卡实名 WAV。
- **2026-12-23 原生菜单首通版**：33,873 B（SHA-256 `b54ff73a84e0a2b7cbb139a4bd699da95b46ab888aaf1fbc4ea37d848981c886`），`0x2EB` 固件版本行 + `0x2D3 -> 0x2D5` 原生菜单首通。
- **2026-12-23 初版快捷键探针**：29,076 B（SHA-256 `575eebb6fe75032750b7b87e881c5e5d185008a8a8370d48b238609ab80d0327`），真机验证 `ticks` 10.0 Hz（`slot=native, err=0`）。
