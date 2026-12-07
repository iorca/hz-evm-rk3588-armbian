#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DTS 结构检查器（不依赖 dtc）

用途：在没有 dtc 的环境里，对板级 DTS 做结构性检查，覆盖：
  1. 括号 / 分号 / 标签语法平衡
  2. &label 引用是否可解析（板内定义 + 上游 dtsi + dt-bindings 宏）
  3. 板内 label 与上游 label 是否重复（dtc: duplicate label，致命）
  4. GPIO / pinctrl 引脚冲突（同脚多角色）
  5. pinctrl-0 引用的 pin 组是否存在
  6. regulator 节点与 cpu-supply 的引用一致性
  7. include 链是否完整

用法:
  python dts_check.py <board.dts> [--ref <ref_dir>]

参考目录需含上游 dtsi（k-*.dtsi）与 dt-bindings 头（b-*.h）。
"""

import re
import sys
import os
import glob
import argparse
from collections import defaultdict

# ---------------------------------------------------------------- 解析基础设施

# 一个节点可以有多个 label:  vdd_gpu_s0: vdd_gpu_mem_s0: dcdc-reg1 {
# 所以要反复匹配 label 前缀，直到遇到真正的 node 名 + {
# ---------------------------------------------------------------- 参考集自动获取

def fetch_ref_dir(dest):
    """下载检查所需的最小上游参考集到 dest，返回是否全部成功。

    先看 dest 是否已有文件（缓存命中直接返回）。否则用 GitHub codeload 的
    tarball 一次请求拿全，避免逐文件请求触发 429 限流 —— CI 上 runner 的
    共享出口 IP 很容易被 raw.githubusercontent.com 限速。
    """
    import io
    import tarfile
    import urllib.request

    os.makedirs(dest, exist_ok=True)
    # 缓存命中: 关键文件都在就直接返回
    needed = ['k-' + n for n in ('rk3588.dtsi', 'rk3588-base.dtsi',
                                  'rk3588-base-pinctrl.dtsi')]
    if all(os.path.isfile(os.path.join(dest, n)) for n in needed):
        print('  (reference set already cached)')
        return True

    url = 'https://codeload.github.com/torvalds/linux/tar.gz/refs/tags/v6.18'
    import time
    data = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                data = r.read()
            break
        except Exception as e:
            print('  ! tarball attempt %d: %s' % (attempt + 1, e))
            if attempt < 3:
                time.sleep(3 * (attempt + 1))
    if data is None:
        return False

    dts_prefix = 'linux-6.18/arch/arm64/boot/dts/rockchip/'
    inc_prefix = 'linux-6.18/include/dt-bindings/'
    dts_names = {n: True for n in (
        'rk3588.dtsi', 'rk3588s.dtsi', 'rk3588-base.dtsi',
        'rk3588-base-pinctrl.dtsi', 'rk3588-extra.dtsi',
        'rk3588-extra-pinctrl.dtsi', 'rk3588-opp.dtsi',
        'rockchip-pinconf.dtsi')}
    inc_names = {n: True for n in (
        'gpio/gpio.h', 'input/input.h', 'soc/rockchip,vop2.h', 'usb/pd.h',
        'pinctrl/rockchip.h')}

    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            name = member.name
            if name.startswith(dts_prefix):
                base = name[len(dts_prefix):]
                if base not in dts_names:
                    continue
                out = os.path.join(dest, 'k-' + base)
            elif name.startswith(inc_prefix):
                rel = name[len(inc_prefix):]
                if rel not in inc_names:
                    continue
                out = os.path.join(dest, 'inc', 'dt-bindings', rel)
            else:
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with tf.extractfile(member) as src, open(out, 'wb') as dst:
                dst.write(src.read())
            print('  + %s' % os.path.relpath(out, dest))

    got = [n for n in dts_names if not os.path.isfile(os.path.join(dest, 'k-' + n))]
    got += [n for n in inc_names
            if not os.path.isfile(os.path.join(dest, 'inc/dt-bindings', n))]
    if got:
        print('  ! missing from tarball: %s' % got)
        return False
    return True


RE_LABEL_DEF = re.compile(
    r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[A-Za-z0-9_@.\[\]-]+\s*[{;]', re.M)
RE_MULTI_LABEL = re.compile(
    r'^\s*((?:[A-Za-z_][A-Za-z0-9_]*\s*:\s*)+)'
    r'[A-Za-z0-9_@.\[\]-]+\s*[{;]', re.M)
RE_REF = re.compile(r'&([A-Za-z_][A-Za-z0-9_]*)')
# phandle 列表：<&a &b &c> —— 必须逐个捕获，不能用贪婪的 [^<>]*
RE_PHANDLE = re.compile(r'&([A-Za-z_][A-Za-z0-9_]*)')
RE_INCLUDE = re.compile(r'^\s*#include\s+[<"]([^>"]+)[>"]', re.M)


RE_INCLUDE_LINE = re.compile(r'^\s*#include\s+"([^"]+)"\s*$')


def expand_includes(path, seen=None, depth=0):
    """
    递归展开同目录的 #include "xxx.dtsi" / "xxx.dts"。

    DTS 预处理后是单一命名空间：主 .dts 与它 include 的 .dtsi 里的 label
    互相可见。逐文件检查会产生大量假阳性（跨文件引用被报成"未定义"），
    所以必须按展开后的整体来检查。

    只展开同目录的相对 include（引号形式）；<dt-bindings/...> 形式跳过。
    """
    if seen is None:
        seen = []
    real = os.path.abspath(path)
    if real in seen or depth > 16:
        return []
    seen.append(real)

    out = []
    try:
        raw = open(path, encoding='utf-8', errors='ignore').read()
    except OSError:
        return []

    for line in raw.split('\n'):
        m = RE_INCLUDE_LINE.match(line)
        if not m:
            out.append(line)
            continue
        inc = m.group(1)
        # 相对同目录
        cand = os.path.join(os.path.dirname(real), inc)
        if os.path.isfile(cand):
            out.append('/* --- begin include: %s --- */' % inc)
            out.extend(expand_includes(cand, seen, depth + 1))
            out.append('/* --- end include: %s --- */' % inc)
        else:
            # 找不到就原样保留，由 check_includes 报告
            out.append(line)
    return out


def strip_comments(text):
    """去掉 /* */ 和 // 注释，保留行号信息。"""
    out = []
    for line in text.split('\n'):
        # 块注释可能跨行
        out.append(line)
    res = '\n'.join(out)
    res = re.sub(r'/\*.*?\*/', lambda m: '\n' * m.group(0).count('\n'), res, flags=re.S)
    res = re.sub(r'//[^\n]*', '', res)
    return res


def _labels_in_line(line):
    """取出该行定义的所有 label（支持一行多个 label）。"""
    m = RE_MULTI_LABEL.match(line)
    if not m:
        return []
    return re.findall(r'([A-Za-z_][A-Za-z0-9_]*)\s*:', m.group(1))


def load_upstream(ref_dir):
    """载入上游 dtsi 的 label 定义 + dt-bindings 宏。"""
    labels = defaultdict(list)   # label -> [file]
    macros = set()

    if not ref_dir or not os.path.isdir(ref_dir):
        return labels, macros

    for path in sorted(glob.glob(os.path.join(ref_dir, 'k-*.dtsi'))):
        raw = open(path, encoding='utf-8', errors='ignore').read()
        for i, line in enumerate(raw.split('\n'), 1):
            for lab in _labels_in_line(line):
                labels[lab].append(os.path.basename(path))

    # dt-bindings 头文件: 兼容两种布局
    #   - <ref>/b-*.h                        (工作区历史布局)
    #   - <ref>/inc/dt-bindings/**/*.h        (仓库内附的参考集)
    header_paths = sorted(glob.glob(os.path.join(ref_dir, 'b-*.h')))
    header_paths += sorted(glob.glob(
        os.path.join(ref_dir, 'inc', 'dt-bindings', '**', '*.h'), recursive=True))
    for path in header_paths:
        raw = open(path, encoding='utf-8', errors='ignore').read()
        for m in re.finditer(r'#define\s+([A-Za-z_][A-Za-z0-9_]*)', raw):
            macros.add(m.group(1))

    return labels, macros


def parse_local_labels(text):
    """板内 label 定义 -> label -> 行号列表。"""
    result = defaultdict(list)
    for i, line in enumerate(text.split('\n'), 1):
        for lab in _labels_in_line(line):
            result[lab].append(i)
    return result


# ---------------------------------------------------------------- 各项检查

def check_balance(text, name, problems):
    """括号 / 方括号 / 引号配对。"""
    stack = []
    line = 1
    pairs = {'{': '}', '[': ']', '(': ')'}
    closers = {v: k for k, v in pairs.items()}
    in_str = None

    for ch in text:
        if ch == '\n':
            line += 1
            continue
        if in_str:
            if ch == in_str:
                in_str = None
            continue
        if ch in '"\'':
            in_str = ch
            continue
        if ch in pairs:
            stack.append((ch, line))
        elif ch in closers:
            if not stack:
                problems.append(
                    ('ERROR', f'多余的 {ch!r}', line, '括号闭合顺序错误'))
            else:
                op, oline = stack.pop()
                if pairs[op] != ch:
                    problems.append((
                        'ERROR',
                        f'{op!r}(第{oline}行) 与 {ch!r}(第{line}行) 不匹配',
                        line, '括号不匹配'))
    for op, oline in stack:
        problems.append(('ERROR', f'{op!r} 未闭合', oline, '括号未闭合'))


def check_duplicate_labels(local_labels, problems):
    """板内重复定义 label。"""
    for lab, lines in local_labels.items():
        if len(lines) > 1:
            problems.append((
                'ERROR',
                f'label {lab!r} 在板内重复定义，行 {lines}',
                lines[0], 'dtc 会报 duplicate label'))


def check_label_conflicts(local_labels, up_labels, problems):
    """板内 label 与上游 label 同名 -> dtc duplicate label（致命）。"""
    for lab, lines in local_labels.items():
        if lab in up_labels:
            problems.append((
                'ERROR',
                f'label {lab!r} 与上游重复 (上游: {sorted(set(up_labels[lab]))})',
                lines[0], 'dtc 会报 duplicate label，编译失败'))


def check_refs(text, local_labels, up_labels, macros, problems):
    """&label 引用是否可解析。"""
    missing = defaultdict(list)
    for i, line in enumerate(text.split('\n'), 1):
        # 去掉行内注释后取引用
        l = re.sub(r'//.*', '', line)
        for m in RE_REF.finditer(l):
            lab = m.group(1)
            if lab in local_labels or lab in up_labels or lab in macros:
                continue
            missing[lab].append(i)

    for lab, lines in sorted(missing.items()):
        problems.append((
            'ERROR',
            f'&{lab} 无法解析（板内/上游/dt-bindings 均无此 label）',
            lines[0], 'dtc 会报 "Label or path not found"'))


def check_includes(text, up_labels, problems):
    """include 链检查：被 include 的文件是否存在。"""
    for m in RE_INCLUDE.finditer(text):
        inc = m.group(1)
        if inc.startswith('<') or inc.startswith('"'):
            continue
        # 相对 include，需要在参考目录里找
        # 参考目录下的 inc/ 里放 dt-bindings 头文件
        found = glob.glob(os.path.join(REF_DIR, 'inc', inc))
        found += glob.glob(os.path.join(REF_DIR, inc))
        # 参考目录里的上游 dtsi 用 k- 前缀存放
        found += glob.glob(os.path.join(REF_DIR, 'k-' + inc))
        found += glob.glob(os.path.join(REF_DIR, 'k-' + os.path.basename(inc)))
        found += glob.glob(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), inc))
        if not found:
            line = text[:m.start()].count('\n') + 1
            problems.append((
                'WARN',
                f'#include "{inc}" 未在参考目录中找到',
                line, '无法验证该文件内容'))


def parse_gpio_uses(text):
    """
    收集引脚占用。
    返回 (gpio_uses, pinctrl_uses)
      gpio_uses:    (bank, pin) -> [(属性名, 上下文, 行号)]
      pinctrl_uses: (bank, pin) -> [(组名, func, 行号)]

    注意 rockchip,pins 的值可能跨多行：
        rockchip,pins =
            <3 RK_PA1 4 &pcfg_pull_none>,
            <3 RK_PA2 4 &pcfg_pull_none>;
    所以要把以 '<' 开头的续行拼回属性值再解析。
    """
    gpio_uses = defaultdict(list)
    pinctrl_uses = defaultdict(list)

    re_gpio_prop = re.compile(
        r'^\s*([A-Za-z0-9_,\-]*gpio[A-Za-z0-9_,\-]*)\s*=\s*<([^>]*)>', re.M)
    re_gpio_ref = re.compile(r'&gpio(\d)\s+RK_P([A-D])(\d)')
    # func 可能是数字 (2) 或宏 (RK_FUNC_GPIO / RK_FUNC_1 ...)
    re_rockchip_pin = re.compile(r'<\s*(\d)\s+RK_P([A-D])(\d)\s+([A-Za-z0-9_]+)\s+')
    re_ctx_label = re.compile(
        r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[A-Za-z0-9_@.\[\]-]+\s*\{')

    # 合并 rockchip,pins 的多行值
    merged = []
    i = 0
    raw_lines = text.split('\n')
    while i < len(raw_lines):
        line = re.sub(r'//.*', '', raw_lines[i])
        if 'rockchip,pins' in line and '<' not in line:
            buf = [line]
            j = i + 1
            while j < len(raw_lines):
                nxt = re.sub(r'//.*', '', raw_lines[j])
                # 跳过夹在引脚列表中间的注释行, 如
                #   rockchip,pins =
                #       /* pcie30x1_0_waken_m1 */
                #       <4 RK_PA4 4 &pcfg_pull_none>;
                nxt_c = re.sub(r'/\*.*?\*/', '', nxt, flags=re.S)
                if nxt_c.strip().startswith('<'):
                    buf.append(nxt)
                    j += 1
                    if ';' in nxt:
                        break
                elif not nxt_c.strip() or nxt_c.strip() == '=':
                    # 空行或注释行 -> 继续往下找引脚项
                    j += 1
                    continue
                else:
                    break
            merged.append((i + 1, '\n'.join(buf)))
            i = j
            continue
        merged.append((i + 1, line))
        i += 1

    current_ctx = '<root>'
    for lineno, line in merged:
        m_ctx = re.match(r'^\s*&([A-Za-z_][A-Za-z0-9_]*)\s*\{', line)
        if m_ctx:
            current_ctx = '&' + m_ctx.group(1)
        else:
            m2 = re_ctx_label.match(line)
            if m2:
                current_ctx = m2.group(1)

        for m in re_gpio_prop.finditer(line):
            prop = m.group(1)
            for gm in re_gpio_ref.finditer(m.group(2)):
                bank, grp, pin = gm.groups()
                gpio_uses[(int(bank), grp + pin)].append(
                    (prop, current_ctx, lineno))

        if 'rockchip,pins' in line:
            for gm in re_rockchip_pin.finditer(line):
                bank, grp, pin, func = gm.groups()
                pinctrl_uses[(int(bank), grp + pin)].append(
                    (current_ctx, func, lineno))

    return gpio_uses, pinctrl_uses


def _merge_rockchip_pins(raw_lines):
    """把 rockchip,pins 的多行值合并成单条 (行号, 文本)。"""
    merged = []
    i = 0
    while i < len(raw_lines):
        line = re.sub(r'//.*', '', raw_lines[i])
        if 'rockchip,pins' in line and '<' not in line:
            buf = [line]
            j = i + 1
            while j < len(raw_lines):
                nxt = re.sub(r'//.*', '', raw_lines[j])
                # 跳过夹在引脚列表中间的注释行, 如
                #   rockchip,pins =
                #       /* pcie30x1_0_waken_m1 */
                #       <4 RK_PA4 4 &pcfg_pull_none>;
                nxt_c = re.sub(r'/\*.*?\*/', '', nxt, flags=re.S)
                if nxt_c.strip().startswith('<'):
                    buf.append(nxt)
                    j += 1
                    if ';' in nxt:
                        break
                elif not nxt_c.strip() or nxt_c.strip() == '=':
                    # 空行或注释行 -> 继续往下找引脚项
                    j += 1
                    continue
                else:
                    break
            merged.append((i + 1, '\n'.join(buf)))
            i = j
            continue
        merged.append((i + 1, line))
        i += 1
    return merged


def load_upstream_pinfuncs(ref_dir):
    """
    提取上游 dtsi 中每个 (bank, pin, func) 归属哪个 pin 组。
    返回 {(bank,pin,func): set(组名)}
    """
    result = defaultdict(set)
    if not ref_dir or not os.path.isdir(ref_dir):
        return result

    re_pin = re.compile(r'<\s*(\d)\s+RK_P([A-D])(\d)\s+([A-Za-z0-9_]+)\s+')
    re_lbl = re.compile(
        r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[A-Za-z0-9_@.\[\]-]+\s*\{')

    for path in sorted(glob.glob(os.path.join(ref_dir, 'k-*.dtsi'))):
        raw = open(path, encoding='utf-8', errors='ignore').read()
        # 复用多行合并逻辑：rockchip,pins 的值可能跨行
        merged = _merge_rockchip_pins(raw.split('\n'))
        cur_group = None
        for lineno, line in merged:
            m = re_lbl.match(line)
            if m:
                cur_group = m.group(1)
            if 'rockchip,pins' in line:
                for pm in re_pin.finditer(line):
                    bank, grp, pin, func = pm.groups()
                    result[(int(bank), grp + pin, func)].add(cur_group or '<?>')
    return result


def check_pinfunc_semantics(local_pinctrl_uses, up_pinfuncs, problems):
    """
    板内 pinctrl 组声明的 (引脚, func) 在上游已被别的功能占用 ->
    提示语义冲突（例如把 PCIe3.0 x1 的脚当成 PCIe2.0 x1 用）。
    """
    for (pin, uses) in sorted(local_pinctrl_uses.items()):
        for ctx, func, line in uses:
            up_groups = up_pinfuncs.get((pin[0], pin[1], func))
            if not up_groups:
                continue
            # 上游同名组 = 正常复用（作者自己建的同名组）
            if ctx in up_groups:
                continue
            desc = ', '.join(sorted(g for g in up_groups if g))
            problems.append((
                'WARN',
                f'引脚 GPIO{pin[0]}_{pin[1]} func {func} 在上游属于 '
                f'{desc}，本板却声明在 {ctx}',
                line, '引脚功能语义可能不匹配'))


def _is_gpio_func(func):
    """func 为 0 或 RK_FUNC_GPIO 时表示 GPIO 复用。"""
    return func in ('0', 'RK_FUNC_GPIO')


def check_pin_conflicts(gpio_uses, pinctrl_uses, problems):
    """
    引脚冲突检测。
    - 同一引脚被两个不同属性的 gpio 引用 -> ERROR
    - 同一引脚既被 gpio 属性占用，又被某个非 GPIO 功能的 pinctrl 组占用 -> WARN
    - 同一引脚被两个不同 pinctrl 组以不同功能占用 -> ERROR
    """
    # --- 1) 同一引脚被多个不同 gpio 属性占用
    for pin, uses in sorted(gpio_uses.items()):
        props = defaultdict(list)
        for prop, ctx, line in uses:
            props[prop].append((ctx, line))
        if len(props) > 1:
            desc = '; '.join(
                f'{p} @ {c} (行{l})' for p, v in props.items()
                for c, l in v)
            problems.append((
                'ERROR',
                f'引脚 GPIO{pin[0]}_{pin[1]} 被多个属性占用: {desc}',
                uses[0][2], '引脚冲突，运行时 claim 失败'))

    # --- 2) 同一引脚被多个不同 pinctrl 组以不同功能占用
    for pin, pinct in sorted(pinctrl_uses.items()):
        funcs = defaultdict(list)
        for ctx, func, line in pinct:
            funcs[func].append((ctx, line))
        if len(funcs) > 1:
            desc = '; '.join(
                f'func {f}: ' + ', '.join(f'{c}(行{l})' for c, l in v)
                for f, v in funcs.items())
            problems.append((
                'ERROR',
                f'引脚 GPIO{pin[0]}_{pin[1]} 被多个 pinctrl 组以不同功能占用: {desc}',
                pinct[0][2], '引脚复用冲突'))

    # --- 3) gpio 属性 与 非 GPIO 功能的 pinctrl 组冲突
    for pin, uses in sorted(gpio_uses.items()):
        pinct = pinctrl_uses.get(pin, [])
        nongpio = [(c, f, l) for c, f, l in pinct if not _is_gpio_func(f)]
        if not nongpio:
            continue
        desc = '; '.join(
            f'{c} (func {f}, 行{l})' for c, f, l in nongpio)
        problems.append((
            'WARN',
            f'引脚 GPIO{pin[0]}_{pin[1]} 被 gpio 属性占用，'
            f'同时被非 GPIO 复用占用: {desc}',
            uses[0][2], '需确认哪个是正确用途'))


def _phandles_in(value):
    """从一个属性值里取出所有 &label（值本身不含嵌套 <>）。"""
    return RE_PHANDLE.findall(value)


def check_pinctrl_refs(text, local_labels, up_labels, problems):
    """pinctrl-0 / pinctrl-1 引用的 pin 组是否存在。"""
    re_pinctrl = re.compile(
        r'^\s*pinctrl-[01]\s*=\s*<([^>]*)>', re.M)
    for m in re_pinctrl.finditer(text):
        line = text[:m.start()].count('\n') + 1
        for lab in _phandles_in(m.group(1)):
            if lab not in local_labels and lab not in up_labels:
                problems.append((
                    'ERROR',
                    f'pinctrl 引用了不存在的 pin 组 &{lab}',
                    line, 'dtsc 会报 Label or path not found'))


def check_regulator_refs(text, local_labels, up_labels, problems):
    """cpu-supply / *-supply 引用的 regulator 是否存在。"""
    re_supply = re.compile(
        r'^\s*([A-Za-z0-9_,\-]*supply[A-Za-z0-9_,\-]*)\s*=\s*<([^>]*)>', re.M)
    for m in re_supply.finditer(text):
        prop = m.group(1)
        line = text[:m.start()].count('\n') + 1
        for lab in _phandles_in(m.group(2)):
            if lab not in local_labels and lab not in up_labels:
                problems.append((
                    'ERROR',
                    f'{prop} 引用了不存在的 regulator &{lab}',
                    line, '供电链断裂'))


def check_status_disabled_but_used(text, problems):
    """
    某节点 status = "disabled"，但仍被别的节点 supply 引用 -> 提示。

    用栈跟踪节点作用域，避免把后续节点的 status 误记到前一个节点。
    """
    lines = text.split('\n')
    # 栈里存 (label or None, 该节点的起始行)
    stack = []
    disabled = []          # (label, status 行号)

    re_node_open = re.compile(
        r'^\s*(?:&([A-Za-z_][A-Za-z0-9_]*)|([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[A-Za-z0-9_@.\[\]-]*)?\s*\{\s*$')
    re_close = re.compile(r'^\s*\};\s*$')

    for i, line in enumerate(lines, 1):
        s = re.sub(r'//.*', '', line)

        # 先处理闭合
        while stack and re_close.match(s):
            stack.pop()

        m = re_node_open.match(s)
        if m:
            label = m.group(1) or m.group(2)
            stack.append((label, i))

        if re.search(r'\bstatus\s*=\s*"disabled"', s):
            for label, start_line in reversed(stack):
                if label:
                    disabled.append((label, i, start_line))
                    break

    for lab, status_line, node_line in disabled:
        for m in re.finditer(
                r'^\s*([A-Za-z0-9_,\-]*supply[A-Za-z0-9_,\-]*)\s*=\s*<([^>]*)>',
                text, re.M):
            if lab not in _phandles_in(m.group(2)):
                continue
            l2 = text[:m.start()].count('\n') + 1
            problems.append((
                'WARN',
                f'&{lab} (节点行{node_line}, status行{status_line}) '
                f'status=disabled，但仍被 {m.group(1)} 引用',
                l2, '被引用的节点是 disabled 状态'))


# ---------------------------------------------------------------- main

REF_DIR = ''


def main():
    global REF_DIR

    ap = argparse.ArgumentParser()
    ap.add_argument('dts')
    ap.add_argument('--ref', default='')
    ap.add_argument('--fetch-ref', action='store_true',
                    help='download the minimal upstream reference set into --ref')
    args = ap.parse_args()

    REF_DIR = args.ref
    if args.fetch_ref:
        if not REF_DIR:
            REF_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.dts-ref')
        print('=== fetching upstream reference set into %s ===' % REF_DIR)
        if not fetch_ref_dir(REF_DIR):
            print('ERROR: reference set incomplete; refusing to report results '
                  'that would be full of false positives. Re-run --fetch-ref.')
            return 2
        print()
    elif REF_DIR and not os.path.isdir(REF_DIR):
        print('ERROR: --ref directory does not exist: %s' % REF_DIR)
        print('       pass --fetch-ref to create it, or point to an existing one.')
        return 2

    # 展开同目录的 #include "..." —— DTS 预处理后是单一命名空间
    expanded = expand_includes(args.dts)
    raw = '\n'.join(expanded)
    text = strip_comments(raw)

    up_labels, macros = load_upstream(REF_DIR)
    up_pinfuncs = load_upstream_pinfuncs(REF_DIR)
    local_labels = parse_local_labels(text)

    problems = []

    check_balance(text, 'board', problems)
    check_duplicate_labels(local_labels, problems)
    check_label_conflicts(local_labels, up_labels, problems)
    check_refs(text, local_labels, up_labels, macros, problems)
    check_includes(text, up_labels, problems)
    check_pinctrl_refs(text, local_labels, up_labels, problems)
    check_regulator_refs(text, local_labels, up_labels, problems)
    check_status_disabled_but_used(text, problems)

    gpio_uses, pinctrl_uses = parse_gpio_uses(text)
    check_pin_conflicts(gpio_uses, pinctrl_uses, problems)
    check_pinfunc_semantics(pinctrl_uses, up_pinfuncs, problems)

    # ---- 报告
    print('=' * 74)
    print('DTS 结构检查:', args.dts)
    print('=' * 74)
    print(f'板内 label 数    : {len(local_labels)}')
    print(f'上游 label 数    : {len(up_labels)}')
    print(f'dt-bindings 宏数 : {len(macros)}')
    print(f'&label 引用总数  : '
          f'{len(set(RE_REF.findall(text)))}')
    print()

    errs = [p for p in problems if p[0] == 'ERROR']
    warns = [p for p in problems if p[0] == 'WARN']

    if not problems:
        print('*** 通过：未发现结构问题 ***')
    else:
        if errs:
            print(f'--- ERROR ({len(errs)}) ---')
            for sev, msg, line, why in errs:
                print(f'  [行 {line:>4}] {msg}')
                print(f'            └─ {why}')
            print()
        if warns:
            print(f'--- WARN ({len(warns)}) ---')
            for sev, msg, line, why in warns:
                print(f'  [行 {line:>4}] {msg}')
                print(f'            └─ {why}')
            print()

    print('=' * 74)
    print(f'结论: {len(errs)} error, {len(warns)} warn')
    print('=' * 74)

    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
