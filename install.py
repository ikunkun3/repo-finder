# -*- coding: utf-8 -*-
"""把 repo-finder 安装为 DSH / Claude Code skill。

用法（在仓库根目录）:
    python install.py                 # 自动探测 skill 目录并复制
    python install.py --link          # 用目录联接/junction 代替复制（开发模式）
    python install.py --target <dir>  # 强制装到指定目录

只依赖 Python 3.10+ 标准库，零第三方依赖。
"""
import argparse
import os
import shutil
import sys

NAME = "repo-finder"


def _home():
    return os.path.expanduser("~")


def _default_targets():
    out = []
    for base in (os.environ.get("DSH_SKILLS"),
                 os.path.join(_home(), ".dsh", "skills"),
                 os.path.join(_home(), ".claude", "skills")):
        if base:
            out.append(os.path.join(base, NAME))
    seen, uniq = set(), []
    for p in out:
        k = os.path.normcase(p)
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _relink(src, dst):
    if os.name == "nt":
        import subprocess
        r = subprocess.run(["cmd", "/c", "mklink", "/J", dst, src],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "mklink /J 失败")
    else:
        os.symlink(src, dst, target_is_directory=True)


def _rmtree(path):
    if os.path.islink(path) or not os.path.isdir(path):
        if os.path.lexists(path):
            os.remove(path)
        return
    shutil.rmtree(path)


def _install(src, dst, link):
    if os.path.realpath(src) == os.path.realpath(dst):
        print(f"  已在目标位置（或指向自身）：{dst}")
        return
    if os.path.lexists(dst):
        print(f"  覆盖旧安装：{dst}")
        _rmtree(dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if link:
        _relink(src, dst)
        print(f"  已建立目录联接：{dst} -> {src}")
    else:
        shutil.copytree(
            src, dst,
            ignore=shutil.ignore_patterns(
                ".git", "__pycache__", "*.pyc", ".venv", "venv",
                "candidates.json", "profiles.json", "state.json",
                "survey.csv", "*.log", ".vscode", ".idea",
            ),
        )
        print(f"  已复制到：{dst}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="安装 repo-finder 为 skill")
    ap.add_argument("--target", help="强制安装到指定目录")
    ap.add_argument("--link", action="store_true", help="用目录联接代替复制")
    a = ap.parse_args(argv)

    src = os.path.dirname(os.path.abspath(__file__))
    targets = [a.target] if a.target else _default_targets()
    targets = [t for t in targets if t]

    if not targets:
        print("没有找到 skill 目录。请用 --target 指定，或先安装 DSH / Claude Code。")
        return 1

    for dst in targets:
        try:
            _install(src, dst, a.link)
        except Exception as e:  # noqa: BLE001
            print(f"  安装到 {dst} 失败：{e}")
            continue
        print()
        print("安装完成。")
        print("  探路：    python scripts/find.py probe")
        print("  看计划：  python scripts/find.py expand --work W --seed <owner/repo> --dry-run")
        print("  一条龙：  python scripts/find.py all --work W --seed <owner/repo> --query <关键词>")
        return 0

    print("所有候选目录都安装失败。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
