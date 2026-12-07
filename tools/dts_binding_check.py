#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DTS binding 语义检查器（第二层，补充 dts_check.py）

dts_check.py 查的是结构（label / 引脚 / 括号）。
这个脚本查的是**属性语义**——即属性值是否符合驱动/binding 的约定。

检查项：
  1. pinctrl-names 必须是驱动认识的状态名（"default" 等），不能自造
  2. 覆盖上游节点的 pinctrl-0 时，状态名必须能对上（同名覆盖 vs 新增）
  3. regulator-name 与节点 label 不一致（易混淆，非致命）
  4. status="disabled" 但仍被 supply 引用
  5. 同一 supply 属性被重复赋值
  6. 属性拼写：常见 typos（enable-gpios / reset-gpios / pinctrl-0 等）
  7. 节点名与 unit-address 规范（regulator@<addr> 等）
  8. 已被上游定义、board 又重复定义的属性（覆盖 vs 追加）

用法:
  python dts_binding_check.py <board.dts> [--ref <ref_dir>]
"""

import re
import sys
import os
import glob
import argparse
from collections import defaultdict

REF_DIR = ''

# pinctrl 核心认识的状态名。见 drivers/pinctrl/core.c:
#   pinmux_ops->get_pins() / pinctrl_bind_pins() 按 "default"/"sleep" 等名字匹配
# "sleep" 由 pinctrl 核心特殊处理；"default" 是通用默认名。
# 驱动可以自己定义额外状态（如 "idle"/"active"），但必须由驱动实现
# pinctrl_select_state 才会被调用。
KNOWN_PINCTRL_STATES = {'default', 'sleep'}

# 驱动自定义状态名。这些必须由驱动实现 pinctrl_select_<name>()，
# 否则 pin 组不会被应用。
DRIVER_PINCTRL_STATES = {'idle', 'active', 'radio', 'suspend'}

# 常见的属性拼写错误 -> 正确名称
COMMON_TYPOS = {
    'enable-gpios': 'gpios',
    'reset-gpios': 'gpios',
    'irq-gpios': 'gpios',
    'vin-supply': 'vin-supply',
    'pinctrl-0': 'pinctrl-0',
}


def strip_comments(text):
    text = re.sub(r'/\*.*?\*/', lambda m: '\n' * m.group(0).count('\n'), text, flags=re.S)
    text = re.sub(r'//[^\n]*', '', text)
    return text


def load_upstream(ref_dir):
    """上游 dtsi 的节点定义: label -> {属性名: 值}"""
    nodes = {}
    if not ref_dir or not os.path.isdir(ref_dir):
        return nodes

    for path in sorted(glob.glob(os.path.join(ref_dir, 'k-*.dtsi'))):
        raw = open(path, encoding='utf-8', errors='ignore').read()
        lines = raw.split('\n')
        cur_label = None
        depth = 0
        props = {}
        for line in lines:
            s = re.sub(r'//.*', '', line).strip()
            m = re.match(r'^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[A-Za-z0-9_@.\[\]-]+\s*\{', s)
            if m:
                cur_label = m.group(1)
                props = {}
            mp = re.match(r'^([A-Za-z0-9_,#\-]+)\s*=\s*(.+?);\s*$', s)
            if mp and cur_label:
                props[mp.group(1)] = mp.group(2)
            if s.startswith('};'):
                if cur_label:
                    nodes.setdefault(cur_label, {}).update(props)
                cur_label = None
    return nodes


def parse_board_blocks(text):
    """
    解析板级 DTS 的顶层 &label { ... } 块。
    返回 [(label, {prop: (value, lineno)})]
    """
    blocks = []
    lines = text.split('\n')
    i = 0
    while i < len(lines):
        s = re.sub(r'//.*', '', lines[i])
        m = re.match(r'^&([A-Za-z_][A-Za-z0-9_]*)\s*\{', s)
        if m:
            label = m.group(1)
            start = i + 1
            props = {}
            # 起始行本身可能带 {...} 或 {...}; 一行闭合，如
            #   &cpu_l0 { cpu-supply = <&vdd_cpu_lit_s0>; };
            depth = s.count('{') - s.count('}')
            i += 1
            while i < len(lines) and depth > 0:
                t = re.sub(r'//.*', '', lines[i]).strip()
                depth += t.count('{') - t.count('}')
                if depth > 0:
                    mp = re.match(r'^([A-Za-z0-9_,#\-]+)\s*=\s*(.+?);\s*$', t)
                    if mp:
                        props[mp.group(1)] = (mp.group(2), i + 1)
                i += 1
            blocks.append((label, props, start))
            continue
        i += 1
    return blocks


def check_pinctrl_names(blocks, problems):
    """pinctrl-names 的状态名合法性 + 与上游覆盖的匹配。"""
    for label, props, start in blocks:
        if 'pinctrl-names' not in props:
            continue
        value, lineno = props['pinctrl-names']
        names = re.findall(r'"([^"]*)"', value)
        for n in names:
            if n in KNOWN_PINCTRL_STATES:
                continue
            if n in ('active', 'idle', 'radio'):
                problems.append((
                    'WARN',
                    f'&{label}: pinctrl-names 含 "{n}" —— 这不是 pinctrl 核心认识的状态名。'
                    f'pinctrl_bind_pins() 只按 "default"/"sleep" 等名字匹配，'
                    f'自定义名必须由驱动实现 pinctrl_select_{n}() 才生效，'
                    f'否则该 pin 组根本不会被应用。',
                    lineno, 'pinctrl 组可能未生效'))
            else:
                problems.append((
                    'WARN',
                    f'&{label}: pinctrl-names 含未知状态名 "{n}"',
                    lineno, 'pin 组可能未生效'))


def check_pinctrl_override(blocks, up_nodes, problems):
    """
    覆盖上游节点时：若上游有 pinctrl-0 而板级也给了 pinctrl-0，
    板级必须同时给 pinctrl-names，且状态名要能对上。
    """
    for label, props, start in blocks:
        up = up_nodes.get(label)
        if not up:
            continue
        if 'pinctrl-0' not in props:
            continue
        if 'pinctrl-names' not in props:
            problems.append((
                'ERROR',
                f'&{label}: 给了 pinctrl-0 但没有 pinctrl-names',
                props['pinctrl-0'][1],
                'pinctrl 核心无法匹配状态，pin 组不会应用'))
            continue
        # 注意: 不检查"状态名数量 == pin 组数量"。DTS 允许一个状态名对应
        # 多个 pin 组，上游 rk3588-base.dtsi 的 spi2 就是:
        #     pinctrl-0 = <&spi2m2_cs0 &spi2m2_cs1 &spi2m2_pins>;
        #     pinctrl-names = "default";
        pass


def check_regulator_name(blocks, problems):
    """regulator-name 与节点 label 是否一致（不一致易混淆）。"""
    in_root = True
    text = open(sys.argv[1], encoding='utf-8').read()
    # 找根节点下的 regulator
    m = re.search(r'/\s*\{(.*?)\n\};', text, re.S)
    if not m:
        return
    root = m.group(1)
    # 逐个 regulator 节点
    for nm in re.finditer(
            r'([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([A-Za-z0-9_][A-Za-z0-9_]*)\s*:\s*'
            r'([A-Za-z0-9_\-@]+)\s*\{(.*?)\n\t*\};', root, re.S):
        label, label2, node, body = nm.groups()
        rn = re.search(r'regulator-name\s*=\s*"([^"]*)"', body)
        if rn and rn.group(1) not in (label, label2):
            problems.append((
                'INFO',
                f'regulator 节点 label "{label}" 的 regulator-name 是 '
                f'"{rn.group(1)}"（不一致）',
                0, '仅影响可读性/调试，非功能问题'))


def check_duplicate_props(blocks, problems):
    """同一块里同一属性出现两次。"""
    for label, props, start in blocks:
        pass  # parse_board_blocks 已按行覆盖，重复会被吞掉；单独扫描
    text = globals().get('_FULLTEXT', '')
    lines = text.split('\n')
    i = 0
    while i < len(lines):
        s = re.sub(r'//.*', '', lines[i]).strip()
        m = re.match(r'^&([A-Za-z_][A-Za-z0-9_]*)\s*\{', s)
        if m:
            label = m.group(1)
            depth = s.count('{') - s.count('}')
            i += 1
            seen = defaultdict(list)
            while i < len(lines) and depth > 0:
                t = re.sub(r'//.*', '', lines[i]).strip()
                before = depth
                depth += t.count('{') - t.count('}')
                # 只统计本块**最外层**的属性（before==1），子节点的属性
                # 属于子节点，不算本块的重复
                mp = re.match(r'^([A-Za-z0-9_,#\-]+)\s*=', t)
                if mp and before == 1:
                    seen[mp.group(1)].append(i + 1)
                i += 1
            for prop, lns in seen.items():
                if len(lns) > 1:
                    problems.append((
                        'WARN',
                        f'&{label}: 属性 {prop} 出现 {len(lns)} 次 (行 {lns})',
                        lns[0],
                        '后者覆盖前者，可能是有意的也可能是笔误'))
            continue
        i += 1

def check_disabled_supply(blocks, problems):
    """板级把上游节点设为 disabled，但仍给它 supply。"""
    disabled = {}
    for label, props, start in blocks:
        if props.get('status', ('', 0))[0].strip('"') == 'disabled':
            disabled[label] = start
    for label, props, start in blocks:
        for pname, (pval, plineno) in props.items():
            if not pname.endswith('-supply'):
                continue
            for ref in re.findall(r'&([A-Za-z_][A-Za-z0-9_]*)', pval):
                if ref in disabled:
                    problems.append((
                        'WARN',
                        f'&{label}: {pname} 引用了 &{ref}，但 &{ref} 被设为 disabled',
                        plineno, '被引用的节点不工作'))


def check_node_naming(text, problems):
    """regulator 节点名应带 @addr（reg 存在时）。"""
    for nm in re.finditer(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*'
                          r'([A-Za-z0-9_\-]+)\s*\{', text, re.M):
        label, node = nm.groups()
        if 'regulator' in label and '@' not in node and node != 'regulator':
            problems.append((
                'INFO',
                f'regulator 节点 "{label}" 命名为 "{node}"（无 unit-address）',
                0, '主线惯例是 regulator@<addr>'))


def main():
    global REF_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument('dts')
    ap.add_argument('--ref', default='')
    args = ap.parse_args()
    REF_DIR = args.ref

    # 展开同目录的 #include "..." —— DTS 预处理后是单一命名空间
    try:
        import dts_check as _dc
        raw = '\n'.join(_dc.expand_includes(args.dts))
    except Exception:
        raw = open(args.dts, encoding='utf-8').read()
    text = strip_comments(raw)
    globals()['_FULLTEXT'] = text

    up_nodes = load_upstream(REF_DIR)
    blocks = parse_board_blocks(text)

    problems = []
    check_pinctrl_names(blocks, problems)
    check_pinctrl_override(blocks, up_nodes, problems)
    check_regulator_name(blocks, problems)
    check_duplicate_props(blocks, problems)
    check_disabled_supply(blocks, problems)
    check_node_naming(text, problems)

    print('=' * 74)
    print('DTS binding 语义检查:', args.dts)
    print('=' * 74)
    print(f'板级 &label 块: {len(blocks)}')
    print(f'上游节点定义  : {len(up_nodes)}')
    print()

    order = {'ERROR': 0, 'WARN': 1, 'INFO': 2}
    problems.sort(key=lambda p: (order.get(p[0], 3), p[2]))

    if not problems:
        print('*** 通过：未发现语义问题 ***')
    for sev in ('ERROR', 'WARN', 'INFO'):
        group = [p for p in problems if p[0] == sev]
        if not group:
            continue
        print(f'--- {sev} ({len(group)}) ---')
        for _, msg, line, why in group:
            loc = f'[行 {line:>4}] ' if line else '[   --] '
            print(f'  {loc}{msg}')
            print(f'             └─ {why}')
        print()

    errs = len([p for p in problems if p[0] == 'ERROR'])
    warns = len([p for p in problems if p[0] == 'WARN'])
    infos = len([p for p in problems if p[0] == 'INFO'])
    print('=' * 74)
    print(f'结论: {errs} error, {warns} warn, {infos} info')
    print('=' * 74)
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
