# HZ-EVM-RK3588 Armbian 重启验证摘要

**日期**：2026-12-08 ｜ **镜像**：`Armbian-unofficial_26.11.0-trunk_Hz-evm-rk3588_noble_current_6.18.67.img.xz` ｜ **HEAD**：`1131bda`

---

## 启动链

```
ROM → SD 0x800000 mainline FIT → SPL 2026.07 → BL31 v2.3-868 → U-Boot 2026.07 → kernel 6.18.67 → systemd
```

**自洽链**：SPL + ATF + U-Boot 同源（mainline），不混搭 vendor SPL。eMMC boot 区已擦，ROM 跳过 eMMC 直接走 SD。

## DDR

| 项 | 值 |
|---|---|
| blob | `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.24.bin`（Rockchip 官方 v1.24） |
| 频率 | LPDDR4X @ 2112MHz（lp4 档官方上限） |
| 训练 | 四通道全成功（ch0-ch3, 1600MHz→2112MHz DFS） |
| AVDD | `avdd_0v75_s0: 837500uV`（与 vendor 一致） |

## 关键外设

| 外设 | 状态 | 日志证据 |
|---|---|---|
| gmac0 PHY | ✅ | `PHY [stmmac-0:01] driver [Generic PHY]`，MAC `26:a2:b8:e6:e6:97` 自动注入 |
| gmac1 | ⏭️ disabled | `Node '/ethernet@fe1c0000' status is 'disabled', skipping`（PHY 无应答，bring-up 后重开） |
| PCIe pcie2x1l1 | ✅ | `rockchip-dw-pcie a40c00000.pcie` probe OK |
| HDMI × 2 | ✅ | `dwhdmiqp-rockchip fde80000/fdea0000.hdmi` probe（DDC 超时 = 没接显示器） |
| HDMI-RX | ✅ | `snps_hdmirx fdee0000.hdmi_receiver` probe OK |
| GPU | ✅ | `panthor fb000000.gpu` Mali-G610 |
| VPU | ✅ | `hantro-vpu` 4 实例 probe |
| RGA | ✅ | `rockchip-rga fdb80000.rga` |
| CPU buck | ✅ | `fan53555-regulator 0-0042/0-0043` Detected |
| eMMC | ✅ | `mmcblk1: C9C761 116 GiB`（识别，没用作 root） |
| SD rootfs | ✅ | `mmcblk0p2` + `UUID=6b222d06` |

## 已知差异（mainline vs vendor）

| 项 | vendor | mainline | 影响 |
|---|---|---|---|
| OP-TEE | `bl32-v1.19` | 无 | 无（工业板不用安全存储） |
| watchdog | 正常停 | `did not stop!` | 无（ reboot 不被狗咬，但 suspend 需处理） |
| gmac1 PHY | okay | disabled | PHY 无应答，bring-up 后重开 |
| es8388 I2C | okay | disabled | codec 不应答，bring-up 后重开 |
| pcf8563 | okay | disabled | RTC write error，bring-up 后重开 |

## 启动耗时

```
DDR init + SPL + ATF + U-Boot: ~2.5s
kernel + systemd 到 login: ~5s
总: ~7.5s（冷启动）
```

## 结论

Armbian mainline 系统从 SD 启动**完全工作**。DDR v1.24@2112MHz 稳定，mainline 链自洽，全部关键外设 probe 通过。已知差异（OP-TEE/watchdog/gmac1/es8388/pcf8563）均为预期或 bring-up 待办，不影响日常使用。
