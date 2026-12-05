# -*- coding: utf-8 -*-
"""用真实领域做召回率基准：检查一批「人尽皆知的同类项目」能否被抓到。

这是给 find.py 做回归测试用的。每次改判据都跑一遍，防止修好一个漏掉十个。

用法：
    python scripts/bench.py --list                 列出所有内置领域
    python scripts/bench.py --work OUT --domain kanban
    python scripts/bench.py --work OUT --domain whiteboard
    python scripts/bench.py --work OUT             自动推断领域（读 domain.json）

输出区分两种失败：
    MISS —— 抓取阶段就没捞到（查查询覆盖 / 辅助 topic）
    FILT —— 抓到了但被判定阶段误杀（查判据）
"""
import argparse
import io
import json
import os
import sys

# 每个领域：种子 + 查询 + 一批「该领域里没人会漏」的项目全名
BENCH = {
    "kanban": {
        "seeds": ["wekan/wekan", "kanboard/kanboard"],
        "queries": ["kanban", "看板"],
        "must_have": [
            "go-vikunja/vikunja",
            "mattermost-community/focalboard",
            "makeplane/plane",
            "wekan/wekan",
            "kanboard/kanboard",
            "Leantime/leantime",
            "plankanban/planka",
            "opf/openproject",
            "taigaio/taiga",
            "hcengineering/platform",
        ],
        # 已知无法靠判据解决的召回缺口，不计入分母
        "known_unreachable": {
            "taigaio/taiga": "topics 为空、描述无领域词，GitHub search 索引不到",
        },
    },
    "whiteboard": {
        "seeds": ["excalidraw/excalidraw", "tldraw/tldraw"],
        "queries": ["whiteboard", "白板", "canvas drawing"],
        "must_have": [
            "excalidraw/excalidraw",
            "tldraw/tldraw",
            "plait-board/drawnix",
            "dgmjs/dgmjs",
            "mermaid-js/mermaid",
            "jgraph/drawio",
            "d2lang/d2",
            "penrose/penrose",
            "xyflow/xyflow",
            "mingrammer/diagrams",
            "flxzt/rnote",
        ],
        "known_unreachable": {},
    },
}


def infer_domain(work):
    """从 domain.json 里读种子/查询，猜是哪个内置领域。"""
    p = os.path.join(work, "domain.json")
    if not os.path.exists(p):
        return None
    try:
        d = json.load(io.open(p, encoding="utf-8"))
    except Exception:
        return None
    # seeds 存的是完整仓库对象，keywords 是字符串
    seeds = {(s.get("full_name") if isinstance(s, dict) else s or "").lower()
             for s in d.get("seeds", [])}
    kws = {str(k).lower() for k in d.get("keywords", [])}
    best, score = None, -1
    for name, cfg in BENCH.items():
        s = len(seeds & {x.lower() for x in cfg["seeds"]})
        s += len(kws & {x.lower() for x in cfg["queries"]})
        if s > score:
            best, score = name, s
    return best if score > 0 else None


def check(work, domain, verbose=True):
    cfg = BENCH[domain]
    path = os.path.join(work, "candidates.json")
    if not os.path.exists(path):
        print(f"找不到 {path}")
        print("先跑：python scripts/find.py all --work " + work + " ...")
        return 1

    data = json.load(io.open(path, encoding="utf-8"))
    pool = {r["full_name"]: r for r in data}
    kept = {k: v for k, v in pool.items() if not v["flags"]}
    must = cfg["must_have"]
    unreachable = cfg.get("known_unreachable", {})

    print(f"\n{'=' * 62}")
    print(f"{domain}  候选 {len(pool)}  同类 {len(kept)}")
    print(f"{'=' * 62}")

    ok, miss_pool, miss_kept = [], [], []
    for m in must:
        if m not in pool:
            miss_pool.append(m)
        elif m not in kept:
            miss_kept.append((m, pool[m]["flags"]))
        else:
            ok.append(m)

    if verbose:
        for m in ok:
            r = pool[m]
            print(f"  OK    {m:<40} ★{r['stars']:<7} h={r['domain_hits']}")
        for m, fl in miss_kept:
            print(f"  FILT  {m:<40} 被过滤 {fl}")
        for m in miss_pool:
            note = f"  ({unreachable[m]})" if m in unreachable else ""
            print(f"  MISS  {m:<40} 根本没抓到{note}")

    # 已知不可达的仍计入分母（诚实反映真实召回），只是额外标注
    tot = len(must)
    hit = ok
    rate = len(hit) / tot * 100 if tot else 0.0
    gap = [m for m in must if m in unreachable and m not in ok]

    print(f"\n  召回率 {len(hit)}/{tot} = {rate:.0f}%")
    if gap:
        print(f"  （其中 {len(gap)} 个是已知缺口，靠改判据解决不了：")
        for m in gap:
            print(f"     {m} —— {unreachable[m]}")
        print(f"   扣除已知缺口后 {len(hit)}/{tot - len(gap)}）")
    if miss_pool:
        unknown = [m for m in miss_pool if m not in unreachable]
        if unknown:
            print(f"  -> 抓取阶段漏 {len(unknown)} 个（查查询覆盖 / 辅助 topic）")
    if miss_kept:
        print(f"  -> 判定阶段误杀 {len(miss_kept)} 个（查判据）")

    return 0 if rate == 100.0 else 2


def main():
    ap = argparse.ArgumentParser(description="repo-finder 召回率基准")
    ap.add_argument("--work", help="find.py 的工作目录（含 candidates.json）")
    ap.add_argument("--domain", help="内置领域名，省略则从 domain.json 推断")
    ap.add_argument("--list", action="store_true", help="列出所有内置领域")
    ap.add_argument("--quiet", action="store_true", help="只输出汇总")
    a = ap.parse_args()

    if a.list:
        for name, cfg in BENCH.items():
            print(f"{name:<14} {len(cfg['must_have'])} 个标杆  seeds={cfg['seeds']}")
        return 0

    if not a.work:
        ap.print_help()
        print("\n提示：先跑 python scripts/find.py all --work OUT ...，再回来跑本脚本")
        return 1

    domain = a.domain or infer_domain(a.work)
    if not domain:
        print(f"无法从 {a.work}/domain.json 推断领域，请用 --domain 指定")
        print("可用：" + ", ".join(BENCH))
        return 1
    if domain not in BENCH:
        print(f"未知领域 {domain}，可用：" + ", ".join(BENCH))
        return 1

    return check(a.work, domain, verbose=not a.quiet)


if __name__ == "__main__":
    sys.exit(main())
