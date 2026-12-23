# Z50II C1.03 关机关帘（parking）开发审计

> 状态：**离线开发阶段，尚未生成会驱动机械快门的包，也没有上机执行任何快门动作。**
> 当前相机中的 `v5-safe` 保持不动。本文中的“快门关闭”指正常关机时让机械帘停在
> 遮住传感器的闭合位，不是曝光过程中的第一帘/第二帘结束动作。

## 1. 目标与硬约束

目标：在正常关机且成像管线已经静止时，调用原厂机械快门控制路径，使帘幕停到闭合位；
下一次正常开机或暖唤醒时，由原厂路径恢复可拍摄状态。

以下行为禁止作为实现手段：

- 不直接反转或拉高快门电机 GPIO/PWM。
- 不在曝光、连拍、录像、回放写卡、镜头通信或防抖校正过程中关帘。
- 不把自动拍摄命令、传感器清洁、消隐快门取暗场或曝光闭合步骤当作 parking。
- 不在没有完成事件、位置确认和失败退避时重复驱动。
- 不把 `v5-safe` 与第二个 `.zplugin` 叠加；最终必须是一个完整重打包的测试包。

## 2. 已确认的原厂关机框架

### 2.1 BootShutDown 控制器

XIP 描述符表中 `eSyscController_BootShutDown` 的处理器是：

```text
descriptor: 0x43e7cf80
handler:    0x40d63718
```

该处理器通过 `0x40d63238/0x40d63288` 在每项前后发同步通知，并依次调用一张
21 项回调表：

```text
table: 0x43e7fa10
```

正序为索引 `0..20`，反序为 `20..0`。两端使用不同的 phase 查询函数
`0x40d63f40` 与 `0x40d63fcc/0x40d64004`，再把得到的 phase 值作为 `w0`
传给每个回调。当前还没有把两个方向严格命名为“正常关机”和“开机恢复”；
不能只靠函数布局猜测。

### 2.2 容易误认的高层 `ShutterDrive`

固件中有字符串：

```text
 EyeSensor %d
 ShutterDrive request:%d resultCount:%d
 ShutterDrive request: failed request:%d resultCount:%d
CountDrive:%d is invalid.
```

对应高层处理器是 `0x40f27e3c`，由自动拍摄脚本命令分发器
`0x40f18840` 调用。它读取脚本参数、等待 EyeSensor、构造一次拍摄请求并交给
相机控制层。

它的名字虽然叫 `ShutterDrive`，实际用途是**启动一次拍摄/驱动请求并统计结果**，
不是让快门停在屏保闭合位。将它挂到关机路径会尝试走曝光流程，属于明确禁止项。

### 2.3 另一张命名表不是可直接调用的 API

XIP 数据区存在 `ShutterDrive`、`ShadingShutter`、`Format` 等调试/服务命名项，
其中 `ShutterDrive` 项关联一个静态参数块。它们证明原厂存在快门驱动控制面，
但命名项不是函数入口，也没有证明某个数值就是“关闭并保持”。

## 3. 仍需定位的关键证据

在做第一个“只读/不驱动物理快门”的诊断包之前，必须先从原厂代码确认：

1. 真正的机械快门控制任务、服务或控制器命令入口。
2. 请求类型中是否存在 close-only / park / sensor-shield 语义，而不是
   exposure-open、exposure-close、reopen-for-live-view。
3. 发送请求前需要满足的状态和互锁：录像、曝光、AF、VR、镜头 I²C、写卡。
4. 完成判定：返回码还不够，必须有原厂“电机到位/序列完成”事件。
5. 正常开机的恢复顺序，尤其是冷启动、暖唤醒和异常断电后的首帧取景。
6. 21 项关机回调中，哪一项运行在成像/机械控制仍然活着且尚未掉电的最后窗口。

在这些问题关闭前，不存在可以安全落地的 parking 地址。

## 4. 分阶段验收

### C0：离线静态审计

- 确认机械快门控制面、请求枚举和完成事件。
- 确认关机两方向的真实语义和 21 项回调归属。
- 产出伪代码与失败路径；不改相机。

### C1：无机械动作的诊断包

- 只在已确认的安全关机窗口写固定 RAM 检查点，不调用电机。
- 通过 RAM 保留/暖唤醒或只读服务读取检查点，证明钩点上下文和顺序。
- 不写 NOR，不调用未知控制器命令。

### C2：受控的单次 close-only

- 仅在 C1 证明的窗口调用原厂 parking 请求一次。
- 有状态互锁、超时、单次尝试、重启后才允许重试。
- 先验证开机能恢复取景，再验证重复冷/暖启动。

### C3：合并进 `v5-safe` 的完整候选包

- 以当前 `v5-safe` 为基线重新打包，仍保持单插件。
- 默认关闭或明确开关；关闭时字节路径保持原厂。
- 实机前记录包哈希、预期现象和 SAPP Revert 恢复步骤。

## 5. 当前结论

“关机时机械帘停在闭合位”在硬件和原厂驱动能力上成立，但截至本审计尚未找到
经证明的 close-only/parking 调用。现在不能把它做成一个直接调电机或直接调用
自动拍摄 `ShutterDrive` 的简单补丁；继续开发必须先完成 C0。

---

## 6. C0 续查（2026-12-23 上午）

### 6.1 已排除：eSysc 系统控制器层没有快门命令
完整枚举了 XIP 里的 `eSysc` 名称表（描述符表格式：每项 `{u64 name_ptr, u64 handler, u64 id}`，0x18 B）：
- **eSyscController 共 16 个**（`0x43e7cf80` 起）：BootShutDown(0x40d63718)、Device、Usb、Card、
  DefaultDevice、Lens、MlLens、FLens、ExtSb、NwBoard、**CyclicTimer(0x40d69a68)**、
  InfoNotice、FirmUpNotice、SettingBulkChangeNotice、BootShutDownNotice、ApplicationActivateNotice。
  —— 没有 Shutter 控制器。
- **eSyscCommandId 共 81 个**（`0x43e7ee8d` 起）：CreateFastBoot / BSShutdown 系列 / Card 系列 /
  Usb 系列 / Lens 系列 / NwBoard / Battery / WakeUp / CyclicTimer(70) 等。没有快门命令。
→ 机械快门控制**不在**系统控制器/命令层，属于相机控制层/拍摄序列层。

### 6.2 找到的模块名与命名表
- 字符串（数据区 `0x44ca02xx` 附近）：`CaptureSequenceService.c`(0x44ca0331)、`ShutterControl.c`(0x44ca037c)、
  `MechaDebug`(0x44ca0326)、`A:\CAPSEQ.BIN`(0x44ca0348)、`capseq`。
  同区有拍摄序列标签：`CSEQEV01-04/10/11/20`、`CSEQAL01-06/11/30`、`CSEQFL01`、`CSEQMX01-05`、
  `CSQDFL01-06`、`CSQDMX01-07`（像序列事件/动作日志标签，不是命令分发表）。
  这些字符串没有找到直接代码引用（ADRP / movz-movk 扫描均为 0），可能是按索引/表偏移引用的调试名。
- **"驱动单元"命名表**（`0x4297c380` 起，每项 = 16 B 名字 + 8 B RAM 上下文指针）：
  `ShadingShutter`→0x0a02830c40、`ShadingShutterEnd`→0x0a02831040、`Format`→0x0a02831098、
  `Erase`、`AFDrive`、`AFAssistLight`、`ShutterDrive`→0x0a02830c98、`Beep`、`ISC` …
  → 这是一张**机械/功能驱动单元注册表**（每个单元有名字 + 运行时上下文指针）。`ShutterDrive` 在这里是
  一个**驱动单元对象**，与 6.1 的脚本命令 `ShutterDrive`（0x40f27e3c）同名但不同层。

### 6.3 ShutterDrive 脚本处理器（0x40f27e3c）的调用去向
其 BL 目标含：0x40f383b8 / 0x40f26b24 / 0x40f26bbc / 0x40f36d24 / 0x40f2dcec / 0x40f26124 /
0x40f270a8 / 0x40f3103c（拍摄序列/相机控制辅助）以及 **0x411356d4、0x411352c4、0x411357c0**
（0x4113xxxx 相机控制层），0x40d73888、0x40c8f558 等。
→ 0x4113xxxx 是下一层需要继续跟的「相机控制层」；ShutterDrive 驱动单元对象（RAM 0x0a02830c98）的运行期方法表只能动态读，静态不可得。

### 6.4 仍未关闭的 C0 项（不变）
1. 真正的机械快门驱动单元方法表 / 控制器命令入口（0x4113xxxx 相机控制层 + ShutterDrive 单元对象）；
2. 是否存在 close-only / park / sensor-shield 语义（而不是曝光开/关/回弹）；
3. 互锁条件；4. 到位/完成事件；5. 开机恢复顺序；6. 21 项关机回调里哪一项在"机械控制仍活着"的最后窗口。

### 6.5 下一步建议（纯离线）
- 跟 0x4113xxxx 相机控制层：找「请求类型枚举」，看有没有 close/park 类请求；
- 反查 `ShutterDrive` 驱动单元对象（RAM 0x0a02830c98）在代码里的初始化点，拿到其方法表；
- 再回来看 21 项关机回调表 0x43e7fa10 的每一项目标，定位与快门驱动单元相关的那一项。

### 6.6 续查（二）：相机控制 API 与驱动单元

- **CCaptureCameraControl_\* 方法集（11 个）**（日志串在 `0x4297dcxx`）：
  `RegisterNotifyEvent` / `InitiateCapture` / `MfDrive` / `StartCameraLiveView` / `EndCameraLiveView` /
  `StartInspectLiveView` / `EndInspectLiveView` / `FinderInspectCapture` / `LiveViewInspectCapture` /
  `StartMovieRecInCard` / `EndMovieRec`。
  → 这一层是「拍摄/取景/录像」请求接口，**没有 shutter-close / park / sensor-shield 方法**。
- **驱动单元注册表**（`0x4297c380` 起，每项名字 + 其后 RAM 指针，成员实测有 `ShutterDrive` 与 `ShadingShutter`/`ShadingShutterEnd`/`Format`/`Erase`/`AFDrive`/`AFAssistLight`/`Beep`/`ISC` 等；stride 不一致，需按项解析）：
  - `ShutterDrive` 名字 `0x4297c5d0`；其附近 RAM 指针 `0x0a0282fbe8`（在名前）和 `0x0a02830c98`（Beep 项前）。
  - 这些 RAM 指针在 ROM 里只被注册表自身引用（`0x4297c5f0` 唯一命中），**没有代码常量引用** → 运行期通过注册表按名查找，单元方法表只能从 RAM 对象动态读（或找其初始化代码）。
- **21 项关机回调的归属初步**：cb[5]`0x40d6acd8`→`0x4073a39c`（成像侧）、cb[6]`0x40d6ad98`→`0x40f79430/0x40f79960/0x40fa0xxx`（拍摄序列服务）、
  cb[3]→`0x406c1ac4`、cb[9]→`0x40f3dec8/0x40ea17dc`、cb[8]/cb[11]/cb[19]→`0x40d6a8ec`… 均未直接触碰快门驱动单元。
- **结论（当前）**：在 eSysc 系统层与 CCaptureCameraControl 公共 API 里都没有「关快门帘」入口；
  机械快门驱动单元 `ShutterDrive` 存在，但其方法表/请求枚举尚未取得（需从 RAM 单元对象或初始化代码入手）。
