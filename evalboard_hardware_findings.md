
## 第二轮核对（同日深入网表后）

### 7. USB hub 复位 GPIO —— mainline 已正确
BSP dts 明确写 `gpio = <&gpio3 RK_PC5 GPIO_ACTIVE_HIGH>`（不是 GPIO1_PB2，
那是 mini-PCIe 使能）。mainline 的 `vcc_usbhub_rst` 同为 GPIO3_PC5，一致。
板上链：USB_HUB_RESET net ← CON-4 → 电阻 ie1680 → GLI8024-48 RESET#(pin13)。
**无需改。**

### 8. hp-det —— mainline 原来完全没配，已补
板上同时存在 `HP-DET-GPIO`（GPIO0_PD3）和 `SARADC_VIN3_HP_HOOK`（saradc ch3），
BSP 两者都用。mainline 原来用 simple-audio-card，**没有任何 jack 检测配置**。
现改为 mainline `simple-audio-card` + `simple-audio-card,hp-det-gpios`
（GPIO0_PD3 ACTIVE_HIGH）+ 独立 `adc-keys`（saradc ch3），不引入 vendor-only
的 `rockchip,multicodecs-card`（主线无驱动，见 `docs/review-log.md` §14）。
板上**没有** hp-con net → 不加 hp-con-gpio
（BSP 的 GPIO3_PD5 在本板无对应网络，是 BSP 冗余声明）。

### 最终结论
原理图核对后，DTS 侧硬件问题全部处理完毕：
- GPIO4_PA2：正确（两个独立 net）
- es8388 地址 0x11：正确
- PHY 地址 1/3：正确（YT8531H）
- pcf8563：正确
- hub 复位 GPIO3_PC5：正确
- jack 检测：已补全（mainline simple-audio-card + GPIO + SARADC adc-keys）
剩余纯硬件 bring-up：gmac1 PHY 无应答、es8388/pcf8563 I2C 失败。
DDR 2133MHz 实验已回滚到 Rockchip 官方 v1.24 @2112MHz，2026-12-08 重启日志
确认四通道训练成功，不再是待办。音频 DTS 已改为 mainline `simple-audio-card`
（见 `docs/review-log.md` §14），但 codec 仍因 I2C 不应答保持 disabled。
