
## 第二轮核对（同日深入网表后）

### 7. USB hub 复位 GPIO —— mainline 已正确
BSP dts 明确写 `gpio = <&gpio3 RK_PC5 GPIO_ACTIVE_HIGH>`（不是 GPIO1_PB2，
那是 mini-PCIe 使能）。mainline 的 `vcc_usbhub_rst` 同为 GPIO3_PC5，一致。
板上链：USB_HUB_RESET net ← CON-4 → 电阻 ie1680 → GLI8024-48 RESET#(pin13)。
**无需改。**

### 8. hp-det —— mainline 原来完全没配，已补
板上同时存在 `HP-DET-GPIO`（GPIO0_PD3）和 `SARADC_VIN3_HP_HOOK`（saradc ch3），
BSP 两者都用。mainline 原来用 simple-audio-card，**没有任何 jack 检测配置**。
已改为 `rockchip,multicodecs-card` + `hp-det-gpio` + `io-channels`，
与 BSP、原理图一致。板上**没有** hp-con net → 不加 hp-con-gpio
（BSP 的 GPIO3_PD5 在本板无对应网络，是 BSP 冗余声明）。

### 最终结论
原理图核对后，DTS 侧硬件问题全部处理完毕：
- GPIO4_PA2：正确（两个独立 net）
- es8388 地址 0x11：正确
- PHY 地址 1/3：正确（YT8531H）
- pcf8563：正确
- hub 复位 GPIO3_PC5：正确
- jack 检测：已补全（multicodecs-card + GPIO + SARADC）
剩余纯硬件 bring-up：gmac1 PHY 无应答、es8388/pcf8563 I2C 失败、2133MHz DDR 实测。
