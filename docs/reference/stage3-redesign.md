# 阶段 3 重设计约束（对齐 z52-patch）

> **2026-12-22 真机负面结果：候选区 `0x408d0000 / RW 0xa162d0000` 不可用。**
> 安装 fixed-memory Loader v2 后，Gate ticks 停在 1、`aux0/aux1` 从未发布，系统在首次
> `loader_v2_tick` 进入状态页初始化时停住；尚未开始读取 `WL2.PATCH`。这证明“静态零填充、
> 页表 AP=RW、静态无引用”仍不足以证明运行期可写/空闲，该区域可能被原厂运行期作为数据
> 或受保护副本使用。`loader_v2` 已从预设/registry 禁用，相关文件仅作为失败证据保留。
> 在完成运行期写入所有权证明前，不得再次使用该候选区或类似推导。
>
> **第二次真机负面结果：CyclicTimer 内直接 `mrs TTBR0_EL1` 也不可用。**
> 2,923 B 静态探针仅执行 `mrs ttbr0_el1/mpidr_el1` 并写 Gate aux，但同样出现 ticks 停在 1、
> aux=0。表明该读取在当前异常级别/虚拟化配置下被捕获或属于不安全上下文。该探针已禁用。

> 状态：设计阶段。旧原型在 `runtime/experimental/`，不得编译或刷入。
> 默认构建已经恢复为阶段 2 validation-only。

## 1. 为什么重写而不是继续旧原型

旧原型把 payload、API 表和自建页表都放进原厂堆，并在 20 Hz 周期回调里完成：

1. 多次 heap alloc
2. SD 二次读取
3. 动态写 L1/L2/L3
4. `tlbi vmalle1is`
5. cache 同步
6. 模块 init 和 tick

这与 z52-patch 的成熟 Loader 模型结构性不同。z52 使用固定内存布局和固定 Loader RAM，
Loader 本身完全不调用堆；模块有独立 `.text/.rodata` 与 `.data/.bss` 区，基于
`loader_id + manifest` 严格配对。

旧原型在真机加载心跳模块时出现按键失效和严重卡顿。拔掉补丁卡后恢复。
事故记录见 `stage3-incident.md`。根因尚未定案，不能把“堆上下文”当作已证实结论。

## 2. 从 z52 继承的硬性原则

### 2.1 固定 Loader 状态

- Loader 状态、tick 表、hook 表、API 表都必须位于固定保留 RAM，不能放堆。
- 状态结构固定 magic、ABI、struct_size、loader_id、loaded、done、last_status、errors。
- 早期启动在单线程阶段清零全部 Loader 状态，防止暖唤醒复用旧函数指针。
- 只有完整校验和 init 成功后才发布 `loaded=1`。
- 加载过程有原子 `load_in_progress` 保护，不能被另一任务重入。

### 2.2 固定双视图内存

- 模块执行地址必须是固定 ROX VA。
- Loader 只通过对应的固定 RW 别名写入代码。
- 模块 `.data/.bss` 使用独立固定 RW 区；不支持可写静态只是最后手段，不是长期设计。
- 模块链接地址、代码大小、数据大小、BSS 大小都写入 WL 头并由 Loader 校验。
- 写入后清理 D-cache，并广播清理 I-cache；首次跳转前再次确认 RW/ROX 两份首字一致。
- 不得在周期回调中重建系统页表或修改原厂页权限。

### 2.3 无堆 Loader 和模块状态

- Loader 不调用 `heap_alloc/heap_free`。
- 模块 API 不暴露通用堆分配。
- 模块可变状态由 Loader 分配的固定状态区或模块 `.data/.bss` 提供。

### 2.4 Loader 身份与构建配对

- `loader_id` 由常驻 Loader 镜像和 ABI 确定性派生，不能使用固定魔法常量。
- Loader manifest 记录 loader_id、ABI、允许的代码/数据地址与槽位信息。
- WL.PATCH 构建前必须验证 manifest；Loader 二进制或导出 ABI 改变即改变 loader_id。
- 不在 manifest 配对下构建或加载。

### 2.5 文件探测和失败策略

- 等待 SD 挂载就绪，不在文件系统尚未 ready 时强读。
- 支持长文件名与 FAT32 8.3 回退。
- 区分 NO_FILE、READ_ERR、BAD_HDR、BAD_ABI、BAD_ID、BAD_CRC 和 INIT_FAIL。
- 有界重试；坏文件/明确不支持的文件进入终态或退避，不能无限高频重读。
- 任何失败都不得留下半注册回调或跳板引用。

## 3. Z50II C1.03 已知约束

- 工作 RAM 在原厂启动态均为 PXN=1；不能直接执行。
- NOR 代码洞 `0x401b0000..0x401bffff` 在运行期 EL1 只读且可执行，但只能在刷写时修改。
- 当前已实证可借用的 RAM 只有 Gate 的 51 B 候选槽和少量候选诊断槽，不足以容纳 Loader 状态、
  模块代码和数据。
- “运行期未映射”不等于空闲；其中部分 VA 可能对应 ISP/DMA 物理缓冲。
- 页表在可写 RAM，但这只说明可改，不说明应该由阶段 3 Loader 改。
- Z5II 的 `0x40900000`、`0x0A16580000`、`0x0A165FF000` 等地址不可复用。

## 4. 2026-12-22 运行期映射补测后的更新

完整 L2/L3 页表与静态启动头交叉核对后，原先“Z50II 没有固定可执行 RAM 双视图”的结论已作废。
实际存在：

- 小复制窗口：`0x40168000..0x4018dfff` -> PA `0xa17000000..0xa17025fff`
- 主代码双视图：`0x40200000..0x415fffff` -> PA `0xa15c00000..0xa16ffffff`
- 固定换算：`RW = ROX + 0x09d5a00000`
- 候选固定代码洞：ROX `0x408d0000..0x408f0000`，RW alias
  `0xa162d0000..0xa162f0000`，128 KiB

因此新阶段 3 不再需要动态建页表、TLBI，也不需要临时堆分配。Loader 直接通过固定 RW
别名写入代码/数据，从固定 ROX 地址执行。详细证据与引用审计见 `boot-header-audit.md`。

## 5. 重写前仍必须解决的设计阻塞

1. **候选代码洞引用审计**：完成立即数、字面量和运行时引用检查，确认
   `0x408d0000..0x408f0000` 及对应物理页安全。
2. **固定 Loader 状态区**：在候选 RW 别名区内划分状态、tick/API 表、模块 `.data/.bss`
   和总代码/数据预算。
3. **暖唤醒生命周期**：确定复制区重填顺序、状态清零时点和 stale pointer 防护。
4. **Loader ID**：定义可复现的镜像/ABI 哈希算法和 manifest。
5. **模块 ABI v1**：固定链接 VA，先支持少量 tick 和经过证认的固定逻辑挂点；不加入通用堆接口。

在这些阻塞关闭前，不生成“可加载代码”的阶段 3 包，也不移植业务功能。

## 6. 重写验收顺序

- G0：默认构建与阶段 2 真机验证哈希逐字节一致。
- G1：离线构造并验证新 Loader 状态结构、manifest、loader_id 派生和坏配对拒绝。
- G2：固定内存布局有静态 + 真机只读证据，且确认不会与 DMA/原厂分配冲突。
- G3：最小模块只验证固定地址取指和返回 0，不分配、不注册 tick。
- G4：仅注册 no-op tick，验证分发和暖唤醒清理。
- G5：模块 `.data/.bss` 初始化和周期写入，再验证初始失败全量回滚。
- G6：完成后再开放第一批真实功能的移植。

## 7. 当前完成项

- 默认 Loader 恢复 validation-only，恢复包与真机验证阶段 2 哈希一致。
- 旧阶段 3 原型源码和测试已移到 experimental。
- 添加回归断言：默认构建不得包含 alias/diag 模块执行符号。
- 完整只读 L1/L2/L3 探针确认固定 ROX/RW 双视图与候选 128 KiB 代码洞
  （见 `boot-header-audit.md` §7）。
- 新增 `runtime/z502_wl_v2.h`：固定状态页、代码区、数据区、64 B WL 头和最小 API。
- 新增 `runtime/z502_loader_v2.c`：实验 `loader_v2` 预设；无堆、无页表修改、无 TLBI。
- 新增 `tools/wl_v2.py` / `tools/build_wl2_test.py`：WL v2 打包、边界校验和固定地址
  no-op tick 测试模块。
- `tests/test_loader_v2.py` 离线通过：固定 RW 装载→CRC→固定 ROX 入口→tick 注册/分发；
  坏 CRC、错误 loader_id、WL2.SKIP 均 fail-closed。
- `loader_id` 已改为构建期由 pre-backfill Loader payload CRC32 确定性派生，并写入
  `build/loader_v2/manifest.json` 的 `loader_v2` 身份块；WL2 构建工具必须读取该 manifest。
- `test_loader_v2.py` 新增固定 `.data` 初始化、`.bss` 清零和模块 tick 经固定 RW 数据区
  写入的 S5 场景、暖唤醒 Gate tick 回退重置场景和非零 init 返回值完整清注册的 S6 场景，
  全部通过。
- `test_loader_v2.py` 内置二进制审计：反汇编 cave，确认实验 Loader 不分支到原厂堆分配/
  释放、不调用页表构造辅助函数，且不存在 TTBR/TLBI 指令。
- 实验 Loader 把紧凑状态镜像到 Gate `aux0/aux1`，硬件探针可直接读取
  `status/loaded/tick_count/done` 与 `probe_ticks`，无需访问受保护状态页。
- 当前实验产物：Loader 5,744 B，loader_id `0xbb8dd8ba`，zplugin sha256
  `0c7fbc257f34085082a1269209acafaf35eeaafd8c97ae161bcae6b8d89ae631`；
  配对 no-op WL2 140 B，sha256
  `00fbfb2583c4cfda6dfc13789166e0507869feabd73e94555c7e229a12126c00`。
- 当前仍是实验实现：暖唤醒清零、运行时复制区内容复核和真机验收尚未完成。

## 8. 2026-12-22 傍晚的静态修正：不再自行维护页表，也不再猜“任务专用根表”

这一节推翻了本文 §4–§7 中若干实现推导；旧 Loader v2 和旧阶段 3 原型继续作废。

### 8.1 `0x401736a8` 不是普通任务切换

完整交叉引用显示，`0x401736a8` 是跨核 IPI 分发器 `0x40174108` 使用的回调：

```text
0x401736a8:
    mrs/x0 -> CPU id helper 0x40173c54
    ldr x8, [x19, w0, sxtw #3]
    msr ttbr0_el1, x8
    isb
    ret
```

调用者 `0x401733c0` 把各 CPU 的根表地址组装成三个 qword，再经
`0x40174108` 广播。`0xa04d2c090` / `0xa04d2c138` 一带是这条跨核电务所用的
锁和队列，不是普通 RTOS 线程控制块。因此“沿按键任务反推它自己的另一套
TTBR0 根表”这条路线作废；也不应再用 `mrs ttbr0_el1` 做真机诊断。

### 8.2 按键钩点运行在原厂普通任务里

链如下，均有直接机器码证据：

```text
0x40d297a4
  -> 0x40c0020c(object=0xa03341470, handler=0x40d29800, mask=0xfff, config)
     把 handler 写入 object+0x48，把等待位图写入 object+0x50
  -> 0x40d321b8(..., entry=0x40c00264, ...)
     创建普通 RTOS 线程

0x40c00264:
    loop:
      wait(object + 0x38, object->mask)   # 0x40d30a5c
      w0 = completed event bits
      blr [object + 0x48]                 # 此处为 0x40d29800
```

所以现有 `0x40d29ad0` 钩点里的 `z502_gate_tick()` 不是中断上下文，而是
“输入事件工作线程”的普通任务上下文。它已经能安全执行状态初始化，也可以承担
一次性的 Loader 控制面工作（读卡、堆分配、调用原厂映射接口）。20 Hz 周期回调
仍只应做已发布状态检查和已加载函数调用，不能承担控制面工作。

### 8.3 原厂已有成熟映射接口，旧原型不应直接写 L1/L2/L3

静态反汇编确认了主映射上下文及对应接口：

| 项 | 地址 / 函数 | 结论 |
|---|---|---|
| 页表映射上下文 | `0x0a04d18e00` | 负责选表页、构造 PTE，并管理其多 CPU 视图 |
| 映射指定 VA → 指定 PA | `0x4016eb68(va, size, pa, flags)` | 内部进入 `0x40172b88`，不在 Loader 里手写描述符 |
| `0x0f` 可执行映射的现成先例 | `0x41152660` → `0x41152680` | 原厂映射代码副本时传 `w3=0xf` |
| 映射后 TLB 同步 | `0x4016f178(va, size)` | 对区间逐页 `tlbi vae1is` + barrier |
| 映射后 I-cache 同步 | `0x4016f27c(va, size)` | 经原厂 cache 上下文维护指令缓存 |
| 区间是否未映射 | `0x40172f4c(ctx, va, size, -1)` | `0x4016ebcc` 在分配前用它拒绝覆盖已有映射 |
| 清除映射 | `0x40172380(ctx, va, size, flush, -1)` | 清 PTE；`flush!=0` 时做 TLBI |

`0x41152660` 的完整顺序是：

```text
0x4016eb68(va, size, pa, 0xf)
0x4016f178(va, size)
0x4016f27c(va, size)
```

这条现货路径替代旧 `z502_alias.c` 的手工时：旧代码只改当前从
`0x0a028001a8` 读到的根表，再自行发 TLBI；它没有使用映射上下文自己的选表、
多 CPU 视图、失败回滚与缓存协议，不能再作为阶段 3 基础。

### 8.4 新的最小验证模型

下一项应是一个**禁用预设中的单页诊断**，不是业务模块：

1. 在输入事件工作线程、且 Gate 周期心跳已稳定后运行一次。
2. 从原厂堆申请一个普通、身份映射、可读写但不可执行的缓冲页；堆拥有它的
   物理页生命周期。
3. 在页内写入一个只有 `mov w0,#0x5a; ret` 的纯位置无关函数，并清理 D-cache。
4. 调用 `0x40172f4c`，仅当候选 VA `0x0a40000000` 当前确实未映射才继续。
5. 用 `0x4016eb68(va, 0x1000, heap_page_pa, 0x0f)` 建立可执行只读视图，
   再按原厂顺序执行 `0x4016f178` 与 `0x4016f27c`。
6. 从新 VA 调用测试函数；成功得到 `0x5a` 后立即用原厂 unmap 接口解除映射，
   再执行 TLB/I-cache 同步，最后才释放堆页。
7. 若 unmap 失败，**不能释放物理页**，否则会留下指向已释放内存的可执行映射；
   应保留映射并把错误记入固定诊断状态，等待重启恢复。

该流程仍需要离线仿真和一次明确确认后的真机包。完成它之前不生成 SD 模块、
不恢复 Loader v2、不移植业务功能。成功后，模块执行才采用“堆拥有代码页 +
原厂映射接口建立 ROX 视图 + 普通任务完成控制面 + 周期回调只分发”的模型。

### 8.5 离线落点（尚未打包或上机）

- `tools/audit_stage3_services.py`：从 stock EG 机器码复验上述映射调用顺序和
  `0x40c00264 -> blr handler` 的任务模型。
- `runtime/experimental/z502_official_map_probe.c`：单页探针；只进入显式实验
  预设 `official_map_probe`，不在 `base/full/loader`。它只通过原厂接口做事，
  源码不发出 TTBR/TLBI 指令。
- `tests/experimental/test_official_map_probe.py`：用寄存器级服务桩验证参数、
  调用顺序、代码实际取指、错误清理和暖启动重入；特别覆盖“unmap 失败时绝不
  `heap_free`”的 no-use-after-free 规则。

这些测试证明探针的状态机和调用约定，不证明真机 MMU 行为；下一层证据仍必须是
明确确认后的单页真机诊断。离线包已经生成在
`build/official_map_probe/Z50II-C103-official_map_probe.zplugin`（4703 B，
sha256 `6e3a36c9767f9a8920aeb7bc79d3ba242bb4e3be00deacbfa1795789d70177e4`），
当前仍未刷入。
