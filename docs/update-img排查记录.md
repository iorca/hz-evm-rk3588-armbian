# update.img 打包步骤排查记录（2026-12-08）

> **状态更新（2026-12-09）**：eMMC update.img 路线已判定为死路，commit
> `0ca1c88` 删除了该 CI 步骤及 `tools/rockchip-pack/`。本文仅作历史排查
> 记录，不再描述当前构建流程。DDR blob 注入仍保留，但已改用带认证的
> `actions/checkout` 拉 rkbin，不再用匿名 `git clone`。

> 背景：`Build update.img for eMMC line flash`（build.yml step 11）连续三次失败
> （runs #38/#39/#40），每次修完再挂。本记录按时间线还原真凶与修复。
> 日志：`gh api repos/iorca/hz-evm-rk3588-armbian/actions/jobs/{id}/logs
> --allow-escape-sequences`（本机 gh 已登录，私有日志可拉）。

## 时间线

| Run | Commit | 症状 | 当时的判断 | 实际死因 |
|-----|--------|------|-----------|---------|
| #38 | 27af24a | exit 1 | （首次引入该 step） | 未定位 |
| #39 | 3b4bb6c | exit 127 | 缺 libcrypto.so.1.0.0 | ✅ 判断正确，但不是唯一问题 |
| #40 | 7c72f33 | exit 127 | symlink .so.3→.1.0.0 不够 | ✅ 判断正确，同上 |
| #41 | 2d50062 | exit 1 | deb 抓取静默死 / img_maker 自失败 | ❌ **git clone 被 403** |

## 真凶（run #41 日志实证）

```
Cloning into '/tmp/pack-tools'...
curl: (22) The requested URL returned error: 403
##[error]Process completed with exit code 1.
```

**`git clone https://github.com/radxa/rockchip-pack-tools.git` 在 Actions runner 上
返回 403**——GitHub Actions runner 是共享 IP，匿名 git 克隆撞限流。afptool/img_maker
根本没机会执行。之前所有对 libcrypto 的分析都对，但链条死在更前面一步。

## 三个独立问题（叠加才凑成三连败）

1. **libcrypto ABI 墙**：`img_maker` 是 OpenSSL 1.0 ABI 二进制（NEEDED
   `libcrypto.so.1.0.0`，ELF NEEDED 段实测）；ubuntu-24.04 runner 只有 OpenSSL 3。
   symlink .so.3→.1.0.0 能让文件存在，但符号解析 load 期失败 → exit 127。
2. **git clone 403**：如上，radxa/rockchip-pack-tools 匿名克隆被限流。
3. **静默失败陷阱**：`curl ... | grep ... | sort | head` 在 grep 空结果时退出 1，
   `set -euo pipefail` 直接杀步骤，`::error::` 注解没机会输出——排查时日志里
   看不到任何线索（run #41 前半段就是这么死的）。

## 修复（d7e33bc，已推送）

1. **vendor 打包工具**：`afptool` + `img_maker` 二进制直接进仓库
   `tools/rockchip-pack/`（git 执行位 100755），workflow 不再 clone 任何外部
   仓库，打包步骤零 git 依赖。
2. **真实 libcrypto**：从 archive pool 抓 `libssl1.0.{0,1,2}` deb（放宽匹配，
   Debian 的 1.0.2 同 soname），`dpkg -x` 解包后 `LD_LIBRARY_PATH` 挂载。
   四镜像兜底：archive.ubuntu.com / security.ubuntu.com / deb.debian.org /
   mirrors.kernel.org。
3. **自诊断注解**：每个失败路径都发 `::error::`，失败命令的输出 tail 折进注解
   ——不看日志也能定位。afptool/img_maker 输出重定向到 /tmp/*.log，失败时
   `tail -15` 进注解。

## 教训

- **exit 127 = 动态库缺失/解析失败**，exit 1 = 脚本自身逻辑失败——两个码分开看。
- **pipefail + grep 空结果 = 静默死亡**：发现型管道必须 `|| true` 兜底，
  否则 set -e 会吞掉所有诊断输出。
- **Actions runner 网络不可靠**（共享 IP 限流 403）：关键二进制 vendor 进仓库，
  别赌外部 clone。
- 排查顺序：先拉日志（gh CLI 可用，别先假定读不到），再修。

## 当前状态

该路线已废弃：`0ca1c88` 移除 `Build update.img for eMMC line flash` step、
删除 `tools/rockchip-pack/`、release 不再附 `Armbian-update.img`；`b628c53`
进一步清掉 release body 里的 eMMC loader 说法。本文件保留为历史记录。

教训仍然有效：
- **exit 127 = 动态库缺失/解析失败**，exit 1 = 脚本自身逻辑失败。
- **pipefail + grep 空结果 = 静默死亡**：发现型管道必须 `|| true` 兜底。
- **Actions runner 网络不可靠**（共享 IP 限流 403）：关键二进制 vendor 进仓库，
  或用带 token 的 `actions/checkout`，别赌匿名 clone。
- 排查顺序：先拉日志（gh CLI 可用），再修。
