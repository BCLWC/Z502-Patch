<p align="right"><a href="README.md">English</a> | <b>简体中文</b></p>

# z502-patch — Nikon Z50II (C1.03) 模块化原生菜单固件补丁套件

> **非官方开源研究项目**，与尼康公司（Nikon Corporation）或 Adobe 无任何隶属或授权关系。
> **合规声明：本仓库严禁且绝不包含任何尼康原厂固件镜像、加密/签名密钥、解密工具、绕过脚本或第三方受版权保护的二进制权重。** 详见 [NOTICE.md](NOTICE.md)。

`z502-patch` 是一套面向 **Nikon Z50II（固件 C1.03）** 的洁净室分层静态固件补丁工具链与纯只读（`0 B .data`、`0 B .bss`）AArch64 运行时，架构对标 `Wayne-u/z52-patch`。所有功能均直接集成进 **尼康机内原生菜单**，支持正常关机自动记忆（`0x0F0B` + CRC-8 校验），打包前全部经过真实 AArch64 **Unicorn 指令级仿真验证**，并输出标准 SAPLUGIN v6 差分包（`.zplugin`）。

---

## 功能一览与验证状态

| 功能模块 | 机内原生菜单入口 | 功能说明 | 验证状态 |
| --- | --- | --- | --- |
| **原生多域中英双语菜单引擎 + 固件版本状态行**（`fwver` + `menu_kit`） | `设定菜单 -> 固件版本 (0x2EB)` + 照片 (`0x01A`) / 设定 (`0x297`) / 照相机声音 (`0x2D3`) | `0x2EB` 底行显示 `[CF] Z502 C1.03 Menu`；支持按菜单域隔离的原生子页、**随系统语言自动切换简体中文 / 英文**（复用原厂 `0x403FBBC8` UTF-8→UTF-16LE 与原厂中文字体 `face=2`，零外挂字库）与动态隐藏 | **英文菜单已真机验证；简体中文双语模式已通过 Unicorn 仿真** |
| **自定义电子快门声**（`shutter_sound`） | `设定菜单 -> 照相机声音 (0x2D3 -> 0x2D5)` | 纯用户自定义 SD 卡 `.wav`（**0 内置音色**）：`默认 (Nikon)` + 最多 **8 个 SD 卡实名 `.wav` 文件**（优先扫 `CUSTOM_SOUND` 回退根目录，单页直接选、零卡顿 UI 线程按需扫描）、**独立 5 档快门音量（`1 级–5 级`）**、**切换即时试听**（静音模式自动抑制）、支持 16-bit PCM 单/双声道及 8–96 kHz 自动整数重采样、断电记忆 | **Z50II C1.03 真机已验证** |
| **C15 / C30 14-bit RAW 预拍摄 + 预拍时长扩展 (`V1.2`)**（`raw_precapture`） | `照片拍摄菜单 (0x01A -> 0x0BC)`（紧跟 `RAW 录制` 下方） | 两项原生开关：**`Pre-Release RAW`**（`ON (C15/C30 NEF)` 输出 15/30 fps 14-bit TicoRAW HE `.NEF`，含完整机内放大预览与 ACR 原生直开；`OFF` 即时恢复原厂 JPEG）+ **`Pre-Release Burst`**（`Stock 0.3/0.5/1s` / `2x: C15 2s, C30 1.5s` / `Max: C15 3s, C30 2s`，C60/C120 原厂透传），持久化至 `0x0F0B` & `0x0F20` | **A2 V1.1 核心已真机验证；V1.2 扩展时长与合体包已通过 Unicorn 仿真（待实机压测复核）** |
| **机内直出静态 JPEG 胶片颗粒（`Nikon Zf` 算法）**（`film_grain`） | `照片拍摄菜单 (0x01A -> 0x0BC)`（紧跟 `设定优化校准(HLG)` 下方） | 两项原生双语开关：**`Zf 噪点质感`**（`关闭` / `1级 (微弱)` – `6级 (最强)`）+ **`Zf 噪点尺寸`**（`小 (细)` 3×3 / `中 (标准)` 5×5 / `大 (粗)` 9×9）。洁净室纯整数银盐程序化噪声图 + `512×256` 无缝扭转环面预烘焙瓦片，仅作用 8-bit 亮度 `Y` 通道（色度 `Cb/Cr` 与 `.NEF` RAW 100% 原样零触碰），内置 Zf `[32, 223]` 暗部/高光保护拐点（纯黑/纯白绝对不变），挂接 5 处静态 JPEG 硬件编码入口（`0x40E4B7B8`，跳过 NEF 预览），关闭时零内存占用，支持防二次叠加与连拍复用，持久化至 `Word4 (0x0F4B)` | **⚠️ 未经实机测试（禁止小白刷入）；已通过 Unicorn 仿真与 QEMU 开机/菜单验证，实拍钩子待实机验收** |
| **拍照自定义真图像区域**（`photo_crop`，*实验性独立预设*） | `照片拍摄菜单 (0x01A -> 0x0BC)`（仅保留在独立 `photo_crop` 预设中；`v1.12.1-c103` 已从默认 `combo` 移除） | 实验性 ISP 裁切（XPan / 2.39:1 / 4:5），因实测体验欠佳已从默认 `combo` 移除，原厂拍照图像区域保持 100% 纯净无干扰。 | **实验性（仅独立预设，已从默认 `combo` 移除）** |
| **平滑电量百分比 / 电压 HUD**（`battery_pct`） | `设定菜单 (0x297 -> 0x2D5)`（紧跟 `电池信息` 下方） | 拍照/录像 LCD 与 EVF 四模原电池位替换为 EMA + 迟滞平滑 **`Percent (%)`**（`85%`、`100%`）或实时 **`Voltage (V)`**（`7.8V`），保留深浅背景/暖光配色与 `<6.5V` 红字低电告警；安全使用空闲文本槽 `298/299`（与 `0xC0..0xC3` 零冲突） | **上游 v18 核心已真机验证；合体包已通过 Unicorn 全链路仿真（待最终合体真机复核）** |
| **镜头实时焦距 / 对焦距离 HUD**（`lens_hud`） | `设定菜单 (0x297 -> 0x2D5)`（紧跟 `电量显示` 下方） | 双语菜单 **`镜头信息显示`**（`关闭` / `焦距 (mm)` / `对焦距离 (m)` / `焦距 + 距离`），读取 C1.03 实时镜头数据（`0x0A03413BB8`）并通过原生 `view 0x3B` HUD 实时显示（`50mm`、`16.5mm`、`0.35m`、`2.4m`、`INF`），持久化至 `Word3 (0x0F2C)` | **已通过 Unicorn 完整指令级仿真（待实机验收）** |
| **视频真画幅裁切 + 取景器纯黑遮罩**（`frame_guides`） | `视频录制菜单 (0x105 -> 0x114)`（紧跟 `视频码率` 下方） | 双语菜单 **`视频画幅裁切`**（`关闭` / `9:16 竖屏` / `2.39:1 电影` / `2.35:1 宽屏` / `1:1 正方形` / `4:5 竖幅`），仅在**视频取景**（`view 0x17/0x18`，拍照模式绝不遮挡）绘制纯黑上下/左右遮罩 + 1px 细白内框，**H.265 与 H.264 同步写入 Wave521C 硬件裁剪窗**（`pop+0xD0..0xDC` → 寄存器 `0x134`/`0x138`），并同步写入 `.MOV`/`.MP4` `tkhd` 显示宽高（`x19+0x518/+0x51C`），持久化至 `Word3 (0x0F2C)` | **已通过 Unicorn 完整指令级仿真（待实机验收）** |
| **机内直查真实快门次数**（`fwver`） | `设定菜单 -> 固件版本 (0x2EB)` | 调用原厂 EXIF `0x00A7` 快门计数器接口（`0x40E9190C(0x4905)`），在固件版本页底行直接显示累计释放次数（`[CF] Z502 C1.03 Menu \| SC:12345`） | **已通过 Unicorn 完整指令级仿真（待实机验收）** |
| **EXPEED 7 AI 对焦模型热切换**（`ai_models`） | `照片拍摄菜单 (0x01A -> 0x0BC)`（紧跟 `AF/MF 侦测对象选项` 下方） | 两项双语菜单：**`鸟类检测模型`**（`原厂` / `优化 V4` / `优化 V3` / `优化 V2` / `优化 V3 CAL`）+ **`其他检测模型`**（`原厂` / `全部优化` / `仅动物` / `仅飞机` / `人物 + 车辆`）。从用户自行放置的 SD 卡 `A:\AI_MODELS\`（或根目录 `A:\`）读取 `Z8M1`/原始 `PCNNP` 权重，经 CRC32 白名单 + 命令头校验 + `MTX_IPUSVC` 互斥锁在线热替换，随时一键切回原厂只读 ROM，持久化至 `0x0F20`（零绑定第三方权重） | **已通过 Unicorn 完整指令级仿真（待实机验收）** |
| **多人脸优先对焦 + 机内 VIP 人脸注册识别**（`face_priority`，*实验性独立预设*） | `照片拍摄菜单 (0x01A -> 0x0BC)`（仅保留在独立 `face_priority` 预设中；`v1.9.4-c103` 已从默认 `combo` 移除） | **`人脸优先`** + **`注册人脸`**（`Z8L5` + `Z8FA` INT8 识别）。因实测稳定性尚未达日常标准，已从 `combo` 移除，待后续研究更高分辨率 CV 帧；尼康原厂方向键人脸切换 100% 完整保留。 | **实验性（仅独立预设，已从默认 `combo` 移除）** |
| **视频竖拍记录方向**（`video_orient`） | `视频录制菜单 (0x105 -> 0x114)`（紧跟 `帧尺寸/帧速率` 下方） | 双语菜单 **`视频记录方向`**（`关闭 (默认横屏)` / `自动 (跟随重力)` / `竖拍 90° (手柄向下)` / `竖拍 270° (手柄向上)` / `旋转 180°`）。挂接 MP4/MOV 视频轨 `tkhd` 36 字节旋转矩阵（`0x40CF1E7C`），自动档复用原厂重力姿态三连读（`0x40C8BFA0 -> 0x40C8BC4C -> 0x40E9C0C4`），零转码、零画质损失，手机/剪映/PR/小红书/抖音原生竖屏直出 | **已通过 Unicorn 完整指令级仿真（待实机验收）** |
| **200 Hz 硬件陀螺仪 + 自动去零飘 + `.MOV` 直嵌 / `.gcsv` 导出**（`gyro_gcsv`） | `视频录制菜单 (0x105 -> 0x114)`（紧跟 `视频记录方向` 下方） | 四档双语菜单 **`Gyroflow 数据`**（`关闭` / `内嵌视频 (.MOV)` / `独立文件 (.gcsv)` / `双份记录`）。唤醒 Z50II 隐藏的 **InvenSense `ICM-42605` 6 轴 IMU** 200 Hz 硬件 FIFO（实测 `200.67 Hz`、0 丢包、`INTF_CONFIG0=0x22`），内置 0.5 s 静止窗自动去零飘，支持无损在 `.MOV`/`.MP4` 末尾追加标准 **Gyroflow Protobuf (`gpmd`)** 轨道（0 字节改动原片、机内回放正常、Gyroflow 1.7.1+ 拖入视频自动识别）及 `.gcsv` 旁车文件，持久化至 `0x0F20` bits `11..12` | **200 Hz 硬件采样与 `.gcsv` 已 Z50II C1.03 真机验证；自动去零飘与 `.MOV` Protobuf 直嵌已通过 Unicorn 全链路仿真（待真机验收）** |
| **视频自定义码率调节**（`video_bitrate`） | `视频录制菜单 (0x105 -> 0x114)`（紧跟 `Gyroflow 数据` 下方） | 六档双语菜单 **`视频码率`**（`默认 (1.0x)` / `低码率 (0.5x)` / `轻量 (0.75x)` / `高画质 (1.25x)` / `超高 (1.5x)` / `最高 (2.0x)`）。挂接 Wave5 编码器唯一入口 `VPU_EncOpen -> CheckEncOpenParam`（`0x40C44D8C`），支持全部 H.265 10-bit（N-Log/HLG/SDR）/ 8-bit 与 H.264 模式，600 Mbps 安全封顶 + 校验失败自动回退原厂码率保护，持久化至 `Word3 (0x0F2C)` | **已通过 Unicorn 完整指令级仿真（待实机验收）** |

---

## 预编译发布包（推荐稳定版：`v1.12.2-c103`）

`releases/` 下各版本的 `.zplugin` 均为纯差分 SAPLUGIN v6 包，**包含 0 字节未修改的原厂尼康固件与 0 字节第三方模型权重**，全部由本仓库 `AGPL-3.0-or-later` 洁净室源码编译生成：

- **[`releases/v1.13.0-c103-alpha/`](releases/v1.13.0-c103-alpha/RELEASE-README.md)（实验测试版 / Pre-release — ⚠️ 未经实机测试，禁止小白刷入）**：
  - `Z50II-C103-combo.zplugin`（`116,525 B`）：新增 `film_grain`（Nikon Zf 胶片颗粒，纯亮度 `Y` 通道 + `Word4` 持久化）并精简 `shutter_sound`（移除全部内置音色与 `SD Sounds 6-14` 子菜单，仅保留最多 8 个用户 SD `.wav`）。**目前仅完成 Unicorn 仿真与 QEMU 开机/菜单 UI 验证，核心静态 JPEG 拍摄钩子尚未在真实 Z50II 实机测试，普通用户/小白请勿刷入，请继续使用稳定版 `v1.12.2-c103`。**
- **[`releases/v1.12.2-c103/`](releases/v1.12.2-c103/RELEASE-README.md)（推荐稳定版 — 全库深度审查加固版，九合一全绿 16/16 测试）**：
  - `Z50II-C103-combo.zplugin`（`128,596 B`）：修正 Wave521C 硬件裁剪偏移（`pop+0xD0..0xDC`，H.265 & H.264 真正无失真裁切不压扁）、彻底消除 `0x2EB` 固件版本页与 `ai_other` 的文字槽冲突（改用独立保留槽 `294/295` + 编译期防撞检查）、陀螺仪 `.MOV` 直嵌升级 `DCACHE_CIVAC` + 64 位流式盒解析（长视频与 EOF-`moov` 全兼容）、视频黑条遮罩限定视频模式不遮拍照、持久化升级 `ldaxr/stlxr` 原子写及中英热切换修复。
- **[`releases/v1.12.1-c103/`](releases/v1.12.1-c103/RELEASE-README.md)**：精简九合一（移除实验性 `photo_crop`，`Z50II-C103-combo.zplugin` `127,030 B`）。
- **[`releases/v1.12.0-c103/`](releases/v1.12.0-c103/RELEASE-README.md)**：实验性十合一（含 `photo_crop`，`Z50II-C103-combo.zplugin` `131,442 B`）。
- **[`releases/v1.11.0-c103/`](releases/v1.11.0-c103/RELEASE-README.md)**：视频真画幅裁切 + 纯黑取景遮罩（`Z50II-C103-combo.zplugin` `126,982 B`）。
- **[`releases/v1.10.0-c103/`](releases/v1.10.0-c103/RELEASE-README.md)**：九合一显示与秒开机升级（`Z50II-C103-combo.zplugin` `126,101 B`）。
- **[`releases/v1.9.4-c103/`](releases/v1.9.4-c103/RELEASE-README.md)**：精简秒开机七合一（`Z50II-C103-combo.zplugin` `118,167 B`）。
- **[`releases/v1.9.3-c103/`](releases/v1.9.3-c103/RELEASE-README.md)**：秒开机热修 + 实验性八合一（`Z50II-C103-combo.zplugin` `146,205 B`、`Z50II-C103-face_priority.zplugin` `38,378 B`）。
- **[`releases/v1.9.2-c103/`](releases/v1.9.2-c103/RELEASE-README.md)**：仿 Z8 按快门拍照即录入 VIP 人脸 + 尺寸质量门控（`Z50II-C103-combo.zplugin` `146,012 B`）。
- **[`releases/v1.9.1-c103/`](releases/v1.9.1-c103/RELEASE-README.md)**：防发飘 4 帧防抖 + 18 帧冷却 + 方向键切人 30 帧宽限期热修（`Z50II-C103-combo.zplugin` `145,690 B`）。
- **[`releases/v1.9.0-c103/`](releases/v1.9.0-c103/RELEASE-README.md)**：首发机内 VIP 人脸注册与识别对焦（`Z50II-C103-combo.zplugin` `145,370 B`）。
- **[`releases/v1.8.1-c103/`](releases/v1.8.1-c103/RELEASE-README.md)**：真机已验证 `SubjectSelectService` 多人脸优先热修版（`Z50II-C103-combo.zplugin` `128,290 B`）。
- **[`releases/v1.8.0-c103/`](releases/v1.8.0-c103/RELEASE-README.md)**：首发实时 CV 帧探针（已真机验证 176×118 YUV444，`Z50II-C103-combo.zplugin` `127,853 B`）。
- **[`releases/v1.7.0-c103/`](releases/v1.7.0-c103/RELEASE-README.md)**：新增 H.265/H.264 视频自定义码率六档调节 `0.5x–2.0x`（`Z50II-C103-combo.zplugin` `118,038 B`）。
- **[`releases/v1.6.0-c103/`](releases/v1.6.0-c103/RELEASE-README.md)**：陀螺仪完全体（自动去零飘 + 无损直嵌 `.MOV` Protobuf 轨道，`Z50II-C103-combo.zplugin` `114,396 B`）。
- **[`releases/v1.5.1-c103/`](releases/v1.5.1-c103/RELEASE-README.md)**：真机已验证 200.67 Hz `.gcsv` 采样版（`Z50II-C103-combo.zplugin` `104,484 B`）。
- **[`releases/v1.5.0-c103/`](releases/v1.5.0-c103/RELEASE-README.md)**：首发隐藏 `ICM-42605` 200 Hz 陀螺仪模块 + 菜单槽位扩容至 23 项。
- **[`releases/v1.4.1-c103/`](releases/v1.4.1-c103/RELEASE-README.md)**：真机热修版（修复 AI 模型池上限回退 + 动态 SD 探测 + 全机中文字库 0 缺字，`Z50II-C103-combo.zplugin` `97,726 B`）。
- **[`releases/v1.4.0-c103/`](releases/v1.4.0-c103/RELEASE-README.md)**：首发五合一合体包（新增视频竖拍记录方向）。
- **[`releases/v1.3.0-c103/`](releases/v1.3.0-c103/RELEASE-README.md)**：四合一合体包（新增 EXPEED 7 AI 对焦模型热切换，`Z50II-C103-combo.zplugin` `88,236 B`）。
- **[`releases/v1.2.0-c103/`](releases/v1.2.0-c103/RELEASE-README.md)**：原生菜单自动汉化版（`Z50II-C103-combo.zplugin` `76,340 B` + `Z50II-C103-shutter_sound.zplugin` `49,801 B`）。
- **[`releases/v1.1.0-c103/`](releases/v1.1.0-c103/RELEASE-README.md)**：256 KiB 代码洞扩容 + `Word2 (0x0F20)` 持久化 + V1.2 `Pre-Release Burst` 预拍时长三档开关（英文菜单，`Z50II-C103-combo.zplugin` `74,892 B`）。
- **[`releases/v1.0.0-c103/`](releases/v1.0.0-c103/RELEASE-README.md)**：首发版本（`Z50II-C103-shutter_sound.zplugin` `48,297 B` 真机已验证 + `Z50II-C103-combo.zplugin` `70,508 B`）。

---

## 刷写教程与安全注意事项

> [!CAUTION]
> **刷写前请务必逐条阅读以下安全须知：**
> 1. **严格核对机型与固件版本**：仅适用于 **Nikon Z50II 原厂固件 C1.03**。切勿刷入其他机型或其他固件版本！
> 2. **严禁叠包刷入（极其重要）**：在已有插件生效时直接覆盖刷入新 `.zplugin` 可能导致死机或无法开机。**每次刷入任何新包前，必须先在 ZFlashKit 中点 `Revert` 还原回干净原厂态（`state=empty`）！**
> 3. **保持电量充足**：刷写与还原过程中请确保相机电量 > 50%，切勿中途断电或拔线。
> 4. **测试前务必拔掉 USB 线**：连着电脑（尤其是 macOS）USB/PTP 时，尼康相机会锁定快门无法拍照。刷完后请先关机、**拔掉 USB 线**，再开机测试菜单与拍摄。
> 5. **风险自担**：修改 SPI NOR 闪存在任何情况下都存在设备故障、丢数据或影响官方保修的风险，详情见 [NOTICE.md](NOTICE.md)。

### 刷写步骤（使用 ZFlashKit / SAPP）

1. **确认固件版本**：开机进入 `设定菜单 -> 固件版本`，确认当前版本为 **`C 1.03`**。
2. **准备刷写工具**：前往外部开源工具 [ZFlashKit](https://github.com/AnyZcam/ZFlashKit)（`anyz.cam`）按其官方文档准备好刷写环境。
3. **先还原干净态（必做）**：
   - 将 Z50II 连接至 ZFlashKit。
   - 若相机此前刷过任何补丁，**务必先点击 `Revert`**，等待还原完成并确认插件状态为空（`empty`）。
4. **刷入 `.zplugin`**：
   - 选择最新版 `Z50II-C103-combo.zplugin`（九合一全功能版）。
   - 建议先核对 [`releases/v1.12.2-c103/SHA256SUMS.txt`](releases/v1.12.2-c103/SHA256SUMS.txt) 中的 SHA-256 校验值。
   - 在 ZFlashKit 中刷入并等待回读校验 100% 通过。
5. **拔线重启验收**：
   - 关闭相机，**拔掉 USB 数据线**，重新开机。
   - 进入 `设定菜单 -> 固件版本`，底部应出现 **`[CF] Z502 C1.03 Menu`**，表示补丁已正常运行。

### SD 卡自定义快门声使用说明

1. 在 SD 卡根目录新建文件夹 **`CUSTOM_SOUND`**（即 `SD卡/CUSTOM_SOUND/`）。*（若未创建该文件夹或里面没有 `.wav` 文件，相机会自动回退扫描 SD 卡根目录。）*
2. 将最多 **8 个标准 PCM `.wav` 音频文件** 放入 `CUSTOM_SOUND/`：
   - 支持格式：**16-bit 无压缩 PCM**、**单声道或双声道**、采样率 **8 kHz – 96 kHz**（机内自动整数重采样为 48 kHz 立体声，单文件有效长度最长约 1.02 秒）。
   - 自动忽略 macOS 生成的 `._*.wav` 隐藏文件及子文件夹。
   - 建议使用简短英文/数字文件名（如 `M11.wav`、`Hasselblad.wav`、`Nikon_F3.wav`），机内菜单将直接显示真实文件名！
3. 进入相机 **`设定菜单 -> 照相机声音`**：
   - **`自定义快门声`**：选择 `默认 (Nikon)`（默认零内存/零卡顿开销）或 SD 卡内最多 8 个实名 WAV（确认后立即试听 1 声；静音摄影开启时自动静默）。
   - **`快门声量`**：独立 5 档快门音量（`1 级` – `5 级 (最大)`），调节后即时试听。

### 预拍摄 RAW 与电量 HUD 使用说明（`combo` 三合一包）

- **Pre-Release RAW**：进入 **`照片拍摄菜单 -> Pre-Release RAW`**（紧跟在 `RAW 录制` 下方），默认 **`ON (C15/C30 NEF)`**。将释放模式切至 **`C15`** 或 **`C30`**（并在自定义菜单 `d3` 开启预拍摄释放），拍摄即输出 14-bit HE `.NEF`（支持机内正常放大与 Adobe Camera Raw 直开）；切至 **`OFF (Stock JPEG)`** 立刻恢复原厂 JPEG。
- **Battery HUD**：拍照与录像的 LCD / EVF 原电池图标位默认显示平滑百分比（` 85%`、`100%`）。进入 **`设定菜单 -> Battery HUD`**（紧跟在 `电池信息` 下方）可在 **`Percent (%)`** 与 **`Voltage (V)`** 之间一键切换。
- **断电记忆**：以上全部设置均复用原厂正常关机写入流程（设置槽 `0x0F0B` + CRC-8），正常开关机即可持久保存。

### EXPEED 7 AI 对焦模型热切换使用说明（`combo` / `ai_models`）

> 本仓库与 `.zplugin` **不包含任何第三方模型权重文件**。请自行从开源社区（如 `YCX81/expeed7-models` 的 `optimized_models/ipu/`）获取所需 `.BIN` 文件：

1. 在 SD 卡根目录新建文件夹 **`AI_MODELS`**（即 `SD卡/AI_MODELS/`，也可直接放根目录 `SD卡/` 兜底），按需拷入：
   - 鸟类：`PCNNP744_V4.BIN`（日常均衡）、`PCNNP744_V3.BIN`（密林遮挡）、`PCNNP744_V2.BIN`（天空飞鸟）、`PCNNP744_V3_CAL.BIN`（校准版）
   - 其他对象：`PCNNP740.BIN`（动物）、`PCNNP754.BIN`（飞机）、`PCNNP700.BIN`（人物）、`PCNNP750.BIN`（车辆）
2. 进入相机 **`照片拍摄菜单`**（紧跟 `AF/MF 侦测对象选项` 下方）：
   - **`鸟类检测模型`**：随时在线切换 `原厂` / `优化 V4` / `优化 V3` / `优化 V2` / `优化 V3 CAL`。
   - **`其他检测模型`**：随时在线切换 `原厂` / `全部优化` / `仅动物` / `仅飞机` / `人物 + 车辆`。
3. 选定后约 0.1–0.5 秒内在后台互斥锁保护下完成热替换（无需重启相机）；若 SD 卡缺少对应文件或校验失败，菜单会自动安全回退为 `原厂`，不会写入损坏数据。选择 `原厂` 时直接从只读 ROM 瞬间还原，无需插卡。

### VIP 人脸注册识别使用说明（`combo` / `face_priority`）

> 本仓库不包含任何模型权重。请自行从 [`YCX81/expeed7-models`](https://github.com/YCX81/expeed7-models) 的 `optimized_models/arm64/` 下载 `FACEMDL_A1A.BIN`（必需）和 `LAND5MDL.BIN`（推荐）。

1. 拷到 `SD卡/FACE_VIP/`（`SD卡/AI_MODELS/` 或根目录也可）。
2. 进入 `照片拍摄菜单 -> 注册人脸 -> 录入 1号`，退回取景画面对准主角、**按下快门拍一张照**（听到提示音即成功；同一编号可重复拍最多 3 张不同角度/光线）。
3. 把 `人脸优先` 设为 `注册人脸优先`：画面里出现已注册的人时，对焦框自动锁定他（1号 > 2号 > …），方向键手动切人依然优先。
4. 也可以在电脑上用照片录入：`python3 tools/z502_vip_enroll.py enroll --gallery VIP_GAL.BIN --model FACEMDL_A1A.BIN --slot 1 --photo face.jpg`。

### 卸载与恢复原厂

- 连接 ZFlashKit 点击 **`Revert`** 即可一键彻底恢复原厂固件。
- 本项目全程不修改相机 Bootloader，如遇异常均可按 ZFlashKit 官方恢复流程执行 `Revert` 还原。

---

## 本地从源码构建

### 环境要求

- Python 3.10+（运行 Unicorn 指令仿真测试需安装 `unicorn` 与 `capstone`）
- 支持 `--target=aarch64-none-elf` 的 `clang`
- `rust-lld` 或 `ld.lld`（若不在 `PATH` 可通过 `$Z502_LLD` 指定）
- 使用者**自行合法备妥**的 Z50II C1.03 原厂 EG 镜像（`eg2295_0103d0.bi`，`80,017,781 B`，SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8`）。**本仓库不提供任何原厂固件或密钥。**

### 构建与测试命令

```bash
export Z502_STOCK_EG=/path/to/eg2295_0103d0.bi

# 查看全部模块与预设
python3 patch.py --list

# 校验原厂 EG 指纹与挂点前像
python3 patch.py --check

# 构建三合一合体包（快门声 Pro + 预拍摄 RAW + 电量 HUD）
python3 patch.py --preset combo --build

# 单独构建某个预设：shutter_sound | raw_precapture | battery_pct | gate_only
python3 patch.py --preset shutter_sound --build

# 运行全套 8 组离线 + Unicorn 仿真测试
python3 tests/test_framework.py
python3 tests/test_menu_catalog.py
python3 tests/test_menu_kit.py
python3 tests/test_shutter_sound.py
python3 tests/test_raw_precapture.py
python3 tests/test_battery_pct.py
python3 tests/test_gate_unicorn.py
python3 tests/test_loader.py
```

---

## 致谢与合规声明

- 本项目基于 **`AGPL-3.0-or-later`** 开源（见 [LICENSE](LICENSE)）。
- 完整合规声明、反规避法律边界以及上游开源致谢（`Wayne-u/z52-patch`、`Z50IItset/z502-precapture-c103`、`AnyZcam/ZFlashKit`、`RdWing/z63patch`、`PIPA12344/z8-card-wav`、`QHXWL/zf-burst-precapture`、`Make-Z63-Great-Again/Z63-Ultra`、`Ran-ying`、`XinmiaoZhao/NikonFirmwarePatch` 等）请查阅 **[NOTICE.md](NOTICE.md)**。
