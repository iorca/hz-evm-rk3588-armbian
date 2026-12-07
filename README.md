# HZ-EVM-RK3588 Armbian board port

Board support files to build **Armbian** for the **HZ-EVM-RK3588** (Rockchip RK3588 /
RK3588J industrial, vendor: 合众恒跃 / hezuo) using the upstream Armbian build framework.

This repo contains **only the board overlay** — `config/` and `patch/` — plus the
GitHub Actions workflow that clones `armbian/build`, injects these files, and builds
the image. It does **not** fork or vendor the whole Armbian tree.

## Layout

```
config/boards/hz-evm-rk3588.conf                              # board definition
config/bootenv/hz-evm-rk3588.txt                               # board-specific bootenv
                                                              #   (see "Bootenv isolation" below)

ddr/                                                         # board-specific DDR blob
  rk3588_ddr_lp4_2112MHz_lp4x2133MHz_lp5_2400MHz_v1.20_20250926.bin
  ddrbin_param.txt                                           # Rockchip's param file
  ddrbin_tool.py                                             # Rockchip's official tool
  ddrbin_tool_user_guide.txt                                  # Rockchip's official doc

patch/kernel/rk35xx-current/
  0000.patching_config.yaml                                   # REQUIRED: tells the framework
                                                              #   to copy dt/*.dts into
                                                              #   arch/arm64/boot/dts/rockchip/
                                                              #   and auto-patch the Makefile
  dt/rk3588-hz-evm-rk3588.dts                                 # full Linux device tree

patch/u-boot/v2026.07/
  # No 0000.patching_config.yaml here on purpose.
  # armbian/build already ships the v2026.07 manifest; a local copy would
  # shadow it and drop the dt_upstream_amlogic mapping (see commit 67a14ad).
  0001-add-hz-evm-rk3588-board-target.patch                   # adds TARGET_HZ_EVM_RK3588:
                                                              #   mach-rockchip/rk3588/Kconfig,
                                                              #   board/hezuo/hz-evm-rk3588/*,
                                                              #   include/configs/hz-evm-rk3588.h
  defconfig/hz-evm-rk3588_defconfig                           # -> u-boot configs/
  dt_uboot/rk3588-hz-evm-rk3588-u-boot.dtsi                   # -> u-boot arch/arm/dts/
  dt_upstream_rockchip/rk3588-hz-evm-rk3588.dts               # -> u-boot dts/upstream/src/arm64/rockchip/

.github/workflows/build.yml                                   # CI build -> GitHub Release
```

The rootfs cache used by the build is produced by a separate repo
([`iorca/Armbian-rootfs-dev`](https://github.com/iorca/Armbian-rootfs-dev)) — see
"Rootfs cache reuse" below.

### Why the kernel-side `0000.patching_config.yaml` is mandatory

Armbian's current patch engine reads a per-directory manifest. Without it, files
dropped into `dt/` are **silently ignored** — the build then fails much later (or
ships an image without your board DTS).
`patch/kernel/rk35xx-current/0000.patching_config.yaml` uses `dts-directories` +
`auto-patch-dt-makefile` to copy the DTS and patch the Makefile in the kernel tree.

For U-Boot, **do not add a manifest**. `armbian/build` already ships one for
`v2026.07` that maps `defconfig/`, `dt_uboot/` and `dt_upstream_rockchip/` onto
the U-Boot source tree. A local copy shadows it — ours previously dropped the
`dt_upstream_amlogic` mapping and was removed in commit `67a14ad`.

### Why U-Boot needs a patch (not just a defconfig)

Mainline U-Boot has no `hz-evm-rk3588` target, so `CONFIG_TARGET_HZ_EVM_RK3588`
would be undefined and the build would abort. `0001-…-board-target.patch` adds the
Kconfig symbol, the board directory and `include/configs/hz-evm-rk3588.h`
(following the `rock5b-rk3588` layout). If you bump `BOOTBRANCH` to a newer U-Boot
tag, this patch may need refreshing.

### DDR frequency (LPDDR4X @ 2133 MHz)

This board carries **LPDDR4X**. Rockchip's `rkbin` DDR blobs encode two frequency
slots in their filename — `lp4_<f>MHz_lp5_<f>MHz` — where the `lp4` slot is the
LPDDR4/LPDDR4X frequency and the `lp5` slot is the LPDDR5 one. A single blob
therefore serves both memory types.

Armbian's default for RK3588 is `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_*.bin`,
i.e. **LPDDR4X runs at 2112 MHz**. Rockchip's own tool documentation
(`rkbin tools/ddrbin_tool_user_guide.txt`) states the supported range for RK3588:

```
| RK3588 | LP4/LP4x [306.5MHz - 2133MHz]; LP5: [400MHz - 2750MHz] |
```

So 2112 MHz is Rockchip's conservative general-purpose setting, not the ceiling.

**This repo ships a board-specific blob with the LPDDR4X slot raised to the
official maximum of 2133 MHz**, generated with Rockchip's own `ddrbin_tool.py`.
The diff against the upstream blob is exactly one parameter:

```
lp4x_freq=2112  ->  lp4x_freq=2133
```

Everything else is byte-identical — `channel mask=15`, `first_init_dram_type=8`
(LPDDR4X), `dfs_disable=0`, `boot_fsp=0`, and all DRAM timings. This was verified
by reading the blob back with the same official tool:

```bash
cd ddr
python3 ddrbin_tool.py rk3588 -g gen_param.txt <blob>
grep -E "lp4_freq|lp4x_freq|first_init_dram_type" gen_param.txt
```

To rebuild the blob from scratch:

```bash
cd ddr
python3 ddrbin_tool.py rk3588 -g base_param.txt \
    <upstream-rk3588-ddr-blob>.bin          # export upstream params
sed -i 's/^lp4x_freq=.*/lp4x_freq=2133/' base_param.txt
cp <upstream-rk3588-ddr-blob>.bin my.bin
python3 ddrbin_tool.py rk3588 base_param.txt my.bin
```

The blob is injected into the build by the CI workflow. Armbian resolves
`DDR_BLOB` relative to `RKBIN_DIR` (`<armbian-build>/cache/sources/rkbin-tools`),
so the workflow pre-clones `armbian/rkbin` and copies the blob into `rk35/`.

> ⚠️ **Raising the DDR frequency is a hardware-dependent change.** If the
> LPDDR4X particles or the board's routing/PCB cannot sustain 2133 MHz, the
> failure mode is a DDR training failure — the board does not boot at all, with
> no kernel output. Rockchip ships no ready-made 2133 MHz LPDDR4X blob (the
> `lp4` slot in `rkbin bin/rk35/` only comes as 1848 or 2112 MHz), which is
> consistent with 2133 being a per-board tuning value rather than a shipping
> default. **Always validate on the actual target board before production.**

### Bootenv isolation

This board ships its own `config/bootenv/hz-evm-rk3588.txt` and points
`BOOTENV_FILE` at it from the `post_family_config` hook.

It deliberately does **not** ship a `config/bootenv/rk35xx.txt`. `rk35xx.txt` is the
**family-wide** bootenv for `rk3566` / `rk3568` / `rk3576` / `rk3588` alike
(`rockchip64_common.inc` sets `BOOTENV_FILE='rk35xx.txt'` for those SoCs). Because
the CI injects this overlay with `cp -r config armbian-build/`, a `rk35xx.txt` here
would **overwrite** the upstream file for every board built from the same tree — and
since this one sets `console=serial` while upstream sets `console=both`, the other
rk35xx boards would silently lose their VGA console.

`BOOTENV_FILE` must be set from the `post_family_config` hook, not from the top of
the board conf: the family config is sourced *after* the board conf and would
overwrite it.

## Build via GitHub Actions

Push to `main`, or run **Actions → Build Armbian → Run workflow**. The image is
published as a **GitHub Release** (tag `armbian-<run>.<attempt>`) with the
`.img.xz` (xz-compressed) and `.img.txt` as release assets.

`compile.sh` runs under `sudo`: it registers qemu binfmt handlers, sets up loop
devices, mounts and chroots into the target rootfs. Running it as the unprivileged
`runner` user aborts early.

The raw `.img` is ~3 GB and exceeds GitHub's 2 GB per-file limit, so the workflow
always xz-compresses it. `BUILD_MINIMAL` defaults to `no` (full image). Releases are
permanent, unlike artifacts which expire.

## Rootfs cache reuse

The rootfs stage is the slowest part of a full build (Armbian debootstraps a whole
Debian userspace and chroots into it — 20-40 minutes). It is built **once** and
reused by every subsequent image build.

**It is produced by a separate repo: [`iorca/Armbian-rootfs-dev`](https://github.com/iorca/Armbian-rootfs-dev).**

The split exists because the rootfs is **not a board artifact**. The cache name

```
rootfs-<ARCH>-<RELEASE>-<cache_type>_<yyyymm>-<AGGREGATED_ROOTFS_HASH>-H<hooks>-B<bash>.tar.zst
```

carries no board name, and measurement on one `armbian/build` revision confirms it:

| built with | computed cache id | `cache_type` |
|---|---|---|
| `BOARD=hz-evm-rk3588` + this repo's overlay | `de3dd0bda694-H6eccde-Bf1b6db` | `cli` |
| `BOARD=rock-5b`, no overlay at all | `de3dd0bda694-H6eccde-Bf1b6db` | `cli` |

Identical. A rootfs build never reads `patch/kernel/` or `patch/u-boot/`, and this
board's `PACKAGE_LIST_BOARD` lands in the **image**-level package set
(`AGGREGATED_PACKAGES_IMAGE`), not the rootfs one. So none of this repo's files need
to travel to the rootfs repo.

**`build.yml`** consumes it before building:

```bash
gh release download armbian-rootfs-cache \
  --repo iorca/Armbian-rootfs-dev \
  --pattern '*.tar.zst' \
  --dir armbian-build/cache/rootfs \
  --clobber
```

Note `--repo`: the asset lives over there. The step is `continue-on-error`, so a
missing Release degrades to "Armbian rebuilds the rootfs" and never breaks a build.

### Keeping the two repos in sync

`ARMBIAN_BUILD_SHA` must be **the same in both repos** — `B<bash>` and the aggregated
package-list hash both move when it does. When you bump it here, re-run
`Armbian-rootfs-dev`'s workflow, otherwise the cache id stops matching and the
rootfs silently gets rebuilt every time (slower, never wrong).

Full detail on the naming scheme and its invalidation rules lives in that repo's
README.

## Build locally

Pin `armbian/build` to the same revision the workflows use, so the rootfs cache
published in the Release is still valid for your build:

```bash
git init armbian-build && cd armbian-build
git remote add origin https://github.com/armbian/build
git fetch --depth 1 origin 04108a20e5de1c956425b3f5a2a7cba47ba829b8
git checkout FETCH_HEAD
cd ..
cp -r config patch armbian-build/
cd armbian-build
sudo ./compile.sh BOARD=hz-evm-rk3588 BRANCH=current RELEASE=noble \
                 BUILD_DESKTOP=no BUILD_MINIMAL=no KERNEL_CONFIGURE=no EXPERT=yes
```

To reuse a published rootfs, drop it in place first:

```bash
mkdir -p armbian-build/cache/rootfs
gh release download armbian-rootfs-cache \
   --repo iorca/Armbian-rootfs-dev \
   --pattern '*.tar.zst' \
   --dir armbian-build/cache/rootfs
```

## Board DTS layout

The kernel-side board tree is split the way upstream boards do it
(cf. `rk3588-edgeble-neu6a-io.dts`):

```
patch/kernel/rk35xx-current/dt/
  rk3588-hz-evm-rk3588.dts              board identity, top-level nodes, includes
  rk3588-hz-evm-rk3588-pmic.dtsi        fixed rails, RK806 (SPI2), rk8602/rk8603, cpu-supply
  rk3588-hz-evm-rk3588-peripherals.dtsi USB, HDMI, GMAC, storage, UART, PCIe, audio
  rk3588-hz-evm-rk3588-pinctrl.dtsi     board-specific pin groups
```

Armbian's `dts-directories` handling copies **all** files from `dt/` into
`arch/arm64/boot/dts/rockchip/`, but only the `.dts` into the Makefile
(`dt_makefile_patcher.py:275`). The `.dtsi` files therefore take part in
preprocessing via relative `#include` without appearing as standalone DT targets.

## Checking the DTS without a full build

`tools/dts_lint.py` runs two static checkers over the **include-expanded** tree
(DTS preprocessing yields one namespace, so checking files in isolation
produces false positives). It covers label resolution, duplicate labels,
bracket/quote balance, pin conflicts (including pin-function versus upstream
ownership), supply chains, `pinctrl-names` validity, and disabled-node misuse.

```bash
python3 tools/dts_lint.py \
  patch/kernel/rk35xx-current/dt/rk3588-hz-evm-rk3588.dts \
  --ref tools/dts-ref
```

The minimal upstream reference set (Linux 6.18 rk3588 dtsi + dt-bindings
headers, ~270 KB) is committed under `tools/dts-ref/`, so this works with
no network and no kernel checkout. `--fetch-ref` is still available to
refresh it from upstream if needed.

No `dtc` is needed. This is a static checker, **not a replacement for
dtc** — `build.yml` runs the real compiler during the kernel build.

## Notes / status

- Only `BRANCH=current` (mainline 6.18) is supported. `BRANCH=vendor` deliberately
  fails fast: this overlay has no BSP-6.1 board DTS, and the vendor family patch dir
  (`rk35xx-vendor-6.1`) does not contain one, while `BOOT_FDT_FILE` hardcodes
  `rockchip/rk3588-hz-evm-rk3588.dtb`. Adding vendor support needs a separate
  BSP-6.1 DTS plus its own `KERNELPATCHDIR`; it is not a flag flip.
- SoC is treated as a **full RK3588** (conservative). `rk3588.dtsi` is included, **not**
  `rk3588j.dtsi` (the `-j` variant would only downclock the OPPs).
- Boot chain: `BOOT_SCENARIO="binman"` — DDR/BL31 come from `rkbin` blobs, U-Boot
  produces `u-boot-rockchip.bin` via binman, deployed with `dd … bs=32k seek=1`.
- `cpufreq` "unlisted initial frequency" warning fixed by adding `opp-1008000000`
  to `cluster1_opp_table` / `cluster2_opp_table` (big cores handed to the kernel at
  1008 MHz by mainline U-Boot).
- `avdd_0v75_s0` is defined in the board DTS with `regulator-min/max-microvolt =
  <837500>`, so the kernel actively programs the rail from the RK806 boot value
  of 750 mV up to 837.5 mV — the "Bringing 750000uV into 837500uV" log line is a
  **consequence of the DTS**, not an unfixable PMIC boot artifact. The 837.5 mV
  value comes from the vendor BSP and is 11.7% above the 750 mV used by upstream
  `rk3588-evb1-v10.dts` (which places `avdd_0v75_s0` on `nldo-reg4`, not `reg3`).
  **Unverified against this board's schematic** — confirm the AVDD rail voltage
  before production. If the rail should be 750 mV, change both min/max to
  `<750000>` in `rk3588-hz-evm-rk3588-pmic.dtsi`.
- Peripherals disabled on this conservative bring-up (record-only, re-enable only
  if the problem reappears in testing): `gmac1` (PHY addr 3 confirmed against the
  schematic strap; bring-up failure is not an address issue), `sound` +
  `es8388` codec (addr 0x11 confirmed), `pcf8563` RTC (I2C6, addr 0x51 confirmed),
  and `pcie3x4` (PERST# polarity confirmed against the schematic;
  `PCIE30X4_RST` net exists, GPIO4_PB6 ACTIVE_HIGH matches the BSP).
  `hdmiin-sound` (HDMI-RX audio card) is also present but disabled: the
  `rockchip,hdmi` sound-card binding is BSP-side, needs a mainline check
  before enabling. New this round: `vcc3v3_4g_disable` (GPIO1_PB0,
  net `4G_DISABLE_L`), the sound node's ADC polling + play/pause key,
  and sdmmc `max-frequency = <150000000>`.
- `pcie2x1l1` (PCIe 2.0 x1, PHY = `combphy2_psu`) uses the upstream pin groups
  `pcie2_1_rst` / `pcie3_reset` and `reset-gpios = <&gpio4 RK_PA2 …>`, matching
  upstream `rk3588-evb1-v10.dts`. An earlier version of this DTS defined its own
  `pcie2x1l1_pins` on GPIO4_PA0/PA1 — those two pins are `pcie30x1m1_1_clkreqn` /
  `pcie30x1m1_1_waken` (PCIe **3.0** x1 signals) in
  `rk3588-base-pinctrl.dtsi`, so the hand-written group was claiming PCIe3.0 x1
  pins for PCIe2.0 x1. Do not reintroduce it; PCIe 2.0 x1 needs no extra pinctrl
  beyond the reset pin.
- CPU/NPU rails are on two I2C bucks: `rk8602` (i2c0 @0x42 → `vdd_cpu_big0_s0`),
  `rk8603` (i2c0 @0x43 → `vdd_cpu_big1_s0`) and `rk8602` (i2c1 @0x42 →
  `vdd_npu_s0`). Mainline 6.18 has **no** `rockchip,rk8603` binding, but
  `drivers/regulator/fan53555.c` matches `rockchip,rk8602`, so the rk8603 node
  declares `"rockchip,rk8603", "rockchip,rk8602"` and falls back to the rk8602
  driver. `fcs,suspend-voltage-selector` is a mainline property
  (`fcs,fan53555.yaml`), not a vendor-only one.
- The **U-Boot DTS is deliberately minimal** and separate from the kernel DTS.
  Mainline U-Boot ships a trimmed rk3588 dtsi that lacks most kernel-only nodes
  (vop/gpu/tsadc/hdmi_receiver/…), so anything referenced there must exist in the
  U-Boot tree. GMAC is left out of U-Boot for now.
- `combphy2_psu` is a **shared** PHY (PCIe2 x1 / USB3 `usb_host2_xhci` / SATA).
  It is `okay` in the kernel DTS (drives `pcie2x1l1`) but `disabled` in the U-Boot
  DTS, where none of its three consumers is enabled.
- Mainline `current` (6.18) has **no** NPU / MPP / ISP / RGA. Those need a separate
  vendor-kernel port; see the `BRANCH=vendor` note above.
