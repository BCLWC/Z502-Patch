# WL.PATCH v1 格式与最小 Loader 校验（阶段 2 第 1 步）

> 状态：格式、校验核心、SD 探测 tick 已实现并**真机验证**（base 4713 B，sha256 `bd74638c…`，2026-12-22，Z50II C1.03，四个场景全部通过，见文末）。
> 动态注册/执行均**未实现**（阶段 3）。

## 文件位置与名字
- 卡根目录 `A:\Z50II\WL.PATCH`；跳过标记 `A:\Z50II\WL.SKIP`（存在即透传原厂）。
- 其余抗故障/短名（FAT 8.3）规则在接 SD I/O 时再定。

## WL.PATCH v1（全部 little-endian，头 40 字节）
| 偏移 | 类型 | 字段 | 约束 |
|---|---|---|---|
| +0x00 | u8[8] | magic | `"Z502WLP\0"`（u64 LE `0x00504C573230355A`）|
| +0x08 | u32 | format_version | 必须 = 1 |
| +0x0C | u32 | abi_version | 必须 = `Z502_LOADER_ABI_VERSION`（1）|
| +0x10 | u32 | loader_id | 必须 = `Z502_LOADER_ID`（`0x5A320001`）**精确匹配** |
| +0x14 | u32 | header_size | 必须 = 40 |
| +0x18 | u32 | payload_len | ≤ `Z502_WLP_MAX_PAYLOAD`（1 MiB）|
| +0x1C | u32 | payload_crc32 | IEEE CRC-32（init `0xFFFFFFFF`，poly `0xEDB88320`，final xor）覆盖 payload |
| +0x20 | u32 | total_len | 必须 = header_size + payload_len；且必须 = 实际文件长度 |
| +0x24 | u32 | flags | 保留（当前忽略）|
| +0x28 | ... | payload | 阶段 3 的代码/数据（现在只是占位字节）|

## 校验与 fail-closed 矩阵（`z502_loader_check_header` / `z502_loader_validate`）
| 错误 | 值 | 条件 |
|---|---|---|
| OK | 0 | 全部通过 |
| ERR_MAGIC | 1 | magic 不符 |
| ERR_FORMAT | 2 | format_version != 1 |
| ERR_ABI | 3 | abi_version != 1 |
| ERR_ID | 4 | loader_id 不等于 `0x5A320001` |
| ERR_HDR_SIZE | 5 | header_size != 40 |
| ERR_TOO_BIG | 8 | payload_len > 1 MiB |
| ERR_LEN | 6 | total_len != hdr+payload，或实长不符/过短 |
| ERR_CRC | 7 | payload CRC32 不符 |

任何错误 → Loader 不登记任何东西，状态记 `ERROR(3)+错误码`（见下），其余路径 100% 原厂。

## 状态记录（gate ABI v3 状态块的 aux0/aux1）
- `aux0 = state(8) | error(8)<<8 | retry_counter(16)<<16`
- `aux1 = payload_len`
- `state`：0 NONE（无补丁/未检查）、1 PATCH_OK、2 SKIPPED(`WL.SKIP`)、3 ERROR
- 校验函数：`z502_loader_crc32(_update)`、`z502_loader_check_header`、`z502_loader_validate`、`z502_loader_record`、`z502_loader_tick`

## z502_loader_tick 行为（20 Hz，由生成分发器调用；约每 20 tick = 1 s 探测一次）
1. `state == PATCH_OK` → 直接返回，不再做任何 SD I/O。
2. 节流：`retry_counter++`，未到 20 直接返回（失败后同样 1 s 内不重试）。
3. 探测：先 `open A:\Z50II\WL.SKIP`（只读 `0x20`）→ 成功即 `close` 并置 `SKIPPED`；
   否则 `open A:\Z50II\WL.PATCH`：失败 → `NONE`（无补丁属正常路径）。
4. 读 40 B 头 → `check_header`；失败 → `ERROR + err`（关闭 fd，fail-closed）。
5. 流式读 payload（128 B 栈缓冲，不整块申请）滚动 CRC32；短读/读错 → `ERROR/ERR_LEN`；
   payload 之后再多读 1 字节必须 EOF（否则 `ERROR/ERR_LEN`）→ CRC 不符 → `ERROR/ERR_CRC`。
6. 成功 → `PATCH_OK`, err=0, aux1=payload_len。所有退出路径均 `close` fd。
7. 不执行任何 payload 代码（阶段 3 才做）；任何非 OK 状态 = 原厂行为。

## 真机验证记录（2026-12-22，base = gate+loader，四场景全部通过）
每个场景均为：改卡 → 安全弹出 → 插回相机 → 冷启动（OFF 2 s → ON）→ USB 探针读 `0x0a0340bf28`。
| 场景 | 卡上 `Z50II\` 内容 | 实测 aux0 | 实测 aux1 | 结论 |
|---|---|---|---|---|
| 1 合法补丁 | `WL.PATCH`（256 B 负载）| `0x00000001` | `0x100` | PATCH_OK，SD 读取 + 头/CRC 校验通过 |
| 2 跳过 | `WL.SKIP` + 合法 `WL.PATCH` | `0x00000002` | — | SKIPPED，不读补丁 |
| 3 无文件 | 空 | `0x00000000`（高 16 位重试计数递增）| — | NONE，约 1 s 轮询一次 |
| 4 坏 CRC | `WL.PATCH`（296 B，负载 CRC 错）| 低字节 `3`，错误字节 `7`，高 16 位重试计数递增 | `0` | ERROR + ERR_CRC，不执行负载 |

四种情况下拍照均正常。注意：未冷启动时探针读到的是上一次开机遗留的状态（场景 3 首次读成 SKIPPED 即此原因）。

**观测到的待改进点**：`NONE` 与 `ERROR` 状态下每秒重试一次，即卡上有坏补丁时 Loader 每秒重新读取并校验整个文件（最大 1 MiB）。正确性没问题，但 SD 会持续有读活动；阶段 2 收口前应考虑对 `ERROR` 做退避（例如逐次加倍到 30 s 上限），`NONE` 保持 1 s 以便插卡即生效。

## 未做（下一步）
1. `ERROR` 重试退避（见上）；`WL.PATCH` 短名（FAT 8.3）回退尚未需要——长文件名在真机上能直接打开。
2. 阶段 3：payload 动态代码格式、RAM/代码洞预算、逻辑挂点注册与失败回滚，才真正执行补丁。
