# HZ-EVM-RK3588 SD 卡启动操作指南

**目标**：从 SD 卡启动 Armbian（mainline 内核 + mainline DTS），eMMC 里的厂商系统不被动。

**已验证**：2026-12-08，主人擦掉 eMMC boot 区 + 刷 Armbian .img 到 SD，启动成功。

---

## 病根（已纠正）

之前 SD 启动失败的真正原因**不是** LBA0 无 IDB（Armbian .img 的 LBA0 是 GPT，但 Rockchip ROM 会 fallback 扫描 0x800000 的 FIT）。

真正原因是 **eMMC 里的 vendor SPL 加载 mainline ATF 混搭**：ROM 从 SD 读到 mainline FIT（0x800000），但 eMMC 的 vendor SPL 先被加载，vendor SPL 不认 mainline ATF 的握手数据 → DDR init 后崩 → 循环。

**解决**：擦掉 eMMC boot 区，ROM 跳过 eMMC，直接走 SD 的 mainline 自洽链（SPL+ATF+U-Boot 同源）→ 正常启动。

---

## 操作步骤

### 1. 擦 eMMC boot 区

**RKDevTool**：
1. RECOVERY 键 + 上电进 loader 模式
2. Garbage Write → 起始扇区 `0` → 扇区数 `8192`（4MB，覆盖 bootloader 区，不碰用户数据）
3. 确认

**upgrade_tool CLI**：
```bash
upgrade_tool ef garbage-write 0 0x2000   # 8192 扇区 = 4MB
```

### 2. 刷 Armbian .img 到 SD

```bash
# Linux
xz -dc Armbian-*.img.xz | dd of=/dev/sdX bs=4M

# Windows: Rufus / Win32 Disk Imager / balenaEtcher 刷整卡
```

### 3. 上电

ROM 读 eMMC LBA0 → 垃圾（已擦）→ 跳过 eMMC → 读 SD 0x800000 → mainline FIT → 启动。

### 4. 验证

```bash
cat /proc/cmdline          # root=UUID=... mmcblk0p2 = SD 启动
lsblk                      # rootfs 在 mmcblk0（SD），mmcblk1 是 eMMC
dmesg | grep -i hz-evm     # 确认 mainline DTS
uname -a                   # 6.18.67-current-rockchip64
```

---

## 启动日志关键证据（2026-12-08 验证）

| 项 | 日志 | 结论 |
|---|---|---|
| root | `root=UUID=6b222d06...` + `mmcblk0p2` | SD 启动 |
| eMMC | `mmcblk1: C9C761 116 GiB`（识别） | eMMC 没被动 |
| gmac0 PHY | `PHY [stmmac-0:01] driver [Generic PHY]` | PHY0@1 地址对 |
| PCIe | `rockchip-dw-pcie a40c00000.pcie` probe OK | pcie2x1l1 工作 |
| HDMI/hdmirx | 两个 HDMI probe + `snps_hdmirx fdee0000` OK | 显示工作 |
| GPU/VPU/RGA | panthor + hantro-vpu + rga 全 probe | 多媒体工作 |
| DDR AVDD | `avdd_0v75_s0: 837500-837500uV` | 与 vendor 一致 |

---

## 注意

- 擦 eMMC boot 区后 eMMC 里厂商系统 bootloader 没了（rootfs 还在但起不来）——这就是"擦掉"的代价
- eMMC rootfs 完好，想恢复厂商系统需要重新刷 vendor bootloader
- Armbian .img 的 GPT 有警告（`GPT:7004159 != 62521343`），不影响启动
