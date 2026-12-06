#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
repo-finder — 穷举一个领域的所有同类开源项目。

与 repo-harvest 的分工：
  repo-harvest  = 把已知的一批仓库下载下来、扫代码、排名（深度）
  repo-finder   = 先把「同类」这个集合本身找全（广度），再给可比维度

核心思路：不靠关键词猜，靠 topic 图。
  种子仓库的 topics 就是领域标签；用这些标签做穷举搜索，
  再用「领域纯度」判断一个仓库到底是不是同类，而不是靠 star 或名字。

子命令：
  probe    探测可用通路与配额
  expand   从种子/关键词出发穷举同类项目 -> candidates.json
  facet    对候选集做形态/技术栈/活跃度聚类 -> facets.md
  profile  对头部仓库拉 tree + manifest，提取技术指纹 -> profiles.json
  export   生成 survey.md + survey.csv（全景报告）
  all      expand -> facet -> profile -> export
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------- 通路与限速

PROXIES = ["https://gh-proxy.com/", "https://hk.gh-proxy.com/", ""]
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
UA = "repo-finder/1.0 (+local survey tool)"

GAP_PROXY = 2.4     # gh-proxy 自带 token：search 30/min
GAP_DIRECT = 6.5    # 直连未认证：search 10/min
_last_call = 0.0
_gap = GAP_PROXY
_used_proxy = True
_call_count = 0
_rate_hits = 0


def _rate_gap() -> None:
    global _last_call
    wait = _gap - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    _last_call = time.time()


def _req(url: str, timeout: int = 45, accept: str | None = None,
         retries: int = 3) -> tuple[int, bytes]:
    global _gap, _used_proxy, _call_count, _rate_hits
    hdrs = {"User-Agent": UA}
    if accept:
        hdrs["Accept"] = accept
    last_err = (0, b"")
    for base in PROXIES:
        full = base + url
        for attempt in range(retries):
            _rate_gap()
            _call_count += 1
            try:
                req = urllib.request.Request(full, headers=hdrs)
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    body = r.read()
                    _used_proxy = bool(base)
                    _gap = GAP_PROXY if base else GAP_DIRECT
                    return r.status, body
            except urllib.error.HTTPError as e:
                body = b""
                try:
                    body = e.read()
                except Exception:
                    pass
                last_err = (e.code, body)
                if e.code in (403, 429):
                    _rate_hits += 1
                    ra = None
                    try:
                        ra = e.headers.get("Retry-After") if e.headers else None
                    except Exception:
                        pass
                    wait = int(ra) if (ra and str(ra).isdigit()) else (45 if e.code == 403 else 25)
                    print(f"      [rate {e.code}] 等 {wait}s", flush=True)
                    time.sleep(wait)
                    continue
                if e.code == 404:
                    return 404, body
                break
            except Exception as e:
                last_err = (0, str(e).encode())
                break
    return last_err


def _json(url: str, accept: str | None = None):
    st, body = _req(url, accept=accept)
    if st != 200:
        return None
    try:
        return json.loads(body)
    except Exception:
        return None


def _text(url: str) -> str | None:
    st, body = _req(url)
    if st != 200:
        return None
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return body.decode(enc)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", "replace")


# ---------------------------------------------------------------- 词表

# 不代表领域、只代表「这是个通用仓库」的 topics
GENERIC_TOPICS = {
    "awesome", "awesome-list", "awesome-lists", "hacktoberfest", "javascript",
    "typescript", "python", "react", "vue", "angular", "svelte", "nodejs",
    "node", "html", "css", "api", "cli", "library", "framework", "tool",
    "tools", "template", "boilerplate", "starter", "open-source", "opensource",
    "mit-license", "apache-2.0", "gpl", "good-first-issue", "beginner-friendly",
    "learning", "tutorial", "tutorials", "example", "examples", "demo", "demos",
    "productivity", "design", "ui", "ux", "frontend", "backend", "web",
    "webapp", "web-app", "app", "application", "software", "editor", "electron",
    "nextjs", "next-js", "vite", "tailwindcss", "tailwind", "docker", "rust",
    "rust-lang", "golang", "go", "java", "csharp", "cpp", "php", "ruby",
    "database", "server", "client", "http", "json", "rest", "graphql",
    "visualization", "charts", "svg", "canvas2d", "html5", "html5-canvas",
    "cross-platform", "desktop", "mobile", "responsive", "pwa", "spa",
    "self-hosted", "privacy", "offline", "local-first", "no-code", "low-code",
    "markdown", "text", "image", "images", "video", "audio", "file",
    "files", "storage", "sync", "collaboration-tool", "realtime",
    "realtime-collaboration", "websocket", "crdt", "yjs",
    # 下面这些是「任何领域都会打上」的标签，不是领域特征。
    # 它们可以做辅助 topic（用于交叉验证），但绝不能拿去扫头部 ——
    # 实测白板池因此混进 Qiskit(★8016, sdk)、WxJava(★33227, sdk)、
    # GSAP(★31810, canvas)、gpac(★3334, graphics)、f3d(★5136, graphics)。
    "sdk", "library-api", "api-client", "api-server", "wrapper", "bindings",
    "codex", "claude", "claude-code", "llm", "ai", "agent", "agents",
    "mcp", "mcp-server", "chatgpt", "openai", "gpt", "rag",
    "wiki", "docs", "documentation", "knowledge-base", "note-taking",
    "graphics", "rendering", "3d", "animation", "game", "games", "pixel-art",
    "iot", "security", "devops", "kubernetes", "linux", "windows", "macos",
    "android", "ios", "chrome-extension", "vscode-extension", "obsidian",
    # 跨领域的「协作/画布」标签：任何协作工具都会打，不能当领域证据。
    # 实测 GSAP(★31810, 动画库) 靠 canvas 混进白板池，
    # plankanban/planka(看板工具) 靠 collaboration 混进白板池。
    "canvas", "collaboration", "multiplayer", "realtime-collaboration",
    "infinite", "realtime", "self-hosted", "open-source",
}

# 弱领域词：通用动词/名词，任何图形相关项目的描述里都会出现。
# 它们可以当核心 topic（`topic:drawing` 确实是白板领域的主要标签，穷举它是对的），
# 但**不能**用「出现在描述里」来证明一个仓库属于这个领域 ——
# 实测 Skia / gofpdf / plotters / nanovg 都是靠描述里的 "drawing" 混进白板池的。
# 用法见 cmd_expand 的 dom_strong：弱词只有出现在**仓库名**里才采信。
WEAK_DOM_WORDS = {
    "drawing", "draw", "draws", "canvas", "sketch", "sketching", "paint",
    "painting", "pixel-art", "art", "graphics", "rendering", "svg",
    "绘图", "手绘", "图表", "drawing-app",
}

# 噪声形态：名字/描述命中 → 不是同类项目本体
NOISE_PATTERNS = [
    (re.compile(r"\bawesome[-\s]?\w*\b", re.I), "awesome-list"),
    (re.compile(r"\b(curated|collection|list|directory|catalog(ue)?)\s+(of|for)\b", re.I), "list"),
    (re.compile(r"\b(tutorial|course|lesson|textbook|handbook|cheatsheet|cheat-sheet|interview|leetcode|roadmap|study)\b", re.I), "tutorial"),
    (re.compile(r"\b(portfolio|resume|my[- ]?first|practice|homework|assignment|playground|sandbox)\b", re.I), "practice"),
    (re.compile(r"(面试|教程|笔记|学习|入门|资源|资料|合集|导航|刷题|简历|课程|面试题)"), "zh-tutorial"),
    (re.compile(r"\b(free-for-dev|free-programming|public-apis|build-your-own)\b", re.I), "list"),
    # 「whiteboard」是招聘圈的行话（白板面试），会带进大量招聘清单。
    # 实测 poteto/hiring-without-whiteboards ★53868 排进前 30，完全是误召回。
    (re.compile(r"\b(hiring|jobs?|recruit(ing|ment)?|career|careers)\b", re.I), "jobs"),
    # 图表库/数据可视化是相邻领域，不是同类应用。
    # 实测 apertureless/vue-chartjs、alexlenail/NN-SVG 因名字带 chart/diagram 被召回。
    (re.compile(r"\b(chartjs|chart\.js|plotly|plot(ting)?\s+library|"
                r"data-?visuali[sz]ation|dashboard)\b", re.I), "adjacent"),
    # 图形基础设施（渲染/调试/2D 绘图库）是**底层**，不是同类应用。
    # 实测 baldurk/renderdoc(★11389,"graphics debugging tool")、
    # google/skia、memononen/nanovg、plotters、gofpdf 都是靠描述里的
    # "drawing"/"graphics" 混进白板池的。它们的用户是开发者，不是画板用户。
    (re.compile(r"\b(graphics?\s+(debugging|library|api|engine|programming)|"
                r"rendering\s+(engine|library)|"
                r"2d\s+(vector\s+)?graphic|3d\s+(vector\s+)?graphic|"
                r"on\s+top\s+of\s+(opengl|vulkan|directx|metal)|"
                r"pdf\s+(document\s+)?(generator|library|writer))\b", re.I), "adjacent"),
]

# 关键词里绝不该出现的词
STOPWORDS = set("""
a an the and or but if then else for while of to in on at by with from as is are
was were be been being do does did done have has had will would can could should
may might must this that these those it its my your our their his her them we you
i me us not no yes all any some more most other such only own same so than too very
just also into over under about above below between during before after again
further once here there when where why how what which who whom whose
app apps application project tool tools library framework package module plugin
extension starter template boilerplate example demo sample test tests docs
open source opensource free best new simple small lightweight fast modern
make build built create created creating using used use uses based
support supports supported feature features support实现 支持 使用 基于
github repo repository code source written implemented
""".split())

# 中文/近义 → 英文 topic 扩展
SYNONYMS = {
    "白板": ["whiteboard", "canvas", "drawing", "diagram"],
    "看板": ["kanban", "whiteboard", "board", "task-management"],
    "画布": ["canvas", "whiteboard", "drawing"],
    "笔记": ["notes", "note-taking", "markdown", "wiki", "knowledge-base"],
    "文档": ["documentation", "docs", "wiki", "knowledge-base", "markdown"],
    "聊天": ["chat", "messaging", "instant-messaging", "chatbot"],
    "音乐": ["music", "audio", "player", "streaming"],
    "视频": ["video", "ffmpeg", "media", "player", "streaming"],
    "编辑器": ["editor", "ide", "text-editor", "wysiwyg"],
    "监控": ["monitoring", "observability", "metrics", "dashboard", "apm"],
    "后台": ["dashboard", "admin", "cms", "admin-panel"],
    "爬虫": ["crawler", "scraper", "spider", "scraping"],
    "游戏": ["game", "gamedev", "game-engine", "pygame"],
    "待办": ["todo", "task", "kanban", "task-management", "gtd"],
    "截图": ["screenshot", "screen-capture", "ocr", "screen-recorder"],
    "下载": ["downloader", "download-manager", "torrent", "bittorrent"],
    "相册": ["photo", "gallery", "image-viewer", "photo-gallery"],
    "地图": ["map", "maps", "gis", "mapping", "leaflet"],
    "股票": ["stock", "trading", "finance", "quant", "market-data"],
    "翻译": ["translation", "translate", "i18n", "localization"],
    "搜索": ["search", "search-engine", "full-text-search", "elasticsearch"],
    "代理": ["proxy", "vpn", "tunnel", "shadowsocks"],
    "密码": ["password", "password-manager", "vault", "secrets"],
    "记账": ["accounting", "bookkeeping", "finance", "expense-tracker"],
    "日历": ["calendar", "scheduling", "todo", "task-management"],
    "邮件": ["email", "mail", "smtp", "imap", "newsletter"],
    "博客": ["blog", "static-site-generator", "cms", "markdown"],
    "问卷": ["survey", "form", "form-builder", "questionnaire"],
    "表格": ["spreadsheet", "table", "excel", "grid", "datagrid"],
    "流程图": ["diagram", "flowchart", "mermaid", "graph-editor"],
    "思维导图": ["mindmap", "mind-map", "diagram", "outliner"],
    "字幕": ["subtitle", "subtitles", "srt", "caption"],
    "语音": ["speech", "tts", "asr", "voice", "audio"],
    "识别": ["ocr", "recognition", "detection", "classifier"],
    "去重": ["deduplication", "dedupe", "duplicate-detection"],
    "备份": ["backup", "sync", "restore", "snapshot"],
}

# 依赖名 → 技术标签
FRAMEWORK_TAGS = {
    "react": "React", "react-dom": "React", "vue": "Vue", "svelte": "Svelte",
    "solid-js": "Solid", "angular": "Angular", "next": "Next.js", "nuxt": "Nuxt",
    "astro": "Astro", "vite": "Vite", "webpack": "Webpack", "electron": "Electron",
    "tauri": "Tauri", "wails": "Wails", "flutter": "Flutter",
    "react-native": "React Native", "expo": "Expo",
    "express": "Express", "fastify": "Fastify", "koa": "Koa",
    "@nestjs/core": "NestJS", "hono": "Hono",
    "django": "Django", "flask": "Flask", "fastapi": "FastAPI",
    "tornado": "Tornado", "aiohttp": "aiohttp", "starlette": "Starlette",
    "spring-boot-starter-web": "Spring", "gin": "Gin", "fiber": "Fiber",
    "actix-web": "Actix", "axum": "Axum", "rocket": "Rocket",
    "yjs": "Yjs/CRDT", "automerge": "Automerge/CRDT",
    "socket.io": "Socket.IO", "ws": "WebSocket", "webrtc": "WebRTC",
    "liveblocks": "Liveblocks", "partykit": "PartyKit",
    "konva": "Konva", "fabric": "Fabric.js", "pixi.js": "PixiJS",
    "three": "Three.js", "d3": "D3", "roughjs": "Rough.js",
    "prosemirror-model": "ProseMirror", "@tiptap/core": "Tiptap",
    "slate": "Slate", "codemirror": "CodeMirror",
    "@codemirror/state": "CodeMirror", "monaco-editor": "Monaco",
    "lexical": "Lexical", "mermaid": "Mermaid", "markdown-it": "markdown-it",
    "remark": "Remark", "unified": "Unified",
    "prisma": "Prisma", "@prisma/client": "Prisma", "drizzle-orm": "Drizzle",
    "typeorm": "TypeORM", "sequelize": "Sequelize", "mongoose": "Mongoose",
    "sqlalchemy": "SQLAlchemy", "alembic": "Alembic",
    "redux": "Redux", "zustand": "Zustand", "mobx": "MobX", "jotai": "Jotai",
    "tailwindcss": "Tailwind", "styled-components": "styled-components",
    "@emotion/react": "Emotion",
    "openai": "OpenAI SDK", "langchain": "LangChain",
    "llama-index": "LlamaIndex", "transformers": "Transformers",
    "torch": "PyTorch", "tensorflow": "TensorFlow", "onnxruntime": "ONNX",
    "opencv-python": "OpenCV", "opencv": "OpenCV", "pillow": "Pillow",
    "ffmpeg-python": "FFmpeg", "moviepy": "MoviePy",
    "selenium": "Selenium", "playwright": "Playwright", "puppeteer": "Puppeteer",
    "scrapy": "Scrapy", "beautifulsoup4": "BeautifulSoup", "bs4": "BeautifulSoup",
    "pandas": "pandas", "numpy": "NumPy", "polars": "Polars",
    "redis": "Redis", "pymongo": "MongoDB", "psycopg2": "Postgres",
    "psycopg": "Postgres", "asyncpg": "Postgres", "duckdb": "DuckDB",
    "clickhouse-driver": "ClickHouse", "supabase": "Supabase",
    "firebase": "Firebase", "pocketbase": "PocketBase",
    "docker": "Docker", "kubernetes": "Kubernetes",
    "vitest": "Vitest", "jest": "Jest", "pytest": "pytest",
    "cypress": "Cypress", "@playwright/test": "Playwright",
    "go-git": "go-git", "gin-gonic": "Gin",
}

MANIFESTS = [
    "package.json", "requirements.txt", "pyproject.toml", "setup.py",
    "go.mod", "Cargo.toml", "composer.json", "pubspec.yaml",
    "Gemfile", "pom.xml", "build.gradle", "build.gradle.kts", "CMakeLists.txt",
]
MANIFEST_BASENAMES = {m.lower() for m in MANIFESTS}

CODE_EXT = {
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript",
    ".vue": "Vue", ".svelte": "Svelte", ".astro": "Astro",
    ".py": "Python", ".go": "Go", ".rs": "Rust", ".java": "Java",
    ".kt": "Kotlin", ".kts": "Kotlin", ".swift": "Swift", ".dart": "Dart",
    ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".cpp": "C++", ".cc": "C++",
    ".c": "C", ".h": "C/C++", ".hpp": "C++", ".lua": "Lua", ".ex": "Elixir",
    ".exs": "Elixir", ".scala": "Scala", ".m": "ObjC", ".mm": "ObjC",
    ".sol": "Solidity", ".zig": "Zig", ".sh": "Shell", ".ps1": "PowerShell",
    ".html": "HTML", ".css": "CSS", ".scss": "CSS",
}


# ---------------------------------------------------------------- 工具

def norm_seed(s: str) -> str:
    s = s.strip().rstrip("/")
    s = re.sub(r"^https?://(?:www\.)?github\.com/", "", s, flags=re.I)
    s = re.sub(r"\.git$", "", s)
    s = re.sub(r"^git@github\.com:", "", s)
    parts = [p for p in s.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return s


def fmt_int(n) -> str:
    if n is None:
        return "-"
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1000:
        return f"{n/1000:.1f}k"
    return str(n)


def days_since(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).days
    except Exception:
        return None


def tokens(text: str) -> list[str]:
    """拆词并过滤停用词。只保留有信息量的词。"""
    out = []
    for w in re.findall(r"[a-zA-Z][a-zA-Z0-9\-]{1,}", text):
        lw = w.lower().strip("-")
        if len(lw) < 3 or lw in STOPWORDS or lw in GENERIC_TOPICS:
            continue
        out.append(lw)
    return out


def noise_flags(name: str, desc: str, topics: list[str]) -> list[str]:
    flags = []
    hay = f"{name} {desc or ''}"
    for pat, tag in NOISE_PATTERNS:
        if pat.search(hay):
            flags.append(tag)
            break
    return flags


def noise_vetoed(flags: list[str], hits: int) -> list[str]:
    """强领域证据可以否决噪声标记。

    `opf/openproject` ★18k 命中了 7 个领域 topic（agile-development/boards/gantt/
    bug-tracker/...），但描述里有 "practice" 这个词就被判成练习项目 —— 这是
    `\bpractice\b` 正则误伤（OpenProject 的官方描述是
    "OpenProject is the leading open source project management software"，
    某个版本里带 "best practices"）。

    判据：命中 >= 3 个领域 topic 的仓库，噪声标记一律不采信。
    一个仓库同时打了 3 个以上领域标签，它就是这个领域的项目，
    描述里出现 tutorial/practice/list 这些词只是巧合。
    """
    if hits >= 3:
        return []
    return flags


def domain_purity(r: dict, domain_topics: set[str]) -> tuple[int, float]:
    """返回 (命中领域 topic 数, 领域纯度)。
    纯度 = 命中数 / 非通用 topic 总数 —— 判断这个仓库是不是「以这个领域为主业」。"""
    non_generic = [t for t in r.get("topics", []) if t.lower() not in GENERIC_TOPICS]
    hits = len(domain_topics & {t.lower() for t in r.get("topics", [])})
    purity = hits / max(1, len(non_generic)) if non_generic else 0.0
    return hits, round(purity, 3)


def parse_repo(it: dict, why: str) -> dict:
    lic = it.get("license") or {}
    return {
        "full_name": it.get("full_name"),
        "html_url": it.get("html_url"),
        "description": (it.get("description") or "").strip(),
        "topics": [t.lower() for t in (it.get("topics") or [])],
        "stars": it.get("stargazers_count") or 0,
        "forks": it.get("forks_count") or 0,
        "open_issues": it.get("open_issues_count") or 0,
        "language": it.get("language"),
        "size_kb": it.get("size") or 0,
        "license": lic.get("spdx_id") or "",
        "pushed_at": it.get("pushed_at"),
        "created_at": it.get("created_at"),
        "archived": bool(it.get("archived")),
        "fork": bool(it.get("fork")),
        "default_branch": it.get("default_branch") or "main",
        "homepage": (it.get("homepage") or "").strip(),
        "found_by": [why],
        "flags": noise_flags(it.get("name") or "", it.get("description") or "",
                             it.get("topics") or []),
    }


def merge(a: dict, b: dict) -> dict:
    a["found_by"] = sorted(set(a["found_by"]) | set(b["found_by"]))
    a["flags"] = sorted(set(a["flags"]) | set(b["flags"]))
    a["topics"] = sorted(set(a["topics"]) | set(b["topics"]))
    for k in ("description", "license", "language", "homepage"):
        if not a.get(k) and b.get(k):
            a[k] = b[k]
    a["stars"] = max(a["stars"], b["stars"])
    a["forks"] = max(a["forks"], b["forks"])
    return a


# ---------------------------------------------------------------- search

def search_page(q: str, sort: str = "stars", page: int = 1,
                per_page: int = 100) -> tuple[int, list[dict]]:
    qs = urllib.parse.urlencode({
        "q": q, "sort": sort, "order": "desc",
        "per_page": per_page, "page": page,
    })
    d = _json(f"{API}/search/repositories?{qs}")
    if not isinstance(d, dict):
        return -1, []
    return d.get("total_count", 0), d.get("items", []) or []


def search_all(q: str, cap: int = 1000, sort: str = "stars",
               verbose: bool = False) -> list[dict]:
    out: list[dict] = []
    page = 1
    while len(out) < cap and page <= 10:
        total, items = search_page(q, sort=sort, page=page)
        if total < 0 or not items:
            break
        out.extend(items)
        if verbose:
            print(f"        p{page}: +{len(items)} / {total}", flush=True)
        if len(out) >= total or len(items) < 100:
            break
        page += 1
    return out


def search_exhaustive(q_base: str, star_floor: int = 3,
                      verbose: bool = False, cap: int = 1000) -> list[dict]:
    """带 star 分桶的穷举，突破 1000 条上限。

    star_floor：低于这个星数的仓库直接不收。GitHub 上 0 星的仓库绝大多数是
    个人练习/空壳，全收进来会让分桶在最底层爆掉（实测 topic:whiteboard 1629 条里
    1377 条在 0..10 区间，按年份切要几十次调用）。

    cap：本次最多收多少条。辅助 topic 的头部扫描用 cap=100 只抓第一页 ——
    那些 topic 的查询里已经带了 `stars:>=200`，结果集本来就是「头部」，
    分桶没有意义，只会白烧调用。"""
    total, _ = search_page(q_base, per_page=1)
    if total < 0:
        return []
    if total == 0:
        return []
    if verbose:
        print(f"      total={total}", flush=True)

    # 先看加了下限之后还剩多少
    qf = q_base if star_floor <= 0 else f"{q_base} stars:>={star_floor}"
    nf, _ = search_page(qf, per_page=1)
    if nf <= 0:
        if verbose:
            print(f"      stars>={star_floor} 后为空，跳过", flush=True)
        return []
    if verbose and nf != total:
        print(f"      stars>={star_floor} 后 {nf}", flush=True)
    if nf <= 1000:
        return search_all(qf, cap=cap, verbose=verbose)

    # 小 cap 的调用（辅助 topic 头部扫描）**不走分桶**。
    # 分桶是为了突破 1000 上限把全量拿全；辅助 topic 只想要头部，
    # 分桶反而会按年份切几十次。实测 auxhead:markdown stars:>=200 有 1357 条，
    # 触发分桶后开始按年份切，白烧调用。
    if cap <= 100:
        return search_all(qf, cap=cap, verbose=verbose)

    items: list[dict] = []
    lo_floor = max(star_floor, 0)
    for lo, hi in [(lo_floor, 10), (10, 50), (50, 200), (200, 1000),
                   (1000, 5000), (5000, 20000), (20000, None)]:
        if hi is not None and hi <= lo:
            continue
        sq = f"stars:>={lo}" if hi is None else f"stars:{lo}..{hi}"
        sub = f"{q_base} {sq}"
        st, _ = search_page(sub, per_page=1)
        if st <= 0:
            continue
        if verbose:
            print(f"        {sq}: {st}", flush=True)
        if st <= 1000:
            items.extend(search_all(sub, verbose=False))
        else:
            for yr in range(datetime.now().year, 2007, -1):
                sub2 = f"{sub} pushed:{yr}-01-01..{yr}-12-31"
                st2, _ = search_page(sub2, per_page=1)
                if st2 <= 0:
                    continue
                if verbose:
                    print(f"          {yr}: {st2}", flush=True)
                items.extend(search_all(sub2, verbose=False))
    return items


# ---------------------------------------------------------------- probe

def cmd_probe(args) -> int:
    print("=== repo-finder 通路探测 ===\n")
    tests = [
        ("core  /rate_limit", f"{API}/rate_limit"),
        ("search 基础查询", f"{API}/search/repositories?q=topic:whiteboard&per_page=1"),
        ("tree 递归", f"{API}/repos/excalidraw/excalidraw/git/trees/HEAD?recursive=1"),
        ("raw README", f"{RAW}/excalidraw/excalidraw/master/README.md"),
    ]
    for name, url in tests:
        t0 = time.time()
        st, body = _req(url)
        ms = int((time.time() - t0) * 1000)
        via = "gh-proxy" if _used_proxy else "direct"
        print(f"  [{'OK ' if st == 200 else 'ERR'}] {name:<20} {st}  {ms}ms  via={via}")
        if st == 200 and "rate_limit" in url:
            try:
                d = json.loads(body)
                for k, v in d.get("resources", {}).items():
                    if k in ("core", "search"):
                        print(f"         {k}: {v['remaining']}/{v['limit']}")
            except Exception:
                pass
    print(f"\n  本轮调用 {_call_count} 次")
    return 0


# ---------------------------------------------------------------- 领域特征

def learn_domain(seeds: list[str], queries: list[str],
                 explicit_topics: list[str], max_core: int,
                 probe_topics: bool = True, kw_max_total: int = 150000) -> dict:
    """从种子 + 查询里学出领域特征，并对 topic 做宽窄分层。"""
    topic_score: Counter = Counter()
    keywords: set[str] = set()
    seed_meta: list[dict] = []
    seed_names: set[str] = set()

    for s in seeds:
        d = _json(f"{API}/repos/{s}")
        if not isinstance(d, dict):
            print(f"  [warn] 拉不到种子 {s}")
            continue
        seed_meta.append(d)
        if d.get("name"):
            seed_names.add(d["name"].lower())
        ts = [t.lower() for t in (d.get("topics") or [])]
        print(f"  种子 {s}: {d.get('stargazers_count')}★  topics={ts}")
        for t in ts:
            if t not in GENERIC_TOPICS:
                topic_score[t] += 4
        # 只用仓库名做关键词，描述里的词噪声太大（"agent"、"like" 这种）
        for w in tokens(d.get("name") or ""):
            keywords.add(w)

    for q in queries:
        total, items = search_page(q, per_page=50)
        if total <= 0:
            print(f"  [warn] query 无结果: {q}")
            continue
        print(f"  query '{q}': total={total}")
        for it in items:
            for t in (it.get("topics") or []):
                tl = t.lower()
                if tl not in GENERIC_TOPICS:
                    topic_score[tl] += 1
        # query 里的词是最可信的关键词来源
        for w in tokens(q):
            keywords.add(w)
        for zh, syns in SYNONYMS.items():
            if zh in q:
                for s in syns:
                    topic_score[s] += 2

    for t in explicit_topics:
        topic_score[t.lower()] += 99

    # 同义词扩展（按已有 topic 反查）
    for t in list(topic_score):
        for zh, syns in SYNONYMS.items():
            if t in syns:
                for s in syns:
                    if s != t:
                        topic_score[s] += 1

    ranked = [t for t, _ in topic_score.most_common(50)]

    # ---- 宽窄分层：探测每个 topic 的全局总量
    core, aux, broad, product = [], [], [], []
    totals: dict[str, int] = {}
    if probe_topics:
        print("\n  探测 topic 宽窄：")
        for t in ranked:
            st, _ = search_page(f"topic:{t}", per_page=1)
            if st <= 0:
                continue
            totals[t] = st
            # 产品名 topic（等于某个种子仓库名）不是领域标签：
            # topic:excalidraw 搜出来是 excalidraw 生态，不是同类白板项目
            if t in seed_names:
                product.append((t, st))
                print(f"    {st:>8}  topic:{t}   (产品名 → 降级)")
                continue
            if st <= args_topic_core_max:
                if len(core) < max_core:
                    core.append((t, st))
                    print(f"    {st:>8}  topic:{t}   (核心)")
                else:
                    aux.append((t, st))
                    print(f"    {st:>8}  topic:{t}   (超出上限 → 辅助)")
            elif st <= args_topic_aux_max:
                aux.append((t, st))
                print(f"    {st:>8}  topic:{t}   (辅助)")
            else:
                broad.append((t, st))
                print(f"    {st:>8}  topic:{t}   (过宽，弃用)")
            if len(core) + len(aux) >= 14:
                break
    else:
        core = [(t, -1) for t in ranked[:max_core]]

    if not core and aux:
        core = aux[:max_core]
        aux = aux[max_core:]

    # 关键词量级过滤：太宽的词（"agent" 250 万条）搜出来全是噪声
    kw_ok: list[str] = []
    for k in sorted(keywords):
        if k in STOPWORDS or len(k) < 3:
            continue
        st, _ = search_page(f"{k} in:name,description", per_page=1)
        if st < 0 or st == 0 or st > kw_max_total:
            print(f"    [kw] '{k}' total={st} → 弃用（过宽/无结果）")
            continue
        kw_ok.append(k)
        print(f"    [kw] '{k}' total={st} → 保留")
        if len(kw_ok) >= 4:
            break

    return {
        "topics_core": [t for t, _ in core],
        "topics_aux": [t for t, _ in aux],
        "topics_broad": [t for t, _ in broad],
        "topics_product": [t for t, _ in product],
        "topic_totals": totals,
        "keywords": kw_ok,
        "seeds": seed_meta,
    }


args_topic_core_max = 4000
args_topic_aux_max = 60000


# ---------------------------------------------------------------- expand

def build_plan(core: list[str], aux: list[str], kws: list[str],
               lang: str, min_stars: int,
               aux_star_floor: int = 200) -> list[tuple[str, str, str]]:
    """第一轮查询计划：穷举 core topic + 关键词 + 辅助 topic 的「头部扫描」。

    为什么不做 topic 交叉：`topic:A topic:B` 是 `topic:A` 的子集，
    core 全穷举后交叉查询新增恒为 0（实测 6 个交叉查询全部 +0）。

    但辅助 topic 必须**单独扫头部**，这是实测撞出来的召回漏洞：

      `go-vikunja/vikunja` ★6259 只打了 `project-management / todo / self-hosted`，
      这三个全是辅助 topic，一个核心 topic 都没有 → 永远抓不到。
      `mattermost/focalboard` ★26582 同理（打的是 `trello / asana / notion`）。

    它们是这个领域最重要的项目，却因为作者打标签的习惯而漏掉。
    辅助 topic 不能穷举（`project-management` 全局上万），但可以只扫头部：
    `topic:aux stars:>=200` 一条查询就能拿到这个标签下的所有重要项目。

    成本：每个辅助 topic 1 次 search 调用（不是几十次），可忽略。
    """
    plan: list[tuple[str, str, str]] = []
    for t in core:
        q = f"topic:{t}"
        if lang:
            q += f" language:{lang}"
        if min_stars:
            q += f" stars:>={min_stars}"
        plan.append((q, f"topic:{t}", "core"))
    for kw in kws:
        q = f"{kw} in:name,description"
        if lang:
            q += f" language:{lang}"
        plan.append((q, f"kw:{kw}", "kw"))
    # 辅助 topic 头部扫描：只捞星标够高的，控制成本同时补上召回漏洞
    for t in aux:
        if t in core:
            continue
        # 通用 topic 不做头部扫描。`sdk` / `markdown` / `codex` / `wiki` 这些
        # 在**任何**领域都会出现（Qiskit 打 sdk、WxJava 打 sdk、openapi-generator 打 sdk），
        # 扫它们的头部等于随机抽高星项目进来。实测白板池里因此混进
        # Qiskit(★8016)、WxJava(★33227)、GSAP(★31810)、gpac(★3334)、f3d(★5136)，
        # 而且 aux_hits=1 还让它们躲过了 off-topic 判定。
        if t.lower() in GENERIC_TOPICS:
            continue
        q = f"topic:{t}"
        if lang:
            q += f" language:{lang}"
        q += f" stars:>={aux_star_floor}"
        plan.append((q, f"auxhead:{t}", "aux"))
    return plan


# 生态角色后缀：这些 topic 是「围绕某个工具的插件/模板」，不是同类项目本体
ECOSYSTEM_SUFFIX = re.compile(
    r"-(plugin|plugins|extension|extensions|template|templates|theme|themes|"
    r"boilerplate|starter|starter-kit|example|examples|demo|integration|"
    r"wrapper|binding|bindings|cli|config|preset|sdk)$", re.I)

# 生态角色词（判断**仓库本身**是不是围绕某个产品构建的，不是判断 topic）
# 和 ECOSYSTEM_SUFFIX 的区别：那个看 topic 名，这个看仓库名和描述。
# 实测白板领域 7716 个「同类」里混了 590 个这类东西：
#   vite-plugin-tldraw / tldraw-cli / whiteboard-mcp / ExcaliDash(自托管 excalidraw)
#   quickdrawjs/quickdraw（"an open-source tldraw SDK"）
# 它们是「基于 X 做的插件/封装/托管版」，不是「另一个 X」。
ECOSYSTEM_ROLE = re.compile(
    # 边界用零宽断言 (?<![a-z0-9]) / (?![a-z0-9]) 而不是 \b：
    #   `mcp_excalidraw` / `whiteboard_mcp` 里 mcp 后面跟的是下划线，
    #   而 \b 认为 `_` 是词字符，匹配不到 —— yctimlin/mcp_excalidraw ★2718 就是这么漏的。
    # 也不要用 (?:^|[^a-z0-9])：它会把边界字符（比如 `-`）也吃进 group(0)，
    #   导致返回 `生态角色:名字含 '-cli'` 而不是 `'cli'`。
    r"(?<![a-z0-9])(plugin|plugins|extension|extensions|addon|add-on|widget|"
    r"wrapper|bindings?|port|ports|clone|reimplementation|"
    r"template|boilerplate|starter|starter-kit|"
    r"mcp|mcp-server|skill|skills|"
    r"cli|sdk|api-client|client-library|"
    r"for[- ]obsidian|for[- ]vscode|for[- ]jupyter|for[- ]notion|for[- ]slack|"
    r"obsidian|vscode|jupyter|unraid|docker-image|helm-chart|"
    r"self[- ]hosted|dockerized|deploy)(?![a-z0-9])", re.I)

# 「基于 X」的措辞：描述里出现这些，说明它是 X 的衍生品而不是同类
DERIVED_FROM = re.compile(
    r"\b(based on|built on|built with|powered by|using|wrapper for|"
    r"for|alternative to|replacement for|fork of|clone of|"
    r"an? [a-z-]+ (sdk|library|plugin|extension|template|widget))\b", re.I)


def is_ecosystem_repo(full_name: str, description: str,
                      seed_names: set[str]) -> str | None:
    """判断一个仓库是不是「围绕某个产品/工具构建的生态件」，而不是同类项目本体。

    返回判定原因，或 None 表示它是同类本体。

    为什么需要这一条：topic 级别的 ECOSYSTEM_SUFFIX 只能挡住「打了 -plugin 标签的
    topic」，挡不住仓库自己就是插件 —— `vite-plugin-tldraw` 打的是 topic:tldraw，
    而 topic:tldraw 本身是合法领域标签（虽然会被产品名判据降级）。

    三个子判据，按可靠度排序：

    1. **名字里带生态角色词** → `tldraw-cli` / `whiteboard-mcp` / `vite-plugin-tldraw`
       最可靠，直接判。

    2. **描述里自称是某产品的 SDK/插件/模板** → `quickdrawjs/quickdraw`:
       "The MIT-licensed infinite-canvas whiteboard SDK. An open-source tldraw..."
       注意「another tldraw」这种是**同类**（另一个白板），
       而「tldraw SDK」这种是**衍生品**（白板的 SDK）。区分靠名词位置。

    3. **描述里是 X 的托管版/部署版** → `junkerderprovinz/excalidraw`:
       "Self-hosted Excalidraw for Unraid" —— 这是 excalidraw 的部署包，不是新项目。
    """
    name = full_name.split("/")[-1].lower()
    desc = (description or "").lower()

    # 1. 名字带生态角色词（但要排除名字本身就是领域词的情况）
    m = ECOSYSTEM_ROLE.search(name)
    if m and m.group(0).lower() not in {
        "clone", "port", "client", "sdk", "api-client", "for",
    }:
        return f"生态角色:名字含 '{m.group(0)}'"

    # 2. 自称是某产品的 SDK/插件/库
    for s in seed_names:
        if s and s in desc:
            # "an open-source tldraw SDK" → 衍生品
            # "another tldraw" / "like tldraw" → 同类
            if re.search(rf"\b{s}\b\s+(sdk|library|plugin|extension|template|"
                         rf"widget|wrapper|binding|api)\b", desc):
                return f"生态角色:自称 '{s}' 的衍生品"
            if re.search(rf"\b(self[- ]hosted|hosted|deploy(ment)?|docker)\b[^.]*\b{s}\b",
                         desc):
                return f"生态角色:'{s}' 的部署/托管包"
            if re.search(rf"\b{s}\b[^.]*\b(self[- ]hosted|deploy(ment)?|docker)\b", desc):
                return f"生态角色:'{s}' 的部署/托管包"

    # 3. 明确说自己是 fork / clone / 重实现
    if re.search(r"\b(fork of|clone of|reimplementation of|port of)\b", desc):
        return "生态角色:fork/移植"

    return None


def build_closure_plan(repos: dict[str, dict], done_topics: set[str],
                       seed_names: set[str], core_topics: set[str],
                       lang: str, min_stars: int,
                       min_repo_count: int, max_new: int,
                       size_ceiling: int = 4000,
                       min_novelty: float = 0.5,
                       min_affinity: float = 0.25) -> tuple[list[tuple[str, str, str]], dict]:
    """topic 闭包：从已抓仓库里挖出**还属于这个领域、但还没穷举过**的 topic。

    四条判据，缺一条就会污染（每条都是实测撞出来的）：

    1. **全局总量天花板**（size_ceiling）
       `canvas` 在 358/5177 个仓库里出现，看着很像领域词；但 `topic:canvas`
       全局有 21200 个仓库 —— 穷举它会拉进 4430 个几乎全无关的仓库、烧 40+ 次调用。
       `claude-code`(138832)、`mcp`(139686)、`ai`(201274) 同理。

       > 踩过的坑：第一版用 lift（领域内出现率 ÷ 全局出现率）做判据，
       > 结果 canvas lift=1377、sketch-plugin=42665、excalidraw=18236 **全部通过**。
       > lift 在局部样本本身就被领域严重偏置时没有区分度，绝对天花板才有。

    2. **不是产品名**（seed_names）
       `topic:excalidraw` 有 867 个仓库，但那是 excalidraw 的插件/模板生态，
       不是「另一个白板项目」。

    3. **不是生态角色**（ECOSYSTEM_SUFFIX）
       `sketch-plugin` 477 个 —— 但它是 Sketch.app 的插件，是「围绕某个设计工具的东西」，
       不是同类项目本体。

    4. **领域亲和度**（min_affinity）—— 这条专门治「窄但无关」的漂移
       `markdown-editor`(3445)、`katex`(1345)、`markdown-viewer`(1401)、`paint`(1047)
       全部通过前三关：够窄、够新、不是产品名、不是生态角色。
       但它们根本不是同一个领域 —— `katex` 是数学公式渲染，`markdown-viewer` 是文档预览。

       判据：抽 `topic:t` 第一页，看有多少**同时带有本领域的核心 topic**。
       亲和度低 = 这是另一个圈子，只是偶尔有交集。

       实测分界很清楚：
         mermaid / drawio / graphviz / uml / plantuml / diagramming → 亲和度高，采纳
         katex / markdown-viewer / markdown-editor / paint / dot     → 亲和度低，弃用
    """
    n_local = max(len(repos), 1)
    tc: Counter = Counter()
    for r in repos.values():
        for t in set(r.get("topics", [])):
            if t in GENERIC_TOPICS or t in done_topics:
                continue
            tc[t] += 1

    core_l = {t.lower() for t in core_topics}
    plan: list[tuple[str, str, str]] = []
    picked: dict[str, dict] = {}
    known = set(repos.keys())

    for t, n in tc.most_common(80):
        if n < min_repo_count:
            break
        if len(plan) >= max_new:
            break
        if t in seed_names:
            print(f"    [closure] {t}: {n}/{n_local} → 弃用（产品名，非领域标签）", flush=True)
            continue
        if ECOSYSTEM_SUFFIX.search(t):
            print(f"    [closure] {t}: {n}/{n_local} → 弃用（生态角色，非同类项目）", flush=True)
            continue
        total, sample = search_page(f"topic:{t}", per_page=100)
        if total <= 0:
            continue
        if total > size_ceiling:
            print(f"    [closure] {t}: {n}/{n_local}，全局 {total} > {size_ceiling} "
                  f"→ 弃用（过宽，穷举会污染）", flush=True)
            continue
        if not sample:
            continue

        # 判据 4：领域亲和度 —— 抽样仓库里有多少同时带核心 topic
        on_domain = sum(1 for it in sample
                        if core_l & {x.lower() for x in (it.get("topics") or [])})
        affinity = on_domain / len(sample)
        if affinity < min_affinity:
            print(f"    [closure] {t}: {n}/{n_local}，全局 {total}，"
                  f"亲和度 {affinity:.0%} < {min_affinity:.0%} "
                  f"→ 弃用（另一个圈子，只是偶尔交集）", flush=True)
            continue

        # 新颖度：只是同批仓库的另一个标签就没有增量
        new_n = sum(1 for it in sample if it.get("full_name") not in known)
        novelty = new_n / len(sample)
        if novelty < min_novelty:
            print(f"    [closure] {t}: {n}/{n_local}，全局 {total}，亲和度 {affinity:.0%}，"
                  f"新颖度 {novelty:.0%} → 弃用（同批仓库的另一个标签）", flush=True)
            continue

        q = f"topic:{t}"
        if lang:
            q += f" language:{lang}"
        if min_stars:
            q += f" stars:>={min_stars}"
        plan.append((q, f"closure:{t}", "closure"))
        picked[t] = {"local": n, "global": total,
                     "affinity": round(affinity, 2), "novelty": round(novelty, 2)}
        print(f"    [closure] {t}: {n}/{n_local}，全局 {total}，"
              f"亲和度 {affinity:.0%}，新颖度 {novelty:.0%} → 采纳", flush=True)
    return plan, picked


def cmd_expand(args) -> int:
    global args_topic_core_max, args_topic_aux_max
    args_topic_core_max = args.topic_core_max
    args_topic_aux_max = args.topic_aux_max

    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    dom_p = work / "domain.json"

    seeds = [norm_seed(s) for s in (args.seed or [])]
    queries = list(args.query or [])
    topics = list(args.topic or [])

    if args.resume and dom_p.exists():
        dom = json.loads(dom_p.read_text("utf-8"))
        print("[resume] 复用已学到的领域特征")
    else:
        print("=== 1. 学习领域特征 ===")
        dom = learn_domain(seeds, queries, topics, args.max_topics,
                           probe_topics=not args.no_probe)
        dom_p.write_text(json.dumps(dom, ensure_ascii=False, indent=1), "utf-8")

    core = dom["topics_core"]
    aux = dom["topics_aux"]
    kws = dom["keywords"]
    print(f"\n  核心 topic（窄，可穷举）: {core}")
    print(f"  辅助 topic（宽，只做交叉）: {aux[:8]}")
    print(f"  关键词: {kws}")
    if dom.get("topics_product"):
        print(f"  产品名 topic（已降级，不当领域标签）: {dom['topics_product']}")

    if not core:
        print("\n[err] 没学到任何核心 topic。请用 --topic 手动指定。")
        return 1

    # ---- 查询计划
    plan = build_plan(core, aux, kws, args.lang, args.min_stars,
                      aux_star_floor=args.aux_star_floor)

    # 去重
    seen_q = set()
    plan = [p for p in plan if not (p[0] in seen_q or seen_q.add(p[0]))]

    if args.dry_run:
        print(f"\n=== 查询计划（dry-run，{len(plan)} 条首轮 + 最多 {args.closure_rounds} 轮闭包）===")
        est = 0
        for q, why, tier in plan:
            total, _ = search_page(q, per_page=1)
            pages = min(math.ceil(total / 100), 10) if total > 0 else 0
            est += pages + 1
            print(f"  {total:>8}  [{tier:<5}] {why:<30} {q}")
        print(f"\n  首轮预计 {est} 次调用 ≈ {int(est * _gap / 60)} 分钟")
        print(f"  闭包轮会从已抓仓库的 topics 里继续挖，每轮最多 {args.closure_max_new} 个新 topic")
        return 0

    # ---- 穷举
    cand_p = work / "candidates.json"
    repos: dict[str, dict] = {}
    if args.resume and cand_p.exists():
        for r in json.loads(cand_p.read_text("utf-8")):
            repos[r["full_name"]] = r
        print(f"  [resume] 已有 {len(repos)} 个候选")

    state_p = work / "state.json"
    done: set[str] = set()
    if args.resume and state_p.exists():
        done = set(json.loads(state_p.read_text("utf-8")).get("done", []))
        print(f"  [resume] 已完成 {len(done)} 个查询")

    # 两个文件必须同时有效。state.json 在、candidates.json 不在（被删了、
    # 或者上次崩在两者之间），--resume 会认为所有查询都已完成于是全部跳过，
    # 结果是「0 个候选，0 次调用，正常退出」—— 静默的空结果比报错更危险。
    # 实测：删掉 candidates.json 后跑 expand --resume，得到 0 个候选。
    if done and not repos:
        print(f"  [!] state.json 说 {len(done)} 个查询已完成，"
              f"但 candidates.json 不存在或为空")
        print("      两者必须同时有效 —— 忽略 state.json，重跑全部查询")
        done = set()

    def save_cands() -> None:
        cand_p.write_text(
            json.dumps(sorted(repos.values(), key=lambda r: -r["stars"]),
                       ensure_ascii=False), "utf-8")

    def run_plan(pl: list[tuple[str, str, str]], label: str) -> int:
        added = 0
        for idx, (q, why, tier) in enumerate(pl, 1):
            if q in done:
                continue
            print(f"\n  [{label} {idx}/{len(pl)}] [{tier}] {why}", flush=True)
            # 辅助 topic 头部扫描只抓第一页：查询里已带 stars:>=200，
            # 结果集本来就是头部，分桶没意义
            cap = 100 if tier == "aux" else 1000
            items = search_exhaustive(q, star_floor=args.star_floor,
                                      verbose=True, cap=cap)
            new = 0
            for it in items:
                fn = it.get("full_name")
                if not fn:
                    continue
                r = parse_repo(it, why)
                if fn in repos:
                    repos[fn] = merge(repos[fn], r)
                else:
                    repos[fn] = r
                    new += 1
            added += new
            done.add(q)
            state_p.write_text(json.dumps({"done": sorted(done)}, ensure_ascii=False), "utf-8")
            # 候选也必须逐条落盘。踩过的坑：state 每条查询都写、candidates 只在
            # 整个 expand 结束时写，结果中途 kill 掉之后 resume —— state 说这条
            # 查询「已完成」于是跳过，而它抓到的仓库一个都没存下来。
            # 实测代价：看板领域 auxhead:project-management 抓到 1279 个仓库全丢，
            # vikunja(★6260) 就是这么消失的，而且 resume 永远补不回来。
            save_cands()
            print(f"      新增 {new}，累计 {len(repos)}")
        return added

    print(f"\n=== 2. 首轮穷举（{len(plan)} 条查询）===")
    run_plan(plan, "R1")

    # ---- topic 闭包
    done_topics = {t for q, _, tier in plan if tier == "core"
                   for t in [q.split("topic:")[1].split()[0]]} if plan else set()
    done_topics |= set(core)

    seed_names = {s["name"].lower() for s in dom.get("seeds", []) if s.get("name")}

    for rnd in range(1, args.closure_rounds + 1):
        cplan, picked = build_closure_plan(
            repos, done_topics, seed_names, set(core), args.lang,
            args.min_stars, args.closure_min_repos, args.closure_max_new,
            size_ceiling=args.closure_size_ceiling,
            min_affinity=args.closure_min_affinity)
        if not cplan:
            print(f"\n=== 闭包第 {rnd} 轮：无新 topic，收敛 ===")
            break
        print(f"\n=== 3.{rnd} topic 闭包（采纳 {len(cplan)} 个）===")
        run_plan(cplan, f"C{rnd}")
        done_topics |= set(picked)

    # ---- 相关性打分
    print("\n=== 3. 相关性判定 ===")
    # 所有由判据**推导出来**的标记，resume 时一律先摘掉再重判。
    # 踩过两次同一个坑：
    #   1) 只写 |= {"off-topic"} → 判据放宽了也平反不了（4097 一个数没变）
    #   2) 清除列表只列了 off-topic/ecosystem/jobs/adjacent，漏了 practice/tutorial/list
    #      → opf/openproject ★18k 的 practice 标记永远摘不掉，noise_vetoed 形同虚设
    # 所以直接按 NOISE_PATTERNS 的 tag 集合 + 三个代码标记来清，加新规则自动覆盖。
    _NOISE_TAGS = {tag for _, tag in NOISE_PATTERNS}
    _DERIVED = {"off-topic", "ecosystem"} | _NOISE_TAGS
    # 漏掉后半截会误杀：d2lang/d2 打的是 diagramming，不在最初 6 个核心 topic 里，
    # 于是 hits=1、purity=0.20 被判 off-topic —— 而它是标准的 diagram-as-code 工具。
    dom_set = {t.lower() for t in core} | {t.lower() for t in done_topics}
    aux_set = {t.lower() for t in aux}
    # 强辅助 topic = aux 去掉「任何领域都会打」的通用标签。
    # 只有强辅助命中才能当领域证据（见下面 off-topic 判定）。
    aux_set_strong = aux_set - GENERIC_TOPICS
    # 描述里出现这些词也算领域信号
    dom_words = dom_set | set(kws) | {
        "whiteboard", "diagram", "diagramming", "flowchart", "mindmap",
        "sketch", "drawing", "canvas", "excalidraw", "drawio", "mermaid",
        "plantuml", "graphviz", "uml", "erd", "bpmn", "c4-model",
        "白板", "画布", "图表", "流程图", "思维导图", "绘图", "手绘",
    }
    # 强领域词：**品类名**，出现在描述里基本就是这个领域。
    # 弱领域词（drawing/canvas/sketch/paint/绘图）是通用动词，任何图形库都会写，
    # 只能靠「出现在仓库名里」才采信 —— 否则 Skia/gofpdf/plotters 全算同类。
    #
    # 注意 dom_set 里本身就混着弱词（白板领域的核心 topic 就有 drawing / sketch），
    # 所以必须显式减掉 WEAK_DOM_WORDS，不能直接 `dom_set | kws`。
    dom_strong = (dom_set | {t.lower() for t in kws}) - WEAK_DOM_WORDS | {
        "whiteboard", "diagram", "diagramming", "flowchart", "mindmap",
        "excalidraw", "drawio", "mermaid", "plantuml", "graphviz",
        "bpmn", "c4-model", "erd",
        "白板", "画布", "流程图", "思维导图",
    }

    for r in repos.values():
        # off-topic 是打分阶段的产物，不是仓库的固有属性。resume 读进来的旧结果里
        # 带着上一轮的 off-topic，如果只做 |= 就只能加不能减，判据改宽松了也平反不了
        # （实测：改完判据重跑，结果一个数都没变）。所以先摘掉，再重新判。
        r["flags"] = [f for f in r.get("flags", []) if f not in _DERIVED]

        hits, purity = domain_purity(r, dom_set)
        aux_hits = len(aux_set & set(r["topics"]))
        # 强辅助命中：aux topic 去掉 GENERIC_TOPICS 之后还剩几个。
        # 这是「辅助 topic 头部扫描」捞回来的仓库的唯一证据来源 ——
        # go-vikunja/vikunja ★6260 只打 project-management/todo/self-hosted，
        # 一个核心 topic 都没有，全靠 strong_aux 才没被判 off-topic。
        strong_aux = len(aux_set_strong & set(r["topics"]))
        r["domain_hits"] = hits
        r["aux_hits"] = aux_hits
        r["purity"] = purity

        # 噪声形态也要重判 —— 这些规则是会随踩坑增补的（jobs/adjacent 就是后加的），
        # 而 resume 读进来的旧候选带着旧判据的结果，不重判就永远修不好。
        # 顺序很重要：必须先算出 hits，再让 hits 去否决噪声标记
        # （opf/openproject ★18k、hits=7 被 "practice" 一词误判成练习项目）。
        r["flags"] = sorted(set(r["flags"]) | set(noise_vetoed(
            noise_flags(r["full_name"], r["description"], r["topics"]), hits)))

        name_l = (r["full_name"].split("/")[-1] or "").lower()
        desc_l = (r["description"] or "").lower()
        blob = name_l + " " + desc_l

        # 领域词分**强弱两级**。这是实测撞出来的：
        # 白板池 11168 个「同类」里有 7540 个只有 word_hit 撑着，而且多数只是描述里
        # 出现了一个 drawing / canvas —— Skia(★11065,"2D graphic library for drawing Text")、
        # gofpdf(★4465,"PDF generator ... support for text, drawing")、
        # plotters(★4654,"rust drawing library for data plotting")、
        # nanovg(★5754,"2D vector drawing library on top of OpenGL") 全进来了。
        #
        # 根因：drawing / canvas / sketch / paint 是**通用动词/名词**，
        # 任何图形库的描述里都会有，不能作为「这个仓库是画板应用」的证据。
        # 而 whiteboard / diagram / flowchart / mindmap 是**品类名**，
        # 出现在描述里基本就是干这个的。
        #
        # 分两档后实测：白板 11168 → 6931（-38%），11 个标杆一个没丢；
        # 看板 3866 → 2956（-24%），9 个标杆一个没丢。
        word_name = any(w in name_l for w in dom_words)
        word_strong = any(w in desc_l for w in dom_strong)
        word_hit = word_name or word_strong

        # topic 命中用**递减收益**：第 1 个核心 topic 最能说明问题，第 4 个增量很小。
        # 线性叠加（hits * 4）会让打了 4 个 topic 的 ★3 空壳压过 ★91347 的 mermaid ——
        # 实测 clawnify/OpenWhiteboard(★3, hits=4) 排第 5，mermaid(★91347, hits=2) 排第 23。
        hit_score = min(hits, 2) * 4.0 + max(0, hits - 2) * 1.5
        aux_score = min(aux_hits, 2) * 1.0 + max(0, aux_hits - 2) * 0.4

        s = hit_score + aux_score
        for kw in kws[:8]:
            if kw in name_l:
                s += 2.0
            elif kw in desc_l:
                s += 1.0
        # star 是「这个项目有多少人真的在用」的唯一代理指标，权重不能低于 topic 命中
        s += math.log10(max(r["stars"], 1)) * 2.5
        s += purity * 3.0

        d = days_since(r["pushed_at"])
        if d is not None:
            if d <= 90:
                s += 2.0
            elif d <= 365:
                s += 1.2
            elif d <= 730:
                s += 0.4
            else:
                s -= 0.6
        if r["license"]:
            s += 0.3
        if r["archived"]:
            s *= 0.45
        if r["fork"]:
            s *= 0.35
        if r["stars"] < args.min_stars:
            s *= 0.1

        # 判定 off-topic：既没命中核心 topic，名字里也没有领域词，描述里也没有强领域词。
        # 之前用 hits<=1 and purity<0.35 会误杀成熟项目 —— purity 的分母是仓库自己的
        # topic 总数，打了 15 个 topic 的老项目只命中 1 个核心 topic 就只剩 0.07。
        #
        # 三级证据，任一成立即保留：
        #   1. hits >= 1                       —— 命中核心 topic
        #   2. word_name / word_strong         —— 名字或描述里有领域词（见 dom_strong）
        #   3. strong_aux >= 1                 —— 命中强辅助 topic（auxhead 捞回来的项目）
        #
        # 第 3 条是补召回漏洞的关键：vikunja 打的是 project-management，
        # 而 project-management 是「辅助」不是「核心」（全局 4 万+，不能穷举）。
        # 但 aux_hits 本身不能当证据 —— 它包含 sdk/markdown/canvas/collaboration
        # 这些通用标签，Qiskit(sdk)、GSAP(canvas)、planka(collaboration) 都是这么混进来的。
        # 所以用 aux_set_strong（已剔除 GENERIC_TOPICS）来数。
        if hits == 0 and not word_hit and strong_aux == 0:
            r["flags"] = sorted(set(r["flags"]) | {"off-topic"})
        else:
            # 生态件：是「基于某产品做的插件/封装/托管版」，不是「另一个同类项目」。
            eco = is_ecosystem_repo(r["full_name"], r["description"], seed_names)
            if eco:
                # 名字里带生态角色词（plugin/mcp/skill/extension...）是最硬的证据，
                # 不管多少星都算生态件 —— obsidian-excalidraw-plugin ★7921、
                # excalidraw-mcp ★5728、excalidraw-diagram-skill ★5397 都靠星标门槛躲过去了。
                name_hit = eco.startswith("生态角色:名字含")
                # 描述类证据（自称 X 的 SDK / X 的部署包）可能是高星项目的顺带提及，
                # 对高星项目不采信，避免误杀真正有独立身份的项目。
                if name_hit or r["stars"] < 2000:
                    r["flags"] = sorted(set(r["flags"]) | {"ecosystem"})

        if r["flags"]:
            s *= 0.12
        r["score"] = round(s, 3)

    out = sorted(repos.values(), key=lambda x: -x["score"])
    cand_p.write_text(json.dumps(out, ensure_ascii=False), "utf-8")

    kept = [r for r in out if not r["flags"]]
    print(f"  候选 {len(out)} → 同类 {len(kept)}（排除 {len(out)-len(kept)}）")
    print(f"  调用 {_call_count} 次，限速重试 {_rate_hits} 次")
    print(f"  -> {cand_p}")
    return 0


# ---------------------------------------------------------------- facet

def cmd_facet(args) -> int:
    work = Path(args.work)
    cands = json.loads((work / "candidates.json").read_text("utf-8"))
    kept = [c for c in cands if not c["flags"]]
    kept.sort(key=lambda x: -x["score"])
    if not kept:
        print("[err] 没有同类项目")
        return 1

    L: list[str] = []
    L.append(f"# 同类项目聚类 · {len(kept)} 个\n")

    lang = Counter(c["language"] or "未标注" for c in kept)
    L.append("## 主语言分布\n")
    L.append("| 语言 | 数量 | 占比 | 代表 |")
    L.append("|---|---|---|---|")
    for l, n in lang.most_common(12):
        rep = next((c["full_name"] for c in kept if (c["language"] or "未标注") == l), "")
        L.append(f"| {l} | {n} | {n/len(kept)*100:.0f}% | {rep} |")

    tc = Counter()
    for c in kept:
        for t in c["topics"]:
            if t in GENERIC_TOPICS:
                continue
            # 生态角色词（-plugin / -skill / -template / -mcp ...）不是领域共识，
            # 是「这个领域被谁寄生」的证据。混进频次表会让读者误以为
            # sketch-plugin(209) / agent-skills(83) 是同类项目的共同标签。
            if ECOSYSTEM_ROLE.search(t):
                continue
            tc[t] += 1
    L.append("\n## 领域 topics 频次（前 30）\n")
    L.append("| topic | 仓库数 | 占比 |")
    L.append("|---|---|---|")
    for t, n in tc.most_common(30):
        L.append(f"| `{t}` | {n} | {n/len(kept)*100:.0f}% |")

    buckets = {"90 天内": 0, "1 年内": 0, "2 年内": 0, "更久": 0, "未知": 0}
    for c in kept:
        d = days_since(c["pushed_at"])
        if d is None:
            buckets["未知"] += 1
        elif d <= 90:
            buckets["90 天内"] += 1
        elif d <= 365:
            buckets["1 年内"] += 1
        elif d <= 730:
            buckets["2 年内"] += 1
        else:
            buckets["更久"] += 1
    L.append("\n## 活跃度\n")
    L.append("| 最近提交 | 数量 | 占比 |")
    L.append("|---|---|---|")
    for k, v in buckets.items():
        L.append(f"| {k} | {v} | {v/len(kept)*100:.0f}% |")

    L.append("\n## 规模分布（star）\n")
    L.append("| 区间 | 数量 |")
    L.append("|---|---|")
    for lo, hi in [(0, 10), (10, 50), (50, 200), (200, 1000), (1000, 5000),
                   (5000, 20000), (20000, None)]:
        n = sum(1 for c in kept if c["stars"] >= lo and (hi is None or c["stars"] < hi))
        label = f"{lo}–{hi}" if hi else f"≥{lo}"
        L.append(f"| {label} | {n} |")

    lic = Counter(c["license"] or "无/未标注" for c in kept)
    L.append("\n## 许可证\n")
    L.append("| 许可证 | 数量 |")
    L.append("|---|---|")
    for l, n in lic.most_common(10):
        L.append(f"| {l} | {n} |")

    dropped = [c for c in cands if c["flags"]]
    if dropped:
        L.append(f"\n## 已排除（{len(dropped)} 个）\n")
        by_flag = Counter(f for c in dropped for f in c["flags"])
        L.append("| 原因 | 数量 |")
        L.append("|---|---|")
        for f, n in by_flag.most_common():
            L.append(f"| {f} | {n} |")
        L.append("")
        for c in dropped[:50]:
            L.append(f"- `{c['full_name']}` — {','.join(c['flags'])} — {(c['description'] or '')[:70]}")

    (work / "facets.md").write_text("\n".join(L), "utf-8")
    print(f"-> {work / 'facets.md'}")
    print(f"   {len(kept)} 个同类项目")
    return 0


# ---------------------------------------------------------------- profile

def get_tree(full: str, branch: str) -> list[dict]:
    d = _json(f"{API}/repos/{full}/git/trees/{branch}?recursive=1")
    if not isinstance(d, dict):
        return []
    return d.get("tree") or []


def get_readme(full: str) -> str:
    st, body = _req(f"{API}/repos/{full}/readme", accept="application/vnd.github.raw")
    if st != 200:
        return ""
    return body.decode("utf-8", "replace")


def parse_manifest(path: str, text: str) -> set[str]:
    deps: set[str] = set()
    low = path.lower()
    try:
        if low.endswith("package.json"):
            d = json.loads(text)
            for k in ("dependencies", "devDependencies", "peerDependencies"):
                deps |= set((d.get(k) or {}).keys())
        elif low.endswith("requirements.txt"):
            for ln in text.splitlines():
                ln = ln.split("#")[0].strip()
                m = re.match(r"^([A-Za-z0-9_.\-]+)", ln)
                if m:
                    deps.add(m.group(1).lower())
        elif low.endswith("pyproject.toml"):
            for m in re.finditer(r'["\']([A-Za-z0-9_.\-]+)\s*(?:[<>=!~\[;]|["\'])', text):
                deps.add(m.group(1).lower())
            for m in re.finditer(r"^\s*([A-Za-z0-9_.\-]+)\s*=\s*[\"']?[\^~]?[0-9]", text, re.M):
                deps.add(m.group(1).lower())
        elif low.endswith("go.mod"):
            for m in re.finditer(r"^\s+([a-z0-9.\-]+\.[a-z]{2,}/[^\s]+)\s", text, re.M):
                deps.add(m.group(1).split("/")[-1].lower())
        elif low.endswith("cargo.toml"):
            sec = False
            for ln in text.splitlines():
                s = ln.strip()
                if s.startswith("["):
                    sec = "dependencies" in s
                elif sec and "=" in s:
                    deps.add(s.split("=")[0].strip().lower())
        elif low.endswith("composer.json"):
            d = json.loads(text)
            for k in ("require", "require-dev"):
                deps |= set((d.get(k) or {}).keys())
        elif low.endswith("pubspec.yaml"):
            sec = False
            for ln in text.splitlines():
                if ln.strip() == "dependencies:":
                    sec = True
                    continue
                if sec and ln and not ln.startswith(" "):
                    sec = False
                if sec and ":" in ln:
                    deps.add(ln.split(":")[0].strip().lower())
        elif low.endswith("gemfile"):
            for m in re.finditer(r"""^\s*gem\s+['"]([^'"]+)['"]""", text, re.M):
                deps.add(m.group(1).lower())
    except Exception:
        pass
    return {d for d in deps if d}


def cmd_profile(args) -> int:
    work = Path(args.work)
    cands = json.loads((work / "candidates.json").read_text("utf-8"))
    kept = [c for c in cands if not c["flags"]]
    kept.sort(key=lambda x: -x["score"])
    targets = kept[: args.top]
    print(f"=== 指纹提取：{len(targets)} 个仓库 ===")

    out: list[dict] = []
    for i, c in enumerate(targets, 1):
        full = c["full_name"]
        print(f"  [{i}/{len(targets)}] {full}", flush=True)
        tree = get_tree(full, c["default_branch"])
        paths = [t["path"] for t in tree if t.get("type") == "blob"]
        dirs = [t["path"] for t in tree if t.get("type") == "tree"]

        ext_c: Counter = Counter()
        for p in paths:
            e = os.path.splitext(p)[1].lower()
            if e in CODE_EXT:
                ext_c[CODE_EXT[e]] += 1

        feats = []
        if any(d.startswith(".github/workflows") for d in dirs):
            feats.append("CI")
        if any(("test" in d.lower() or "spec" in d.lower()) and d.count("/") <= 2 for d in dirs):
            feats.append("tests")
        if "Dockerfile" in paths or "docker-compose.yml" in paths or "compose.yaml" in paths:
            feats.append("docker")
        if any(d in ("docs", "documentation", "doc") for d in dirs):
            feats.append("docs")
        if any(d in ("i18n", "locales", "locale", "lang") for d in dirs):
            feats.append("i18n")
        if any(p.lower().endswith((".d.ts",)) for p in paths[:5000]):
            feats.append("TS types")
        if any(d.startswith("packages/") for d in dirs) or "pnpm-workspace.yaml" in paths:
            feats.append("monorepo")

        deps: set[str] = set()
        manifest_hits = [p for p in paths
                         if os.path.basename(p).lower() in MANIFEST_BASENAMES
                         and p.count("/") <= args.manifest_depth]
        for mp in manifest_hits[: args.max_manifests]:
            txt = _text(f"{RAW}/{full}/{c['default_branch']}/{mp}")
            if txt:
                deps |= parse_manifest(mp, txt)

        fw = sorted({FRAMEWORK_TAGS[d] for d in deps if d in FRAMEWORK_TAGS})

        readme = get_readme(full)[:2000] if args.readme else ""

        out.append({
            "full_name": full,
            "stars": c["stars"],
            "score": c["score"],
            "purity": c.get("purity"),
            "domain_hits": c.get("domain_hits"),
            "language": c["language"],
            "license": c["license"],
            "pushed_at": c["pushed_at"],
            "files": len(paths),
            "loc_lang": dict(ext_c.most_common(6)),
            "deps_n": len(deps),
            "deps": sorted(deps)[:120],
            "frameworks": fw,
            "features": sorted(set(feats)),
            "manifests": manifest_hits[: args.max_manifests],
            "readme_head": readme,
            "topics": c["topics"],
            "description": c["description"],
        })

    (work / "profiles.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    print(f"-> {work / 'profiles.json'}")
    return 0


# ---------------------------------------------------------------- export

def cmd_export(args) -> int:
    work = Path(args.work)
    cands = json.loads((work / "candidates.json").read_text("utf-8"))
    kept = [c for c in cands if not c["flags"]]
    kept.sort(key=lambda x: -x["score"])
    prof_p = work / "profiles.json"
    profiles = json.loads(prof_p.read_text("utf-8")) if prof_p.exists() else []
    pmap = {p["full_name"]: p for p in profiles}

    # 领域词汇从 domain.json 读 —— cmd_export 是独立子命令，拿不到 cmd_expand 的局部变量
    dom_p = work / "domain.json"
    dom = json.loads(dom_p.read_text("utf-8")) if dom_p.exists() else {}
    core = dom.get("topics_core") or []
    kws = dom.get("keywords") or []

    L: list[str] = []
    total = len(kept)
    L.append("# 同类开源项目全景\n")
    L.append(f"- 去噪后同类项目：**{total}** 个")
    L.append(f"- 排除噪声：{len(cands) - total} 个")
    if profiles:
        L.append(f"- 已提取技术指纹：{len(profiles)} 个")
    L.append("")

    if profiles:
        fwc = Counter()
        for p in profiles:
            for f in p["frameworks"]:
                fwc[f] += 1
        if fwc:
            L.append("## 技术栈共识\n")
            L.append("| 框架/库 | 项目数 | 占比 |")
            L.append("|---|---|---|")
            for f, n in fwc.most_common(25):
                L.append(f"| {f} | {n} | {n/len(profiles)*100:.0f}% |")
            L.append("\n> 占比高 = 领域事实标准；只有 1–2 个用 = 差异化选择。\n")

        featc = Counter()
        for p in profiles:
            for f in p["features"]:
                featc[f] += 1
        if featc:
            L.append("## 工程完备度\n")
            L.append("| 特征 | 有 | 占比 |")
            L.append("|---|---|---|")
            for f, n in featc.most_common():
                L.append(f"| {f} | {n} | {n/len(profiles)*100:.0f}% |")
            L.append("")

        # 主语言共识
        ll = Counter()
        for p in profiles:
            if p["loc_lang"]:
                top = max(p["loc_lang"].items(), key=lambda x: x[1])
                ll[top[0]] += 1
        if ll:
            L.append("## 主力实现语言（按文件数）\n")
            L.append("| 语言 | 项目数 |")
            L.append("|---|---|")
            for l, n in ll.most_common(10):
                L.append(f"| {l} | {n} |")
            L.append("")

    def _fresh(c, days):
        """最近 days 天内有提交。注意不能用 `days_since(...) or 9999` ——
        今天刚推送的仓库 days_since 返回 0，而 `0 or 9999` 是 9999，
        会把最活跃的项目全部判成「一年没更新」。"""
        d = days_since(c["pushed_at"])
        return d is not None and d <= days

    tiers = [
        ("A 级 · 可直接参考/复用",
         lambda c: c["stars"] >= 1000 and _fresh(c, 365)),
        ("B 级 · 有参考价值", lambda c: c["stars"] >= 200),
        ("C 级 · 小众但有独特点", lambda c: c["stars"] >= 20),
        ("D 级 · 长尾", lambda c: True),
    ]
    used: set[str] = set()
    for title, pred in tiers:
        group = [c for c in kept if c["full_name"] not in used and pred(c)]
        if not group:
            continue
        for c in group:
            used.add(c["full_name"])
        L.append(f"\n## {title}（{len(group)}）\n")
        L.append("| 项目 | ★ | 语言 | 最近提交 | 许可证 | 说明 |")
        L.append("|---|---|---|---|---|---|")
        for c in group[: args.per_tier]:
            d = days_since(c["pushed_at"])
            if d is None:
                dtxt = "-"
            elif d < 365:
                dtxt = f"{d} 天前"
            else:
                dtxt = f"{d//365} 年前"
            desc = (c["description"] or "").replace("|", "\\|")[:90]
            L.append(f"| [{c['full_name']}]({c['html_url']}) | {fmt_int(c['stars'])} | "
                     f"{c['language'] or '-'} | {dtxt} | {c['license'] or '-'} | {desc} |")
        if len(group) > args.per_tier:
            L.append(f"\n> 另有 {len(group) - args.per_tier} 个同档项目，见 survey.csv")

    # 空白信号：只在**领域相关**的 topic 里找单点实现。
    # 之前不过滤，结果 7518 条里绝大多数是技术栈标签 —— `gocui`、`rust-language`、
    # `autonomous-driving`、`es6-modules`、`carla` 这种，跟「这个领域还有哪些空白」无关。
    #
    # 判据分两步，缺一不可：
    #   a) 打这个 topic 的仓库必须领域相关（domain_hits 或 aux_hits >= 1）
    #   b) **topic 本身要和领域词汇有共同词根** —— 这一步才是关键。
    #      只做 (a) 不够：kosuke55/drawtonomy 命中了 drawing（领域相关），
    #      但它另外打的 carla/autoware/lanelet2 全是自动驾驶标签，跟白板无关。
    #      词根匹配把 `editing-diagrams`（含 diagrams）留下，把 `carla` 挡掉。
    tc = Counter()
    for c in kept:
        for t in c["topics"]:
            if t not in GENERIC_TOPICS:
                tc[t] += 1
    rare = [t for t, n in tc.items() if n == 1]
    if rare:
        # 领域词汇空间：核心 topic + 关键词 + 它们的分词片段
        dom_vocab: set[str] = set()
        for src in list(core) + list(kws):
            dom_vocab.add(src.lower())
            for part in re.split(r"[-_.\s]+", src.lower()):
                if len(part) >= 4 and part not in STOPWORDS:
                    dom_vocab.add(part)

        def _domainish(t: str) -> bool:
            parts = [p for p in re.split(r"[-_.\s]+", t.lower()) if len(p) >= 4]
            return any(p in dom_vocab for p in parts) or t.lower() in dom_vocab

        scored_rare = []
        for t in rare:
            if not _domainish(t):
                continue
            c = next(x for x in kept if t in x["topics"])
            if c.get("domain_hits", 0) >= 1 or c.get("aux_hits", 0) >= 1:
                scored_rare.append((c["score"], t, c))
        scored_rare.sort(key=lambda x: -x[0])
        if scored_rare:
            L.append(f"\n## 空白信号：领域内只有 1 个项目打的 topic（{len(scored_rare)}）\n")
            L.append("> 单点实现 = 没人卷，或者伪需求。看 star 和最近提交判断。\n")
            for _, t, c in scored_rare[:25]:
                L.append(f"- `{t}` — {c['full_name']} ({fmt_int(c['stars'])}★)")

    (work / "survey.md").write_text("\n".join(L), "utf-8")

    with open(work / "survey.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["full_name", "stars", "forks", "language", "license",
                    "pushed_at", "score", "domain_hits", "purity",
                    "url", "description", "frameworks"])
        for c in kept:
            p = pmap.get(c["full_name"], {})
            w.writerow([c["full_name"], c["stars"], c["forks"], c["language"],
                        c["license"], c["pushed_at"], c["score"],
                        c.get("domain_hits", ""), c.get("purity", ""),
                        c["html_url"], c["description"],
                        ";".join(p.get("frameworks", []))])

    print(f"-> {work / 'survey.md'}")
    print(f"-> {work / 'survey.csv'}")
    print(f"   {total} 个同类项目，{len(profiles)} 个已指纹")
    return 0


# ---------------------------------------------------------------- all

def cmd_all(args) -> int:
    """一条龙。--resume 时跳过学习阶段，直接复用 domain.json。

    踩过的坑：原来这里无条件 `args.resume = False`，于是
    `all --work W --resume` 会重新跑学习阶段 —— 而学习阶段要靠 --seed/--query，
    `all` 这轮没给（上一次 expand 已经给过了），结果「没学到任何核心 topic」直接失败。
    resume 的语义就是「别重做已完成的事」，domain.json 在就不该再学一遍。
    """
    reuse = args.resume and (Path(args.work) / "domain.json").exists()
    if reuse:
        print("########## 1/4 expand（resume，复用 domain.json）##########")
    else:
        args.resume = False
        print("########## 1/4 expand ##########")
    if cmd_expand(args) != 0:
        return 1
    print("\n########## 2/4 facet ##########")
    cmd_facet(args)
    print("\n########## 3/4 profile ##########")
    cmd_profile(args)
    print("\n########## 4/4 export ##########")
    cmd_export(args)
    return 0


# ---------------------------------------------------------------- main

def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    p = argparse.ArgumentParser(prog="find.py", description="穷举同类开源项目")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("probe", help="探测通路与配额")
    sp.set_defaults(func=cmd_probe)

    def add_common(x):
        x.add_argument("--work", required=True, help="工作目录")
        x.add_argument("--top", type=int, default=200, help="参与指纹提取的仓库数")
        x.add_argument("--per-tier", type=int, default=40, help="每档展示多少")
        x.add_argument("--aux-star-floor", type=int, default=200,
                       help="辅助 topic 头部扫描的星标下限（补召回漏洞，默认 200）")
        x.add_argument("--lang", default="", help="限定语言，如 typescript")
        x.add_argument("--min-stars", type=int, default=0)
        x.add_argument("--star-floor", type=int, default=3,
                       help="穷举时的星标下限，低于此值不收（默认 3，挡掉空壳仓库）")
        x.add_argument("--closure-rounds", type=int, default=2,
                       help="topic 闭包轮数：从已抓仓库挖新 topic 再穷举（0=关闭）")
        x.add_argument("--closure-min-repos", type=int, default=8,
                       help="一个 topic 要在多少个已抓仓库里出现才值得穷举")
        x.add_argument("--closure-max-new", type=int, default=8,
                       help="每轮闭包最多新增几个 topic")
        x.add_argument("--closure-size-ceiling", type=int, default=4000,
                       help="topic 全局总量超过此值就不穷举（过宽会污染）")
        x.add_argument("--closure-min-affinity", type=float, default=0.25,
                       help="抽样仓库里带核心 topic 的比例下限，低于此值视为别的圈子")
        x.add_argument("--max-topics", type=int, default=6, help="核心 topic 上限")
        x.add_argument("--topic-core-max", type=int, default=4000,
                       help="topic 总量≤此值才算核心（可穷举）")
        x.add_argument("--topic-aux-max", type=int, default=60000,
                       help="topic 总量≤此值算辅助（只做交叉）")
        x.add_argument("--no-probe", action="store_true", help="跳过 topic 宽窄探测")
        x.add_argument("--seed", action="append", help="种子仓库 owner/repo，可多次")
        x.add_argument("--query", action="append", help="关键词查询，可多次")
        x.add_argument("--topic", action="append", help="强制指定 topic，可多次")
        x.add_argument("--dry-run", action="store_true", help="只看查询计划")
        x.add_argument("--resume", action="store_true", help="断点续跑")
        x.add_argument("--readme", action="store_true", default=True)
        x.add_argument("--manifest-depth", type=int, default=2,
                       help="manifest 最多在几层目录内")
        x.add_argument("--max-manifests", type=int, default=4)

    for name, fn, hlp in [
        ("expand", cmd_expand, "穷举同类项目"),
        ("facet", cmd_facet, "聚类"),
        ("profile", cmd_profile, "技术指纹"),
        ("export", cmd_export, "全景报告"),
        ("all", cmd_all, "一条龙"),
    ]:
        s = sub.add_parser(name, help=hlp)
        add_common(s)
        s.set_defaults(func=fn)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
