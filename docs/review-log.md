# hz-evm-rk3588-armbian 审查与修复记录

> **当前基线**：复审于 2026-12-09，起点 `b628c535`；两次 CI 全绿，DTC 通过，
> DDR 官方 v1.24 @2112MHz 已在目标板重启实测稳定。本次复审修复见 §14。
> §1–§13 是历史记录；其中 DDR 2133MHz 的结论已被回滚覆盖，勿再当作待办。
> **BSP 原件已入库** `docs/bsp-dts/`（交叉验证用，不参与构建）。
> 本文档记录审查与修复过程，供后续维护参考。
>
> GPIO4_PA2 同脚两用已由原理图核实（`PCIE_PWREN_H` 与 `4G_DISABLE_L` 是两个
> 独立 net），mainline 写法正确；见 §11。

## 0. 基线

| 项 | 值 |
|---|---|
| 仓库 | `https://github.com/iorca/hz-evm-rk3588-armbian` |
| Armbian build | `04108a20e5de1c956425b3f5a2a7cba47ba829b8`（pinned） |
| Linux kernel | `v6.18`（mainline current） |
| U-Boot | `v2026.07`（tag `5b7003b7dd0ffb2d98f46edae3d818d9d1adc2bf`） |
| DDR blob | `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin`（官方原版，已回滚） |

---

## 1. 第一轮：三处修复（提交 `0cab967`）

### 1.1 pcie2x1l1 引脚组

**问题**：板内自造 `pcie2x1l1_pins` 占 GPIO4_PA0/PA1 func4，但上游
`rk3588-base-pinctrl.dtsi:1741-1758` 那是 `pcie30x1m1_1_clkreqn` / `pcie30x1m1_1_waken`
—— **PCIe 3.0 x1 的信号**，不是 PCIe 2.0 x1。

**修复**：改用上游 `pcie2_1_rst`(GPIO4_PA2) + 补 `pcie3_reset`(GPIO4_PB6)，
与官方 `rk3588-evb1-v10.dts:546-565` 逐字一致。

### 1.2 bootenv 隔离

**问题**：`config/bootenv/rk35xx.txt` 是 rk3566/3568/3576/3588 **全家族共用**
（`rockchip64_common.inc:180` 设 `BOOTENV_FILE='rk35xx.txt'`）。CI 的
`cp -r config armbian-build/` 会覆盖上游那份，把别的板 `console=both` 变
`console=serial`。

**修复**：改为板级 `config/bootenv/hz-evm-rk3588.txt`，在 `post_family_config`
hook 里设 `BOOTENV_FILE`（family 在 board conf 之后 source，顶层设会被覆盖）。

### 1.3 LPDDR4X DDR 频率 2112 → 2133 MHz

**机制**：rkbin blob 命名规则 `rk3588_ddr_lp4_<f>MHz_lp5_<f>MHz_*.bin`，
`lp4` 槽是 LPDDR4/4X 频率。官方上限（`ddrbin_tool_user_guide.txt:270`）：
`RK3588 | LP4/LP4x [306.5MHz - 2133MHz]`。Armbian 默认 2112MHz。

**工具**：官方 `tools/ddrbin_tool.py`（纯标准库，Python 3.8+），用法：
`-g` 导出参数 → 改 `lp4x_freq` → 以原 bin 为输入重新生成。

**产物**：唯一差异 `lp4x_freq=2112 → 2133`，channel mask=15、
first_init_dram_type=8(LPDDR4X)、dfs_disable=0、boot_fsp=0 及全部时序未动。

**CI 注入的坑**：Armbian 的 `fetch_from_repo()` 对 rkbin 目录执行
`git checkout -f FETCH_HEAD` + `git clean -q -d -f`：
- 未跟踪文件 → 被 clean 删掉
- 本地 commit 里的文件 → 被 checkout -f 冲掉
- ✅ `.git/info/exclude` 匹配的 → 两者都躲过（唯一可行方案）

**⚠️ 2133MHz 是 per-board 调优值**，官方无现成 blob（lp4 档只有 1848/2112）。
颗粒/PCB 扛不住就是 DDR 训练失败、板子完全起不来。量产前必须实测。

### 1.4 删冗余 `write_uboot_platform`

上游 `rockchip64_common.inc:344-350` 逐字等价但多了日志包装和兜底分支。

---

## 2. 第二轮：DTS 深度检查 + 主线风格重构（提交 `1c566d8`）

### 2.1 查出的真 bug：pwm pinctrl-names

`pwm0/pwm11` 写了 `pinctrl-names = "active"`，但
`drivers/pwm/pwm-rockchip.c` 里 `grep -c pinctrl` = **0**，驱动完全不碰 pinctrl。
pin 组只能靠 pinctrl 核心的 `"default"` 状态自动应用。写成 `"active"` 需要驱动
实现 `pinctrl_select_active()`，不存在 → **pin 组永不被应用**。
上游 `rk3588-base.dtsi` 的 pwm0/pwm11 都是 `"default"`。

### 2.2 解耦返工（提交 `d44fffc`）

主人问"解耦合做好了吗"，实测发现**物理拆了、逻辑没拆**：跨文件引用 13 处
且**双向依赖**（主 `.dts` ↔ `peripherals.dtsi`）。

**修正**：`sound` + `hdmi*-con` 下沉到 peripherals.dtsi，CPU OPP 移到 pmic.dtsi。
主 `.dts` 只剩 62 行纯身份。依赖变单向：`peripherals → pmic / pinctrl`。

**教训**：拆文件时必须查双向依赖，不能只看"文件变小了"。

### 2.3 DTS 结构（最终版）

```
dt/rk3588-hz-evm-rk3588.dts              62 行 · 板级身份 + include（叶子）
dt/rk3588-hz-evm-rk3588-pmic.dtsi        360 行 · 电源域
dt/rk3588-hz-evm-rk3588-peripherals.dtsi 398 行 · 外设域
dt/rk3588-hz-evm-rk3588-pinctrl.dtsi     48 行 · 板级 pin 组
```

上游先例：`rk3588-edgeble-neu6a-io.dts` include 3 个 dtsi。每板 include 的
dtsi 数量分布 `{1:188, 2:12, 3:5}`，我们 3 个，在上限内。

---

## 3. 第三轮：外部审查交叉核对（提交 `105b86f`）

主人转来一份外部审查，**没有照单全收，逐条实证**，4 条里只有 2 条真问题：

### 真问题 1（已修）：hdmi1_sound 缺 i2s6_8ch

`hdmi1_sound` 在 `rk3588-extra.dtsi:10`，CPU DAI 是 `&i2s6_8ch`（:22）。
本板开了 sound 没开 DAI，simple-audio-card 会 defer probe 永远挂起。
上游 coolpi-cm5-evb / armsom-w3 开 sound 时都配了 `&i2s6_8ch { status="okay" }`。
已补，与 hdmi0_sound + i2s5_8ch 对称。

### 真问题 2（已修文档）：README avdd 表述矛盾

README 说 "Bringing 750000uV into 837500uV" 是 PMIC boot value、not dts-fixable。
**错**。DTS 里 `regulator-min/max = <837500>`，内核**主动**把 rail 从 750mV 拉到
837.5mV。上游 evb1 用 750000 且挂在 nldo-reg4（本板 nldo-reg3）。
无原理图，**没改电压**，只把 README 改成准确表述 + 标注待原理图核实。
837.5 比 750 高 11.7%，AVDD 模拟供电，**量产前必须和原理图对一下**。

### 驳回 1：extcon 那条 — 依据错，结论也错

审查者说"上游 EVB 带 `extcon = <&usb2phy0>`"。RK3588 全树**不存在**这个属性，
只在 rk3399 有。上游 `rk3588-coolpi-cm5-genbook.dts` 就是
`dr_mode="peripheral"` 且不配 extcon/role-switch。本板固定 gadget 口，写法合法。

### 驳回 2：README DDR 措辞 — 已经是对的

README 现在明确写了 `lp4` slot 服务 LPDDR4/4X。

### 清理项：CONFIG_FASTBOOT_BUF_ADDR

`FASTBOOT_BUF_ADDR=0xc00800` 与 `SYS_LOAD_ADDR` 相同，但
`# CONFIG_USB_FUNCTION_FASTBOOT is not set` → 死配置。删掉（rock-5b 也没设）。

---

## 4. 第一轮审查的三处误判（已推翻）

我最初基于源码推断的三条结论**全是错的**，查证后推翻：

1. **KERNELPATCHDIR="rk35xx-current" 是对的**。`lib/tools/patching.py:84` 把
   `PATCH_DIRS_TO_APPLY` 展开成两个 root dir；manifest 从 root dir 找，
   patch 文件也从 root dir 找。CI 的 `cp -r patch armbian-build/` 让 overlay
   落到 `$SRC/patch/kernel/rk35xx-current`，机制通。

2. **rk8602 主线有驱动**：`drivers/regulator/fan53555.c` 的 of_device_id 里有
   `rockchip,rk8602`。rk8603 主线确实没有，但本板 DTS 用双 compatible 兜底，
   落到 rk8602 驱动，有效。

3. **RK806 regulator 匹配的是节点名**（`dcdc-reg1`），不是 `regulator-name` 属性。
   `rk808-regulator.c:128` 的 `RK806_REGULATOR` 宏里 `.of_match = of_match_ptr(_name)`，
   `_name` 传的是 `"dcdc-reg1"` 这类字符串。

**教训**：按文件名 grep 驱动会漏（fan53555.c 里藏着 rk8602）；推断 of_match
语义前必须看宏展开。

---

## 5. 检查工具链

三个静态检查脚本已入库 `tools/`，不依赖 dtc、不需要内核树：

| 文件 | 作用 |
|---|---|
| `tools/dts_lint.py` | 一键入口 |
| `tools/dts_check.py` | 结构层：label 解析、重复 label、括号配对、引脚冲突、引脚+func 与上游归属比对、供电链、disabled 误用 |
| `tools/dts_binding_check.py` | 语义层：pinctrl-names 合法性、重复属性、disabled supply |

关键设计：
- **先展开 `#include` 再检查**（DTS 预处理后是单一命名空间，逐文件查全是假阳性）
- `--fetch-ref` 从零拉上游参考集（带 429 退避重试）；参考集也可直接用仓库内
  `tools/dts-ref/`（270KB，零网络）
- `--ref` 指向不存在目录时 hard error 退出，不给假阳性报告

**CI 集成**：`.github/workflows/dts-lint.yml` 秒级 lint，paths 只覆盖
`patch/kernel/**/dt/**`、`tools/**`、自身。build.yml 的 paths 收窄到自身，
避免改 lint workflow 也触发 1.5h 全量构建。

**脚本自身踩过的坑**（不修就是假阳性满天飞）：
1. `RE_LABEL_DEF` 缺 `re.M` → 上游 label 收集到 0 个
2. `RE_PHANDLE` 贪婪匹配 `<...>` → 多 phandle 列表只捕获最后一个
3. `rockchip,pins` 多行合并遇夹在中间的注释行就断 → 上游 341 个文件全是这种写法
4. `disabled` 检测不跟踪作用域 → status 全误记到上一个节点
5. 块深度计算：`&cpu_l0 { cpu-supply = <&x>; };` 一行闭合时，起始行的 `{` 必须计入
6. 重复属性检测要限定最外层（`before == 1`），否则子节点属性算到父块
7. `--ref` 存在性检查跑在 `--fetch-ref` 之前 → 新目录永远建不出来
8. `load_upstream()` 只扫 `<ref>/b-*.h`，漏了 `inc/dt-bindings/**/*.h` → CRU 时钟宏没加载

---

## 6. 查过后确认「本板是对的」（别再怀疑）

- **hdmirx_hpd**：官方 nanopc-t6 用**同样的 GPIO1_PD5 + GPIO_ACTIVE_LOW**，
  只是 pin 组名叫 `hdmirx_hpd`。本板改名对齐，写法本身没错。
- **一个状态名对应多个 pin 组**是标准做法（上游 `spi2` 就是
  `pinctrl-0 = <&spi2m2_cs0 &spi2m2_cs1 &spi2m2_pins>` + `pinctrl-names = "default"`）。
- **引脚占用表**（完整算出 53 根）：**无冲突**。
- **i2s5/i2s7 启用但不配 pinctrl-0 是对的**：HDMI 音频走内部 DAI，官方板也只写 status。
- **3 个无消费者的 fixed regulator**（`vcc3v3_mini_pcie`、`vcc_usbhub_rst`、
  `vcc2v8_mipicsi`）是 BSP 遗留，**不要删**——`vcc_usbhub_rst` 控制 GL852G USB hub
  复位，硬件真实存在，只是驱动侧没接上。已在 dtsi 里加注释说明。
- **改名后无旧名字残留**；README 里那处 `pcie2x1l1_pins` 是历史说明，正确。
- **根块用 `/ { ... };`**（上游 `rk3588-base.dtsi:16`、`rk3588-extra.dtsi:9` 同款），
  预处理会合并多个根块，**不要**用 `& {` 或 `&{/}`。

---

## 7. CI 验证记录

| run | 提交 | workflow | 耗时 | 结果 |
|---|---|---|---|---|
| 47646953225 | 0cab967 | build | 1h40m | ✅ success |
| 47647896879 | 957f5a4 | build | 1h07m | ✅ success |
| 47659357822 | 1c566d8 | build（分支） | 1h21m | ✅ success |
| 47667694276 | 1c566d8 | build | 1h11m | ✅ success |
| 47741090069 | d44fffc | build | 1h26m | ✅ success |
| 47741090152 | d44fffc | lint | — | ❌ failure（HTTP 429） |
| 47742380489 | d11c0c9 | lint | — | ✅ success |
| 47762320450 | 105b86f | lint | — | ✅ success |
| 47762320610 | 105b86f | build | 1h29m | ✅ success |

**CI 日志关键证据**（比看绿灯更硬）：
- `ROCKCHIP_TPL=.../rk3588_ddr_lp4_2112MHz_lp4x2133MHz_lp5_2400MHz_v1.20_20250926.bin`
  → 历史记录：当时 binman 输入是 2133MHz blob，现已回滚到官方 v1.24 @2112MHz
- `DTC arch/arm64/boot/dts/rockchip/rk3588-hz-evm-rk3588.dtb` → 拆分后的内核 DTS 编译通过
- `INSTALL .../dtbs/rockchip/rk3588-hz-evm-rk3588.dtb` [97K] → dtb 进入内核产物
- `OK: LPDDR4X @ 2133MHz confirmed` → 历史文案；断言值一直是 `lp4_freq=2112`，文案已修正
- `Armbian Bare DT auto-patch │ rk3588-hz-evm-rk3588-pmic.dtsi` → .dtsi 被复制

**注意**：这环境访问 GitHub release 资产 CDN 会 TLS handshake timeout，
`gh release download` 也失败。产物本身没问题，是本机网络问题。

---

## 8. 待办（需要原理图或硬件才能定）

| 项 | 说明 | 阻塞原因 |
|---|---|---|
| ~~avdd_0v75_s0 电压~~ | **已解除**：BSP `rk3588-rk806-single.dtsi:363-372` 也是 837500，与 mainline 一致。README 的 "vendor BSP 值" 表述准确 | 已核对 BSP 原件 |
| pcie3x4 启用 | BSP 同样 `status="disabled"` + GPIO4_PB6 ACTIVE_HIGH，与 mainline 逐字一致 | 需底板原理图 |
| gmac1 启用 | **BSP 是 `status="okay"`**，mainline 关闭是因为 PHY 无应答（-ENODEV, MDIO addr 3 missing）。**仅记录**：地址已与原理图 strap 核对一致（PHY1=3, YT8531H），不再作为待办反复提醒；后续测试若再现无应答再排查 bring-up 并重开 | 后续测试触发再查 |
| es8388 / sound 启用 | **BSP 是 `status="okay"`**，mainline 关闭是因为 codec I2C 读不到。已按主线重写为 `simple-audio-card` + `adc-keys`，并补齐 es8328 必需的 4 路 supply（见 §14）。**仅记录**：地址 0x11 已核对，后续测试若再现读不到再排查 bring-up 并重开 | 后续测试触发再查 |
| pcf8563 RTC 启用 | **BSP 是 `status="okay"`**，mainline 关闭是因为 probe write error。**仅记录**：I2C6/地址 0x51 已核对一致，不再作为待办反复提醒；后续测试若再现 write error 再排查并重开 | 后续测试触发再查 |
| ~~2133MHz DDR 实测~~ | **已解除**：按主人要求回滚到 Rockchip 官方 v1.24 @2112MHz，2026-12-08 重启日志确认四通道训练成功 | 已完成 |
| ~~vcc_usbhub_rst 接线~~ | **已解除**：原理图核实 GPIO4_PA2 上的 `PCIE_PWREN_H` 与 `4G_DISABLE_L` 是两个独立 net；hub 复位是 GPIO3_PC5，与 BSP 一致 | 已核对网表 |
| ~~hp_det 极性~~ | **已解除**：mainline sound 节点已改用 `simple-audio-card,hp-det-gpios = <&gpio0 RK_PD3 GPIO_ACTIVE_HIGH>`，与 BSP 一致 | 已核对网表 |

---

## 9. BSP 原件交叉验证（2026-12-07）

厂商 SDK（`01_HZ-EVM-RK3588_LINUX6.1_V1.2.0/kernel-6.1`）的板级 DTS 已入库
`docs/bsp-dts/`，用于交叉验证。**核对结果：**

| 项 | BSP | mainline | 结论 |
|---|---|---|---|
| avdd_0v75_s0 | 837500 (`rk3588-rk806-single.dtsi:363`) | 837500 | **一致**，README 表述准确 |
| pcie3x4 | disabled, GPIO4_PB6 ACTIVE_HIGH | 同 | **逐字一致** |
| gmac1 | **okay** | disabled | BSP 启用；mainline 因实测 PHY 无应答关闭，有依据 |
| es8388_sound | **okay**（rockchip,multicodecs-card） | disabled | BSP 启用；mainline 因 codec I2C 读不到关闭，bring-up 规避 |
| pcf8563 | **okay** | disabled | BSP 启用；mainline 因 probe write error 关闭 |
| ~~hp-det-gpio~~ | **GPIO_ACTIVE_HIGH** | `simple-audio-card,hp-det-gpios` 同为 ACTIVE_HIGH | **已解除**：netlist 核对 + 主线绑定修正，见 §14 |
| ~~GPIO4_PA2~~ | mini-PCIe 使能 + BSP 侧 4G 复位（`vcc_4g_rst`） | PCIe2.0 x1 PERST#（`pcie2_1_rst`） | **已解除**：原理图核实是两张独立 net，mainline 正确 |

**BSP 的 es8388_sound 用 `rockchip,multicodecs-card` + `hp-det-gpio` +
`io-channels = <&saradc 3>`（ADC 检测）。这是当时的历史对照；复审后 mainline
已改用 `simple-audio-card` + `adc-keys`（vendor 绑定无主线驱动），见 §14。

**BSP 的 `vcc_4g_rst` 与 `vcc_usbhub_rst` 同名节点名**（`vcc-usbhub-rst`）但
label 不同，能编译。GPIO4_PA2 在 BSP 里同时是 mini-PCIe 使能和 4G 复位 ——
mainline 把它当 PCIe PERST# 用，**这是最需要原理图确认的一根脚**。

---

## 10. BSP → mainline 完整对照（2026-12-07）

逐项核对 `docs/bsp-dts/HZ-EVM-RK3588.dtsi`（1629 行）与 mainline DTS 的差异：

### 已补齐（本轮新增）

| 项 | BSP | mainline 处理 |
|---|---|---|
| `vcc3v3_4g_disable` | GPIO1_PB0 ACTIVE_LOW, 3.3V | **新增**（net `4G_DISABLE_L` 网表核实） |
| sound 节点 ADC 轮询 + 按键 | `keyup-threshold-microvolt` / `poll-interval` / `play-pause-key` | **补入** es8388_sound 节点 |
| `hdmiin-sound` | `rockchip,hdmi` + hdmirx 声卡 | **新增 disabled**（binding 为 BSP 侧，需 mainline 核实后再启用；label 用 mainline 的 `hdmi_receiver`） |
| sdmmc max-frequency | 150MHz | **补入** |

### 核对一致，无需动

- gmac0/gmac1：phy-mode / reset-gpio（GPIO3_PB2/PB7）/ reset-delays / tx_delay / PHY 地址 —— 逐字一致
- es8388：地址 0x11、I2C7、clocks/assigned-clocks —— 一致（mainline 用 `&cru I2S0_8CH_MCLKOUT`，BSP 用 `&mclkout_i2s0`，同一时钟提供者）
- pcf8563：I2C6 @0x51 —— 一致
- uart0/uart7/uart8：pinctrl 组与 BSP 完全一致（uart2 是 mainline 调试串口，BSP 不动）
- USB：u2phy0/1/2/3、usbdp_phy0/1 lane-mux、host0/1 —— 一致
- hdmirx：GPIO1_PD5（net `HDMIIRX_DET_L` 网表核实）+ pinctrl hdmirx_hpd —— 一致（mainline 属性名 `hpd-gpios`，BSP 的 `hdmirx-det-gpios` 是 vendor 名，不换）
- PCIe：pcie2x1l1 mainline 已启用（BSP 反而全关，mainline 领先）；pcie3x4 reset GPIO4_PB6 + vpcie3v3-supply 一致
- 电源树：vcc12v_dcin / vcc5v0_sys / vcc_1v1_nldo_s3 / vcc5v0_host / vcc3v3_pcie30 / vcc_usbhub_rst(GPIO3_PC5) / vcc2v8_mipicsi(GPIO2_PC4) / rk8602+rk8603 CPU buck / NPU buck —— 全部一致
- wdt / i2s5/6/7 / vop / vp0/vp1 —— 一致

### 有意不加（无网表证据或 vendor-only）

| 项 | 不加的原因 |
|---|---|
| hdmi0/hdmi1 `enable-gpios`（GPIO3_PD0 / GPIO4_PA5） | 网表中无 HDMI TX enable net，是核心板级信号；mainline 不设也工作 |
| `hdmirx-det-gpios` 改名 | mainline binding 用 `hpd-gpios`，已正确 |
| pcie20/pcie30_avdd* 固定电源 | 无消费者引用；BSP 自己把所有 PCIe 控制器都关了，mainline 的 pcie2x1l1 不需要它们 |
| wireless_bt / wireless_wlan | 网表无 WiFi/BT net；BSP 也是 disabled |
| `vcc_3v3_sd_s0` 空节点 | mainline sdmmc 用 RK806 的 `vcc_3v3_s3`，等价 |
| sdio 节点 | BSP 的 `sdiom0_pins` label 在 mainline pinctrl 不存在，加了编译不过 |
| can0/can1 节点 | netlist 证实 CAN0/CAN1 都上板（CAN0/1_TX/RX + CANH/CANL），但 mainline 的 `can0`/`can1` label 与 `rockchip,rk3588-canfd` binding 未经编译验证，贸然加会 "Label not found" —— 注释已更新，留待 CAN bring-up 时用上游 binding + can0m0_pins/can1m1_pins 加回 |

---

## 11. 最终工作总结（2026-12-07）

### 仓库状态

- **main HEAD**: `56bbcf5`，28 个提交，工作区干净
- **CI 全绿**: DTS lint（static）+ Build Armbian（真实 dtc 编译 + 内核 + 镜像打包，1h8m46s）
- **产物**: `Armbian-unofficial_26.11.0-trunk_Hz-evm-rk3588_noble_current_6.18.67.img.xz`（617MB，SHA256 已生成）

### 三层验证

| 层 | 状态 |
|---|---|
| DTS 代码（BSP 对照 + 原理图核对 + 补齐） | ✓ |
| 真实 dtc 编译（CI 内核树） | ✓ |
| 完整镜像构建 | ✓ |
| 目标硬件 bring-up | 未验证（需物理板） |

### 本轮（原理图核对）解决的问题

| 项 | 核对结论 |
|---|---|
| GPIO4_PA2 | 评估板上 PCIE_PWREN_H 与 4G_DISABLE_L 是两个独立 net —— mainline 写法正确 |
| es8388 地址 | ADDR 脚 1.8V 上拉 → 0x11，DTS 正确 |
| PHY 地址 | strap 电阻实测 PHY0=1 / PHY1=3，DTS 正确（芯片 YT8531H） |
| pcf8563 | I2C6，固定 0x51，正确 |
| hub 复位 | GPIO3_PC5（与 BSP 一致），RESET# 链核实 |
| hp-det | GPIO + SARADC 双检测；当时写成 multicodecs-card，复审已改为 mainline `simple-audio-card` + `adc-keys`，见 §14 |
| 4G 禁用 | 新增 vcc3v3_4g_disable（GPIO1_PB0） |

### 教训

1. **自写 linter 不能替代真实 dtc**：CI 抓到 "Properties must precede subnodes" 语法错误，
   自写 linter 只做 label 解析抓不到。DTS 改动必须等 CI dtb 步过才算数。
2. **compatible 不是万能开关**：PHY 驱动按芯片 PHY ID 匹配，与节点 compatible 无关；
   双厂商 compatible 列表是无效噪音。
3. **"实测"记录要有日志佐证**：gmac1/es8388/pcf8563 的"实测失败"出处是 review-log
   文字记录，无 boot log 佐证——已降级为"仅记录，后续测试触发再查"。

### 遗留（纯硬件，CI 替代不了）

- gmac1 PHY 无应答（地址已对，bring-up 问题）
- es8388 / pcf8563 I2C 失败（地址都对，硬件层）
- ~~DDR 2133MHz 实测~~（已回滚官方 v1.24 @2112MHz，2026-12-08 重启实测稳定）
- hdmiin-sound 的 `rockchip,hdmi` binding 需 mainline 核实（节点已加，disabled）
- can0/can1 上板但 mainline label 未验证（网表证实 CAN0/CAN1 都接了）

---

## 12. 厂商系统启动日志实测证据（2026-12-07）

主人提供的 eMMC 厂商系统（kernel 6.1.99 / Ubuntu 22.04.5）启动日志，
为第 8/11 节的三个"仅记录"项补上**真实日志佐证**（此前只有文字记录）：

| 项 | 日志证据 | 定性 |
|---|---|---|
| gmac1 PHY 无应答 | `mdio_bus stmmac-1: MDIO device at address 3 is missing` | MDIO 扫到 addr 3 无应答；DTS reg=<3> 与 strap 一致，硬件不响应 |
| pcf8563 probe 失败 | `rtc-pcf8563 6-0051: write_block_data: err=-6` → `probe failed with error -5` | I2C6 @0x51 写失败，芯片不 ACK |
| es8388 I2C 失败 | `ES8323 7-0011: i2c recv Failed` | I2C7 @0x11 读失败，codec 不应答 |

**关键**：这是厂商 6.1.99 内核的日志——同样的硬件在厂商内核上也失败，
三项确认是纯硬件 bring-up 问题，与 mainline DTS 无关。

其他发现：
- `pca954x 4-0070: probe failed` —— 摄像头 I2C mux (TCA9543A) 无应答
- `phy-fd5d4000.syscon:usb2-phy@4000.3: illegal mode` —— u2phy3 模式告警
- HDMI DDC `i2c read time out` 刷屏 —— 两 HDMI 口无显示器，噪音
- eMMC 健康：HS400 正常，C9C761 116GiB（美光），root mmcblk0p8 正常挂载
- hdmirx (fdee0000) probe ok，hdmiin-sound 声卡 card0 注册成功（厂商 binding 工作）
- ALSA 列表只有 hdmiin/hdmi0/hdmi1 —— es8388 声卡因 I2C 失败不在列

---

## 13. 重启验证（2026-12-08）

主人手动重启，完整日志确认：

| 项 | 日志 | 结论 |
|---|---|---|
| DDR v1.24 | `DDR a4ba73facc fwver: v1.24` + `LPDDR4X, 2112MHz` 四通道训练成功 | 官方 bin 工作，2112MHz 稳定 |
| mainline 链 | `U-Boot SPL 2026.07` + `BL31 v2.3-868` + `U-Boot 2026.07` | SPL+ATF+U-Boot 同源自洽 |
| gmac0 PHY | `PHY [stmmac-0:01] driver [Generic PHY]` + MAC `26:a2:b8:e6:e6:97` | PHY0@1 地址对，MAC 自动注入 |
| gmac1 | `Node '/ethernet@fe1c0000' status is 'disabled', skipping` | DTS 正确跳过 |
| root | `mmcblk0p2` + `root=UUID=6b222d06` | SD 启动 |
| eMMC | `mmcblk1: C9C761 116 GiB` | 识别但没用作 root |
| watchdog | `watchdog: watchdog0: watchdog did not stop!` | reboot 时没停，已知噪音 |
| OP-TEE | `WARNING: No OPTEE provided` | mainline 不带 OP-TEE，预期 |
| 完整启动 | systemd → graphical.target → login | 系统完全工作 |

**结论**：重启后正常启动，mainline 链自洽，DDR v1.24@2112MHz 稳定。

### 已知差异补充（2026-12-08）

**OP-TEE**：vendor 系统有 `bl32-v1.19`（OP-TEE），mainline 不带——BL31 启动时
`WARNING: No OPTEE provided by BL2`。预期行为：mainline U-Boot 不集成 OP-TEE。
这块工业评估板不用安全存储/DRM，无影响。

**watchdog**：`wdt { status = "okay"; }`（mainline 与 vendor 一致）。
重启时 `watchdog: watchdog0: watchdog did not stop!`——RK3588 watchdog 是
syscon 型，nowayout（启动后停不掉）。内核打印警告后继续 reboot 流程，
**系统正常重启**（日志证明全程没被狗咬复位）。不影响启动，但 suspend/resume
或长时间关机流程需处理。

---

## 14. 复审（2026-12-09，起点 `b628c535`）

结论：**HEAD 能编译、能启动，无阻断性错误**。静态 lint 0 error / 0 warn；
CI run `48102286602` / `48102347156` 全绿，日志实证两棵 DTB 过真实 dtc、
HS400 patch 应用、DDR 参数断言执行。复审修掉以下问题：

| # | 问题 | 证据 | 修复 |
|---|---|---|---|
| 1 | `sound` 用 `rockchip,multicodecs-card`，mainline v6.18 无此驱动 | GitHub 全树搜索 0 结果；`sound/soc/rockchip/Makefile` 无对应条目；上游 evb1 用 `simple-audio-card` | 改为 `simple-audio-card` + `simple-audio-card,hp-det-gpios`；SARADC 按键拆到标准 `adc-keys` 节点 |
| 2 | `es8388` 缺 4 路 supply | `sound/soc/codecs/es8328.c` 用 `devm_regulator_bulk_get()` 强制取 `DVDD/AVDD/PVDD/HPVDD` | 补 `avcc_1v8_s0` / `vcc_3v3_s0`，对齐上游 evb1 |
| 3 | CI 文案写 2133MHz，断言是 2112MHz | run `48102347156` 日志第 368 行打印 `OK: LPDDR4X @ 2133MHz confirmed` | 改 step 名和成功文案为 2112MHz |
| 4 | `vcc3v3_4g_disable` 注释把低电平说成「使能模块」 | net 名 `4G_DISABLE_L`；mainline `fixed.c` 用 `GPIO_ACTIVE_LOW` + `GPIOD_OUT_HIGH` 驱动物理低电平 | 注释改为「拉低=禁用，启动时模块关闭」，并注明 `enable-active-low` 是 vendor 属性、主线忽略 |
| 5 | README 声称 6.18 无 ISP / RGA | `drivers/media/platform/rockchip/Makefile` 含 `rga/`、`rkisp1/`、`rkvdec/`；硬件日志有 `rockchip-rga fdb80000.rga` | 改为「无 NPU / vendor MPP；RGA、rkisp1、rkvdec 存在」 |
| 6 | CI 匿名 `git clone` 拉 rkbin | 本仓库 `docs/update-img排查记录.md` 已记录共享 Actions IP 匿名 clone 403 | 改用 `actions/checkout@v4` 带 token 认证 |
| 7 | 文档漂移 / 死配置 | review-log 表头停在 `ae9b423`；bsp-dts README、evalboard findings、update-img 记录未同步；`.gitattributes` 残留已删目录 | 全部同步到当前状态，删除 `.gitattributes` |

**遗留（未变）**：gmac1 PHY 无应答、es8388/pcf8563 I2C 失败（硬件 bring-up）；
`hdmiin-sound` 的 `rockchip,hdmi` 仍是 vendor binding（节点 disabled）；
can0/can1 上板但 mainline label 未验证。音频两项修完后，codec 一旦恢复应答
即可按主线绑定 probe；仍 disabled 是因为硬件 I2C 问题未解决。

---

## 15. PHY 自动识别补全（2026-12-09）

走线固定，所以 `phy-mode = "rgmii-rxid"` + `tx_delay = <0x43>` 写死在 DTS，
不随 PHY 型号变化。要补的是「同一 MDIO 地址换 pin-to-pin PHY 时按芯片自动选驱动」。

机制证据（Linux v6.18）：

- `drivers/net/mdio/of_mdio.c:84-87`：compatible 从不匹配 PHY 驱动；
  `:115` 的 `of_mdiobus_child_is_phy()` 只认 `ethernet-phy-ieee802.3-c22/c45`。
- `drivers/net/mdio/fwnode_mdio.c:136-138`：非 C45 且未写 `ethernet-phy-idX.X`
  时走 `get_phy_device()`，由 `get_phy_c22_id()` 读 MDIO 寄存器 2/3 得到 `phy_id`。
- `drivers/net/phy/phy_device.c:589 phy_bus_match()` → `:565
  genphy_match_phy_device()`：`phy_id & phy_id_mask` 匹配驱动；`phy_attach_direct()`
  `:1653-1655` 未命中才回退 `genphy_driver`。
- `drivers/net/phy/motorcomm.c:17-18`：`PHY_ID_YT8531=0x4f51e91b`、
  `PHY_ID_YT8531S=0x4f51e91a`；`:882` 的 `ytphy_rgmii_clk_delay_config()` 按
  `phydev->interface` 写 PHY 侧 RX/TX delay，默认 1950 ps。**Generic PHY 不做这件事。**

改动：

- `config/boards/hz-evm-rk3588.conf` 新增
  `custom_kernel_config__hz_evm_phy_autodetect()`，用 `kernel_config_set_y`
  打开 `CONFIG_REALTEK_PHY` 和 `CONFIG_MOTORCOMM_PHY`。原配置只有
  `CONFIG_DWMAC_MOTORCOMM`（MAC 驱动）和 `CONFIG_REALTEK_PHY_HWMON`，
  缺 PHY 驱动本身，因此 YT8531H 只能落到 Generic PHY。
- DTS 保持 `ethernet-phy-ieee802.3-c22` + `reg`，不写 `ethernet-phy-idX.X`
  （写了会用 DT 的 ID 建设备、跳过读芯片，见 `fwnode_mdio.c:137`）。
- 新增 `tools/phy-detect.sh`，从 `/sys/bus/mdio_bus/devices/*/phy_id` 打印
  实际 silicon ID 和绑定驱动，便于验收。

验收标准：CI 日志出现 `CC drivers/net/phy/motorcomm.o` 且 DTB 编译通过；
板上 `tools/phy-detect.sh` 应显示 `0x4f51e91b / YT8531`，`ethtool -i eth0`
不再显示 `Generic PHY`。gmac1 的 `-ENODEV` 属于硬件不应答，自动识别不覆盖。
