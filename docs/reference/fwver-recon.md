# Z50II C1.03 固件版本页 / 菜单 UI 初步侦察（阶段1 最后一项，未完成）

目标：像 z52-patch 的 `z52_fwver.c` 那样，在「固件版本」页底部画一行 gate 状态。
z52 做法（Z5II，仅作架构参考）：替换页 `0x2ED` 的 RAM 入口指针 `0x0A028F1F50`（原指向 `0x405B07A8`），
先调原入口，再用原厂 widget API（`fw_widget_find(0x0CFE/0x105C, wlist)`、`fw_text_store`、`fw_text_bind`、
`fw_widget_set_fg/bg`、`fw_widget_show`）在空闲的第 4 行控件写徽章/状态文字；用 `fw_fwver_is_update(0x111)` 跳过升级确认页。
**这些页号/控件 ID/API 地址都是 Z5II 专用，不能直接用于 Z50II。**

## Z50II 已查到的静态线索

1. **原生页描述符数组**：EG 内偏移 `0x49457b8`（VA `0x44aa57b8`），1742 页，每页 96 B，`u32 ident = (page<<16)|kind`（kind∈{2,3,5}）。
   - 条目内容多为运行期 RAM 指针（如 `0xa028fb20` 等），不含标题/页入口函数指针；`page=0x2ED` 在 Z50II 上是合法页槽（kind=2），
     但**无法据此认定它就是「固件版本」页**（Z5II 的页号规律不一定相同）。
   - 结构仅由 Fenestra `locate_profile.py:locate_native_pages` 逆出（0x00010002 连续数组特征）。
2. **已定位字符串**（EG VA）：
   - UTF-16 `Firmware version`：`0x432406cc`、`0x4324ac8e`
   - UTF-16 `固件版本`：`0x43404ea6`
   - ASCII `Ver.01.03.d0`（镜像版本串）：`0x4164aa8c`
   - 这些字符串**没有任何直接代码/数据指针引用**（文本经文本 ID 表解析），所以不能简单从字符串 xref 找页 handler。
3. 之前 Fenestra 定位的运行时锚点（仍未在本项目核验）：
   - `page_roots` RAM `0xa033f8d80`、`menu_page_get` `0x403e2d44`、`menu_text_get` `0x40337540`
   - `system_dispatch` `0x40d6338c`（事件表 `0x43e7d0f8`，81 项）
4. 文本系统：项目此前解析过 `text_pool_root` `0xa03036e98`、`text_count` `0xa0282226c` 等（Fenestra 画像），但未与本项目交叉验证。

## 结论

在 Z50II 上要写「固件版本页状态行」，需要先完成 **原生菜单页目录的逆向**（相当于 z52 的 `menu_catalog.py`）：
找到 设定菜单（顶层页）→ 固件版本行 → 目标页 ID 与入口指针表（RAM）、以及该页可复用的空闲 widget ID / 文本绘制 API。
这比前面挂点级逆向大一个量级，且与后续 `menu_kit` 菜单框架是同一块工作（阶段 3 的必需前置，但按当前阶段顺序属于阶段 1 收尾）。

## 建议的下一步（待用户选）

- **A（按原顺序继续挖）**：静态跟踪 Z50II 菜单系统：从 `page_roots` / `menu_page_get` 用法和 RAM 页表推导「设定菜单 → 固件版本」页 ID 与入口指针；
  需要时可申请一次只读真机内存 dump（读 `0xa033f8d80` 附近页表）来加速定位，不写任何东西。
- **B（把版本页并入菜单阶段）**：阶段 1 以“ABI v3 + 周期 tick + 持久化封装 + 启动/暖唤醒清零”收口（均已离线；其中除持久化代码仅仿真外，其余已真机验证），
  版本页状态行与 `menu_kit` 一起在阶段 3 之前做；先推进阶段 2 最小常驻 Loader（更大的架构价值）。
- 另有简化方案 C：不画原厂「固件版本」页，而是另选一个 Z50II 上容易定位的可见位置显示 gate 状态（如 HUD/取景角标），但同样需 UI 逆向，不推荐。
