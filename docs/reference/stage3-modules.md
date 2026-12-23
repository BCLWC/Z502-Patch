# 阶段 3 原型（已归档/禁用）：SD 动态补丁契约与加载流程

> **已归档，不是当前实现。** 该原型在真机加载心跳模块时造成按键失效和严重卡顿。
> 默认 `base` 已恢复为阶段 2 validation-only，阶段 3 原型源码在
> `runtime/experimental/`，不得编译或刷入。后续阶段 3 将按 z52-patch 的固定内存、
> 固定 Loader 状态、无堆加载模型重新设计。

> 状态：离线实现 + Unicorn 测试全通过（2026-12-22）。**未真机验证**（`hardware_verified=false`）。
> 依赖：`docs/reference/memory-map.md`（RAM 全禁执行 → 别名映射；空闲 L1 槽 0x029）。

## 1. 总览
- 常驻 Loader（NOR，base 包内）每秒探测 `A:\Z50II\WL.PATCH`；
- 校验通过（40 B 头 + CRC32）后走**加载路径**：
  1. 原厂堆分配 3 块：负载缓冲（=payload_len）、别名表页（12 KiB，3 页 4 KiB：L2+L3a+L3b）、API 块（256 B）；
  2. 重新打开文件，整读负载进缓冲，再算一次 CRC32（双读防中间变化）；
  3. 校验 32 B 模块头；
  4. 建只读可执行别名映射（见 §3）；
  5. `dc cvac` 清 D-cache + `ic ialluis` 清 I-cache（`0x40160478` 原厂先例）+ `dsb sy; isb`；
  6. 经别名 VA 调用模块 `init(&api)`；
  7. 返回 0 → `LDIAG_F_LOADED`，此后每个 tick 分发模块回调（20 Hz）；返回非 0 → 全部回滚，`ERROR(12)`，`LDIAG_F_ABANDON`（本次开机不再重试）。
- 任何失败（堆分配失败=9、别名失败=10、模块头错=11、init 失败=12）都：卸别名 → 释放 3 块堆 → 记状态 → 放弃。
- `WL.SKIP` / 状态机（NONE/PATCH_OK/SKIPPED/ERROR）与阶段 2 相同；冷启动 `boot_clear` 后一切重来。

## 2. WL.PATCH v1 负载 = 模块（32 B 头 + PIC 代码）
| 偏移 | 类型 | 字段 | 约束 |
|---|---|---|---|
| +0x00 | u64 | magic | `"Z502MD\0"`（LE `0x00444D3230355A`）|
| +0x08 | u32 | module_abi | = 1 |
| +0x0C | u32 | header_size | = 32 |
| +0x10 | u32 | entry_rva | init() 在负载内的偏移；32 ≤ rva < payload_len，4 对齐 |
| +0x14 | u32 | flags | 保留（Loader 忽略）|
| +0x18 | u32×3 | reserved | — |
| +0x20 | … | 代码/数据 | 以基址 0 链接；**必须 PIC**；运行于别名 VA（只读）|

模块规则（违反即加载失败或运行异常）：
- **位置无关**：运行 VA 每次开机由堆地址决定；只允许 PC 相对寻址；
- **无可写静态**：映像页映射为只读；所有可变状态经 `api->heap_alloc` 取得；
- **只经 api 调用固件**：不允许直接 BL 到固件地址；
- `init` 返回 0 = 成功；非 0 = 放弃加载（值记入 `diag.module_result`）。

## 3. 只读可执行别名映射（z502_alias.c）
- 读 `0x0a028001a8` 得 TTBR0（L1 表）；校验：4 KiB 对齐、落在 RAM 窗口 `[0x0a00000000,0x0b00000000)`；
- 校验 L1 槽 `0x029`（VA `0x0a40000000..0x0a7fffffff`）当前为 0，非 0 → `ERR_OCCUPIED`；
- 表页来自堆块（需整页对齐：块内 +0x0000=保留、+0x1000=L3a、+0x2000=L3b…实际布局：块+0x0000 为 L2，+0x1000/+0x2000 为 L3）；
- 负载的每个 4 KiB 页建 L3 项：`PA | 0x78D` = attr3(Normal WB) + SH=ISH + AP=EL1 只读 + AF=1 + PXN=0 + UXN=0 + 有效；
- L2 项 = 对应 L3 表地址 | 3（表描述符）；
- 写 L1 槽 = L2 表地址 | 3，然后 `dsb ishst; tlbi vmalle1is; dsb ish; isb`（原厂 `0x401605a0` 先例）；
- **别名 VA 公式**：`alias_va(va) = 0x0a40000000 + (va & 0x3FFFF000) + (va & 0xFFF)`（保留 L2/L3 索引与页内偏移；工作 RAM 区恒等映射，PA=VA）；
- 卸载：L1 槽清 0 + 同样屏障；仅在 `LDIAG_F_ALIAS_ON` 时执行，且 TTBR 变量不可信时绝不写。
- **不修改任何原厂已映射页的权限。**

## 4. 模块 API（`z502_api_t`，0x80 B，abi=1）
| 偏移 | 字段 |
|---|---|
| +0x00 | abi_version=1, struct_size=0x80, loader_id=`0x5A320001`, max_ticks=4 |
| +0x10 | gate（门状态块指针，ABI v3）|
| +0x18 | diag（Loader 诊断块指针）|
| +0x20 | `int register_tick(void (*fn)(void*), void *arg)` — 最多 4 个，20 Hz 分发 |
| +0x28 | `void set_state_va(void *p)` — 模块状态指针，写入 diag（探针可读）|
| +0x30 / +0x38 | `heap_alloc(bytes, pool)` / `heap_free(p)`（原厂 `0x40d31130`/`0x40d31170`）|
| +0x40..+0x50 | `fs_open/fs_read/fs_close`（原厂文件 API）|
| +0x58 | `dcache_civac(va, len)`（`dc cvac` 循环 + `dsb ish`）|
| +0x60 | reserved[4]（必须为 0）|

## 5. Loader 诊断块（探针读数用）
- 固定地址 `FW_LOADER_DIAG_VA = 0x0a0340bf5b`（TEXT_INIT 备用槽 0xC1，51 B，原厂不写），48 B 结构：
  - +0x00 magic `"ZLD1"`(0x31444C5A)，+0x04 abi=1，+0x06 struct_size=48，+0x08 flags（bit0 LOADED，bit1 ABANDON，bit2 ALIAS_ON）；
  - +0x10 payload_va（堆缓冲），+0x18 api_va，+0x20 module_state_va（模块 set_state_va 设置）；
  - +0x28 module_ticks（分发轮数），+0x2C module_result（init 返回值/错误细节）。
- 硬件判定：冷启动后 magic=ZLD1、flags bit0=1、module_ticks 随时间增长、模块计数器（module_state_va 处 u32）≈ 20/s 增长、拍照正常。

## 6. 离线验证（Unicorn，tests/test_loader_stage3.py）
- S1 真模块：加载→别名描述符逐项核对（L1/L2/L3 值、页属性 0x78D）→ init 经别名执行 → 注册表正确；
- S2 init 返回 7：ERROR 12、别名卸载、3 分配 3 释放、ABANDON、不再 I/O；
- S3 堆 NULL：ERROR 9、零分配；
- S4 别名槽被占（0xDEAD0003）：ERROR 10、外来表项原样保留、全部释放；
- S5 无模块头：ERROR 11、释放；
- S6 坏 CRC：探测期即拒（ERROR 7）、零堆活动。
- 已知仿真器局限：本环境 Unicorn 跨 `emu_start` 执行别名页代码会在第二条指令处停止，故模块 tick 的**实跑**留给硬件验证（诊断块 module_ticks + 模块计数器即为此设计）。

## 7. 硬件测试计划（需用户确认后执行）
- 包：`build/base/Z50II-C103-base.zplugin`（7557 B，sha256 `88c106a5…8b8d`，result `3bb2167f…7a53`，payload 7115 B）；
- 步骤 1：刷 base（无卡文件）→ 冷启动 → 探针读门状态 + 诊断块：预期 aux0=0、diag magic=ZLD1、flags=0（无补丁）；
- 步骤 2：卡放 `WL_MODULE.PATCH`（276 B，sha256 `eb83b6db…24214`）→ 冷启动 → 预期 aux0=0x00000001、diag flags bit0=1、module_ticks 增长、模块计数器 ≈20/s、拍照正常；
- 步骤 3：卡放坏 CRC → 预期 ERROR 7（阶段 2 已证，回归）；
- 恢复：SAPP/Revert 原厂；卡上无文件即全原厂行为；任一异常先拔卡冷启动。
