#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DTS 统一检查入口

把结构检查(dts_check.py)与 binding 语义检查(dts_binding_check.py)合成一个命令，
并自动处理 include 展开（与 DTC 预处理后的单一命名空间一致）。

用法:
  python dts_lint.py <board.dts> [--ref <ref_dir>] [--uboot]
      --uboot  用 U-Boot 树的参考集（u-boot 的 dtsi 与内核不同）
"""

import sys
import os
import argparse
import importlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def run(path, ref, uboot=False):
    """跑两个检查器，返回 (error 数, warn 数)"""
    import dts_check
    import dts_binding_check
    importlib.reload(dts_check)
    importlib.reload(dts_binding_check)

    total_err = total_warn = 0

    print('#' * 74)
    print('# 结构检查:', path)
    print('#' * 74)
    dts_check.REF_DIR = ref
    sys.argv = ['dts_check.py', path, '--ref', ref]
    try:
        dts_check.main()
    except SystemExit as e:
        code = e.code or 0
        # 从输出里抓结论不可靠，直接重算
    # 重新算一遍计数
    errs, warns = _count(path, ref, dts_check)
    total_err += errs
    total_warn += warns
    print()

    print('#' * 74)
    print('# binding 语义检查:', path)
    print('#' * 74)
    dts_binding_check.REF_DIR = ref
    sys.argv = ['dts_binding_check.py', path, '--ref', ref]
    try:
        dts_binding_check.main()
    except SystemExit:
        pass
    e2, w2 = _count_binding(path, ref, dts_binding_check)
    total_err += e2
    total_warn += w2

    return total_err, total_warn


def _count(path, ref, mod):
    import importlib
    importlib.reload(mod)
    mod.REF_DIR = ref
    raw = '\n'.join(mod.expand_includes(path))
    text = mod.strip_comments(raw)
    up_labels, macros = mod.load_upstream(ref)
    up_pinfuncs = mod.load_upstream_pinfuncs(ref)
    local_labels = mod.parse_local_labels(text)
    problems = []
    mod.check_balance(text, 'board', problems)
    mod.check_duplicate_labels(local_labels, problems)
    mod.check_label_conflicts(local_labels, up_labels, problems)
    mod.check_refs(text, local_labels, up_labels, macros, problems)
    mod.check_includes(text, up_labels, problems)
    mod.check_pinctrl_refs(text, local_labels, up_labels, problems)
    mod.check_regulator_refs(text, local_labels, up_labels, problems)
    mod.check_status_disabled_but_used(text, problems)
    g, p = mod.parse_gpio_uses(text)
    mod.check_pin_conflicts(g, p, problems)
    mod.check_pinfunc_semantics(p, up_pinfuncs, problems)
    errs = len([x for x in problems if x[0] == 'ERROR'])
    warns = len([x for x in problems if x[0] == 'WARN'])
    return errs, warns


def _count_binding(path, ref, mod):
    import importlib
    importlib.reload(mod)
    mod.REF_DIR = ref
    # expand_includes 定义在 dts_check.py，binding 检查器复用它
    import dts_check as _dc
    raw = '\n'.join(_dc.expand_includes(path))
    text = mod.strip_comments(raw)
    globals_ = {'_FULLTEXT': text}
    mod.__dict__.update(globals_)
    up_nodes = mod.load_upstream(ref)
    blocks = mod.parse_board_blocks(text)
    problems = []
    mod.check_pinctrl_names(blocks, problems)
    mod.check_pinctrl_override(blocks, up_nodes, problems)
    mod.check_regulator_name(blocks, problems)
    mod.check_duplicate_props(blocks, problems)
    mod.check_disabled_supply(blocks, problems)
    mod.check_node_naming(text, problems)
    errs = len([x for x in problems if x[0] == 'ERROR'])
    warns = len([x for x in problems if x[0] == 'WARN'])
    return errs, warns


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dts', nargs='+')
    ap.add_argument('--ref', default='_ref')
    ap.add_argument('--fetch-ref', action='store_true',
                    help='download the minimal upstream reference set into --ref first')
    args = ap.parse_args()

    if args.fetch_ref:
        import dts_check as _dc
        print('=== fetching upstream reference set into %s ===' % args.ref)
        if not _dc.fetch_ref_dir(args.ref):
            print('ERROR: reference set incomplete; aborting.')
            return 2
        print()

    all_err = all_warn = 0
    for path in args.dts:
        ref = args.ref
        if 'uboot' in path.lower():
            ref = os.path.join(args.ref, 'ub2')
        e, w = run(path, ref)
        all_err += e
        all_warn += w

    print('=' * 74)
    print(f'总计: {all_err} error, {all_warn} warn')
    print('=' * 74)
    return 1 if all_err else 0


if __name__ == '__main__':
    sys.exit(main())
