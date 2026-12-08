# HZ-EVM-RK3588 SD 卡启动操作指南

**目标**：从 SD 卡启动 Armbian（mainline 内核 + mainline DTS），eMMC 里的厂商系统不被动。

**病根**：Armbian .img 的 LBA0 是 GPT，不是 Rockchip IDB——ROM 从 SD 启动读 LBA0 期望 IDB，读到 GPT 就 "unknown raw ID 0 0 0"，fallback eMMC，vendor SPL 加载 mainline ATF 混搭链在 DDR init 后崩，循环重启。

**方案**：vendor IDB 放 SD LBA0（vendor 链自洽，已知能起）+ TFTP 加载 mainline 内核 + SD rootfs（内核自己挂，绕开 vendor U-Boot 老 ext4 驱动）。

---

## 一、准备（PC 端）

### 1.1 提取 Armbian 内核和 dtb

```bash
# 解压 Armbian 镜像
xz -dc Armbian-*.img.xz > Armbian.img

# 提取 bootfs 分区（LBA 32768 = 偏移 16MB，256MB 大小）
# 用 7-Zip 或 dd 提取：
dd if=Armbian.img of=bootfs.img bs=512 skip=32768 count=524288

# 从 bootfs FAT 分区提取 Image 和 dtb
# Windows: 用 7-Zip 直接打开 bootfs.img（识别为 FAT），拷 Image 和 *.dtb
# Linux: mount -o loop bootfs.img /mnt && cp /mnt/Image /mnt/*.dtb ./

# 确认文件
ls -la Image rk3588-hz-evm-rk3588.dtb
```

### 1.2 开 TFTP server

**Windows**：
- 下载 tftpd32（https://tftpd32.jounin.net/）
- 选根目录（放 Image 和 dtb），启动

**Linux**：
```bash
sudo apt install tftpd-hpa
sudo systemctl enable tftpd-hpa
# 配置 /etc/default/tftpd-hpa: TFTP_DIRECTORY="/srv/tftp"
sudo mkdir -p /srv/tftp
cp Image rk3588-hz-evm-rk3588.dtb /srv/tftp/
```

### 1.3 确认网络

PC 网线直连板子 eth0（gmac0，板上唯一确认能用的网口）。

PC IP：`192.168.1.100`（静态）
板子 IP：`192.168.1.50`

---

## 二、刷 SD 卡

### 2.1 vendor IDB 刷 SD LBA0

vendor 发布包里有 `MiniLoaderAll.bin`（合法 IDB + vendor SPL+ATF+U-Boot 链）。

**RKDevTool**：
1. 打开 RKDevTool，USB 连板子（RECOVERY 键 + 上电进 loader 模式）
2. 切到 "Upgrade to SD card" 模式
3. 只刷 `bootloader` 条目 = `MiniLoaderAll.bin`（不选 update.img）

**upgrade_tool CLI**：
```bash
upgrade_tool di bootloader "E:\Arm_开发\RK3588\HZ-EVM-RK3588_Ubuntu22_PD_Release_v1.1.0_20250708\MiniLoaderAll.bin"
```

### 2.2 Armbian rootfs 刷 SD 后面分区

从 Armbian .img 提取 rootfs 分区（LBA 557056 = 偏移 272MB，3143MB 大小）：

```bash
# Linux
dd if=Armbian.img of=rootfs.img bs=512 skip=557056 count=6428864
# 或直接刷整卡（IDB 已在 LBA0，rootfs 在后面分区）
dd if=Armbian.img of=/dev/sdX bs=4M
```

**Windows**：用 Rufus 或 Win32 Disk Imager 刷整卡（LBA0 的 vendor IDB 会被 Armbian GPT 覆盖——但没关系，ROM 从 SD 读 IDB 时用的是 vendor IDB，不是 GPT）。

**注意**：如果刷整 Armbian .img，LBA0 会变成 GPT。需要在刷完后**只重写 LBA0 为 vendor IDB**：

```bash
# 只刷 LBA0（vendor IDB），保留 Armbian GPT + rootfs
dd if=MiniLoaderAll.bin of=/dev/sdX bs=512 seek=0 count=1
```

或者用 RKDevTool 的 "Update to SD card" 刷 vendor update.img（覆盖整卡，包括 rootfs）——但这样 rootfs 是 vendor 的不是 Armbian 的。

**推荐**：刷整 Armbian .img（Rufus），然后只重写 LBA0 为 vendor IDB。

---

## 三、U-Boot 串口加载内核

### 3.1 进 U-Boot 控制台

SD 插板子，上电，串口终端（115200）。

ROM 从 SD 读 vendor IDB → vendor SPL → vendor U-Boot（自洽链，不循环）。

在 `Hit key to stop autoboot` 时按 **CTRL+C**：

```
=> 
```

### 3.2 网络配置

```
=> setenv serverip 192.168.1.100
=> setenv ipaddr 192.168.1.50
=> ping 192.168.1.100
```

确认 ping 通。

### 3.3 加载内核

```
=> tftpboot 0x40080000 Image
=> tftpboot 0x48000000 rk3588-hz-evm-rk3588.dtb
```

### 3.4 启动

```
=> setenv bootargs "console=ttyFIQ0 root=/dev/mmcblk1p2 rootwait rw earlycon=uart8250,mmio32,0xfeb50000"
=> booti 0x40080000 - 0x48000000
```

### 3.5 验证

内核起来后：

```bash
cat /proc/cmdline          # 确认 root=/dev/mmcblk1p2（SD 启动）
lsblk                      # rootfs 在 mmcblk1（mmcblk0 是 eMMC）
dmesg | grep -i hz-evm     # 确认 mainline DTS
uname -a                   # 确认 6.18 内核
```

---

## 四、固化 U-Boot 环境变量（可选）

如果每次都要手动加载内核，把环境变量固化：

```
=> setenv bootcmd "ping 192.168.1.100; if test $? -eq 0; then tftpboot 0x40080000 Image; tftpboot 0x48000000 rk3588-hz-evm-rk3588.dtb; setenv bootargs console=ttyFIQ0 root=/dev/mmcblk1p2 rootwait rw earlycon=uart8250,mmio32,0xfeb50000; booti 0x40080000 - 0x48000000; else booti 0x40080000 - 0x48000000; fi"
=> saveenv
```

---

## 五、排错

| 症状 | 原因 | 解决 |
|---|---|---|
| `unknown raw ID 0 0 0` | LBA0 不是 IDB | 重刷 vendor MiniLoaderAll.bin 到 LBA0 |
| `mmc: no card present` | 卡没插或检测脚不对 | 确认卡插好；`mmc list` 看 mmc 1 |
| `Failed to mount ext2` | vendor U-Boot 老 ext4 驱动读不了现代格式 | 走 TFTP（本方案已绕开） |
| `ping timeout` | 网络不通 | 确认网线直连、IP 配置、eth0 是 gmac0 |
| `tftpboot: file not found` | TFTP server 没开或路径错 | 确认 PC TFTP 目录有 Image + dtb |
| kernel panic / DDR init fail | mainline ATF + vendor SPL 混搭 | 本方案用 vendor 整链，不混搭 |

---

## 六、文件清单

| 文件 | 来源 | 用途 |
|---|---|---|
| `MiniLoaderAll.bin` | vendor 发布包 | SD LBA0 的 vendor IDB+链 |
| `Armbian-*.img.xz` | CI 产物 | rootfs 分区源 |
| `Image` | Armbian bootfs | mainline 内核（TFTP） |
| `rk3588-hz-evm-rk3588.dtb` | Armbian bootfs | mainline DTS（TFTP） |
