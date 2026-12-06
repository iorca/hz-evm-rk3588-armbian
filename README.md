# HZ-EVM-RK3588 Armbian board port

Board support files to build **Armbian** for the **HZ-EVM-RK3588** (Rockchip RK3588 /
RK3588J industrial, vendor: 合众恒跃 / hezuo) using the upstream Armbian build framework.

This repo contains **only the board overlay** — `config/` and `patch/` — plus the
GitHub Actions workflow that clones `armbian/build`, injects these files, and builds
the image. It does **not** fork or vendor the whole Armbian tree.

## Layout

```
config/boards/hz-evm-rk3588.conf                              # board definition
config/bootenv/rk35xx.txt                                     # family bootenv override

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
- `avdd_0v75_s0` regulator "Bringing 750000uV into 837500uV" line is benign and left
  as-is (PMIC boot value, not dts-fixable).
- Peripherals disabled on this conservative bring-up: `gmac1` (2nd GbE, pending PHY
  addr from schematics), `sound` + `es8388` codec, `pcf8563` RTC, and `pcie3x4`
  (boot-hang workaround — PERST# polarity / slot wiring still to be confirmed from
  the baseboard schematic).
- The **U-Boot DTS is deliberately minimal** and separate from the kernel DTS.
  Mainline U-Boot ships a trimmed rk3588 dtsi that lacks most kernel-only nodes
  (vop/gpu/tsadc/hdmi_receiver/…), so anything referenced there must exist in the
  U-Boot tree. GMAC is left out of U-Boot for now.
- Mainline `current` (6.18) has **no** NPU / MPP / ISP / RGA. Those need a separate
  vendor-kernel port; see the `BRANCH=vendor` note above.
