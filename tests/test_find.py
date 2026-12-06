#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""repo-finder 的离线单元测试。

只测不碰网络的纯函数 —— topic 闭包、生态件过滤、领域纯度、噪声否决，
这些是整个工具「找同类」最核心、也最容易写错的部分。运行：

    python tests/test_find.py
    # 或
    python -m pytest tests/ -q
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import find as F  # noqa: E402


# ─────────────────────────────────────────────── norm_seed / 格式化
def test_norm_seed():
    assert F.norm_seed("excalidraw/excalidraw") == "excalidraw/excalidraw"
    assert F.norm_seed("https://github.com/excalidraw/excalidraw") == "excalidraw/excalidraw"
    assert F.norm_seed("https://www.github.com/excalidraw/excalidraw/") == "excalidraw/excalidraw"
    assert F.norm_seed("git@github.com:excalidraw/excalidraw.git") == "excalidraw/excalidraw"
    assert F.norm_seed("excalidraw/excalidraw.git") == "excalidraw/excalidraw"
    assert F.norm_seed("  excalidraw/excalidraw  ") == "excalidraw/excalidraw"


def test_fmt_int():
    assert F.fmt_int(None) == "-"
    assert F.fmt_int(0) == "0"
    assert F.fmt_int(999) == "999"
    assert F.fmt_int(1000) == "1.0k"
    assert F.fmt_int(51724) == "51.7k"
    assert F.fmt_int(136904) == "136.9k"
    assert F.fmt_int(1_000_000) == "1.0M"


def test_days_since():
    assert F.days_since("") is None
    assert F.days_since(None) is None
    assert F.days_since("not-a-date") is None
    # 很久以前 → 天数 > 0
    assert F.days_since("2020-01-01T00:00:00Z") > 1000
    # 未来时间 → 负值（时钟偏移），但仍应返回 int
    assert F.days_since("2999-01-01T00:00:00Z") < 0


def test_tokens():
    # 停用词 + 通用 topic 都要被滤掉
    assert "whiteboard" in F.tokens("an open-source whiteboard app")
    assert "the" not in F.tokens("the a an")
    assert "javascript" not in F.tokens("javascript typescript react")
    # 短词（<3）滤掉
    assert F.tokens("a go to") == []
    # 连字符词保留，首尾连字符剥掉
    assert "drawing-app" in F.tokens("drawing-app")


# ─────────────────────────────────────────────── 噪声否决
def test_noise_flags():
    assert F.noise_flags("x", "awesome list of whiteboards", []) == ["awesome-list"]
    assert F.noise_flags("x", "a tutorial for beginners", []) == ["tutorial"]
    assert F.noise_flags("x", "my practice project", []) == ["practice"]
    assert F.noise_flags("x", "hiring without whiteboards", []) == ["jobs"]
    assert F.noise_flags("x", "a whiteboard app", []) == []


def test_noise_vetoed():
    # 命中 >= 3 个领域 topic 时，噪声标记一律不采信
    # （这是 OpenProject 被 "best practices" 误伤的修复）
    assert F.noise_vetoed(["practice"], 3) == []
    assert F.noise_vetoed(["practice"], 2) == ["practice"]
    assert F.noise_vetoed([], 1) == []


# ─────────────────────────────────────────────── 领域纯度
def test_domain_purity():
    r = {"topics": ["whiteboard", "drawing", "javascript"]}
    hits, purity = F.domain_purity(r, {"whiteboard", "canvas"})
    assert hits == 1
    # 非通用 topic 只有 whiteboard/drawing 两个，命中 1 → 0.5
    assert purity == 0.5


def test_domain_purity_no_topics():
    hits, purity = F.domain_purity({"topics": []}, {"whiteboard"})
    assert (hits, purity) == (0, 0.0)


def test_domain_purity_all_generic():
    # topics 全是通用标签 → 非通用为空 → 纯度 0
    r = {"topics": ["javascript", "react", "awesome"]}
    hits, purity = F.domain_purity(r, {"whiteboard"})
    assert hits == 0 and purity == 0.0


# ─────────────────────────────────────────────── parse_repo / merge
def test_parse_repo():
    it = {
        "full_name": "a/b", "html_url": "https://x", "description": "  hi  ",
        "topics": ["WhiteBoard", "JS"], "stargazers_count": 0,
        "forks_count": 0, "open_issues_count": 0, "language": None,
        "size": None, "license": None, "pushed_at": None, "created_at": None,
        "archived": False, "fork": False, "default_branch": None, "homepage": "",
    }
    r = F.parse_repo(it, "seed")
    assert r["topics"] == ["whiteboard", "js"]          # topics 小写化
    assert r["description"] == "hi"                       # strip
    assert r["stars"] == 0                                # None/0 → 0
    assert r["found_by"] == ["seed"]
    assert r["default_branch"] == "main"


def test_merge():
    a = {"found_by": ["seed"], "flags": ["x"], "topics": ["a"],
         "description": "", "stars": 10, "forks": 1}
    b = {"found_by": ["closure"], "flags": ["y"], "topics": ["b"],
         "description": "desc", "stars": 20, "forks": 2}
    F.merge(a, b)
    assert a["found_by"] == ["closure", "seed"]
    assert a["flags"] == ["x", "y"]
    assert a["topics"] == ["a", "b"]
    assert a["description"] == "desc"
    assert a["stars"] == 20


# ─────────────────────────────────────────────── 生态件过滤（最核心，历史踩坑最多）
def test_ecosystem_name_role():
    # 名字带 -cli / -mcp / -plugin → 生态件
    assert F.is_ecosystem_repo("a/tldraw-cli", "", {"tldraw"}) == "生态角色:名字含 'cli'"
    assert F.is_ecosystem_repo("a/whiteboard-mcp", "", {"tldraw"}) is not None
    assert F.is_ecosystem_repo("a/vite-plugin-tldraw", "", {"tldraw"}) is not None


def test_ecosystem_underscore_boundary():
    # 踩过的坑：\b 把 _ 当词字符，mcp_excalidraw 匹配不到。
    # 现在用 (?:^|[^a-z0-9])，下划线也算边界。
    assert F.is_ecosystem_repo("yctimlin/mcp_excalidraw", "", {"excalidraw"}) is not None


def test_ecosystem_desc_derived():
    # 描述里自称是某产品的 SDK/插件 → 衍生品，不是同类
    desc = "An open-source tldraw SDK for building whiteboards"
    assert F.is_ecosystem_repo("quickdrawjs/quickdraw", desc, {"tldraw"}) is not None


def test_ecosystem_alternative_is_not_ecosystem():
    # 「another tldraw」是同类，不是衍生品 —— 别误杀
    desc = "another tldraw-like whiteboard"
    assert F.is_ecosystem_repo("a/myboard", desc, {"tldraw"}) is None


def test_ecosystem_hosted():
    # self-hosted / deploy 包装 → 部署包
    assert F.is_ecosystem_repo("j/deploy", "Self-hosted Excalidraw for Unraid", {"excalidraw"}) is not None


def test_ecosystem_fork():
    assert F.is_ecosystem_repo("a/x", "fork of excalidraw", {"excalidraw"}) is not None
    assert F.is_ecosystem_repo("a/x", "a clean whiteboard app", {"excalidraw"}) is None


# ─────────────────────────────────────────────── 生态角色正则边界（历史回归）
def test_ecosystem_role_regex_boundaries():
    re_ = F.ECOSYSTEM_ROLE
    # 下划线边界要能命中
    assert re_.search("mcp_excalidraw") is not None
    assert re_.search("whiteboard_mcp") is not None
    # 词内部不该命中（比如 "sdkjunk" 里的 sdk 不该单独匹配到边界外）
    assert re_.search("compiler") is None            # "cli" 在 compiler 里，但前后都是字母
    assert re_.search("sdkjunk") is None             # sdk 后面跟字母，不算边界


def test_ecosystem_suffix_regex():
    assert F.ECOSYSTEM_SUFFIX.search("sketch-plugin") is not None
    assert F.ECOSYSTEM_SUFFIX.search("tldraw-cli") is not None
    assert F.ECOSYSTEM_SUFFIX.search("whiteboard") is None


# ─────────────────────────────────────────────── 迷你 runner
def main():
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    ok = bad = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok   {name}")
            ok += 1
        except AssertionError as e:
            print(f"  FAIL {name}\n       {e}")
            bad += 1
        except Exception as e:                                   # noqa: BLE001
            print(f"  ERR  {name}: {type(e).__name__}: {e}")
            bad += 1
    print(f"\n{ok} passed, {bad} failed, {len(tests)} total")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
