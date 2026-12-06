---
name: repo-finder
description: 穷举一个领域的所有同类开源项目——给定一个项目名、一句话描述或几个关键词，自动把 GitHub 上「同类」的仓库全找出来，再按技术栈共识、活跃度、工程完备度给出全景。Use when the user says 找同类项目 / 这个领域还有谁 / 有没有类似的开源项目 / 竞品都有哪些 / 帮我把这个品类的项目都列出来 / 我想做 X 先看看别人怎么做的 / 同类开源项目有哪些 / find similar repos / survey this category / who else built this. 与 repo-harvest 分工：repo-harvest 是「已知一批仓库，哪个最值得抄」（深度），repo-finder 是「同类集合本身怎么找全」（广度）。做新项目前的竞品调研、技术选型、判断某个想法有没有人做过，都走这个。
---

# Repo Finder

给定一个领域，把 GitHub 上所有同类项目**找全**，然后回答三个问题：

1. 这个领域到底有多少个同类项目？（不是搜索第一页，是全量）
2. 大家都在用什么技术栈？哪些是事实标准，哪些是差异化？
3. 哪些项目值得先打开看？

产出四个文件：

| 文件 | 内容 | 回答什么 |
|---|---|---|
| `candidates.json` | 全部候选 + 相关性打分 + 噪声标记 | 原始数据 |
| `facets.md` | 语言/topic/活跃度/规模/许可证分布 | 这个领域长什么样 |
| `profiles.json` | 头部仓库的技术指纹（框架、依赖、工程特征） | 大家怎么实现的 |
| `survey.md` + `survey.csv` | 分级榜单 + 技术栈共识 + 空白信号 | 该看谁 |

## 与 repo-harvest 的分工

这两个 skill 是流水线的上下游，**别用错**：

```
repo-finder  →  candidates.json（同类全集）
                     ↓ 挑出值得深挖的
repo-harvest →  dl/ → scan.json → rank.md → gaps.md → best.md（谁最值得抄）
```

- `repo-harvest`：已有仓库清单 → 下载 → 扫代码 → 按「可偷工程价值」排名。**深度**。
- `repo-finder`：还不知道有哪些仓库 → 穷举 → 聚类 → 指纹。**广度**。

用户说「找同类项目 / 还有谁做过 / 竞品调研」→ 走 finder。
用户说「把这些下下来 / 哪个最好 / 扒代码」→ 走 harvest。

## 环境事实（别重新踩）

**本机 GitHub 通路**（2026-12 实测，与 repo-harvest 的旧记录不同）：

| 通路 | 状态 | 配额 |
|---|---|---|
| `https://gh-proxy.com/` 前缀 | ✅ 主力 | core 5000/h，search 30/min |
| `https://hk.gh-proxy.com/` 前缀 | ❌ **DNS 已失效** | — |
| 直连 `api.github.com` | ✅ 可用 | core 60/h，search 10/min |
| `raw.githubusercontent.com` | ✅ 直连可用 | — |
| `codeload.github.com` | ✅ 直连可用 | — |

脚本按 `gh-proxy → hk.gh-proxy → 直连` 顺序自动降级，遇到 403/429 会读
`Retry-After` 或等 45s 后重试，并自动切换到下一个通路。

**其他数据源**（已验证可用，但本 skill 默认不用）：
gitlab API、huggingface API、npm registry、pypi、hn.algolia。
已失效：grep.app(429)、libraries.io(401)、sourcegraph(403)、codeberg(429)、ghfast.top(403)。

**PowerShell 坑**：定义测试函数别用单字母名（`R` 是 `Invoke-History` 的别名，
会报「找不到接受实际参数…的位置形式参数」）。

## 发布到 GitHub：直接跑 `publish`，别问用户要授权

> **2026-12-06 更新**：这台机器上的认证问题已经彻底修好了。
> 下面的旧记录（keyring 失效、必须浏览器建 PAT）**已过时**，保留只作历史参考。

### 现在的做法，就两条命令

```bash
publish "改了什么"      # 提交 + 推送，一条搞定
ghx repo create ...     # 需要调 GitHub API 时用它，不要用 gh
```

`publish` = `git add -A` + `git commit -m` + `git push`，自动判断有无改动、
有无未推送的提交。全局命令，任意目录可用。

`ghx` = 带 token 的 `gh`。`gh` 自己的 keyring token 是失效的，
但 git 凭据管理器里有好的，`ghx` 自动把它塞进 `GH_TOKEN` 再调 `gh`。
**参数和 `gh` 完全一样。**

### agent 遇到 GitHub 授权时的决策树

**别弹框问用户。** 按顺序试，第一个成功的就用：

```
需要 GitHub 授权
  │
  ├─ 0. 不知道哪条坏了？        → ghx doctor（或 totp auth）一次看全部
  ├─ 1. 只是 push/pull？        → publish "说明"  或直接 git push
  │                               （报 Could not connect / Recv failure 时
  │                                publish 会自动起 ghpin 代理重试，别管）
  ├─ 2. 要用 gh CLI？           → ghx <gh 的参数>
  ├─ 3. 网页要过 sudo / 2FA？   → totp --json 取码 → 填 #app_totp → 点 Verify
  ├─ 4. 要 clone 私有仓库？     → ghx repo clone owner/repo
  │                               （别修 SSH：22 端口 host key 被劫持、443 公钥未注册）
  └─ 5. 以上都不行才问用户
```

### 三个全局命令都在 PATH 里

| 命令 | 干什么 | 位置 |
|---|---|---|
| `publish "msg"` | 提交并推送当前仓库 | `scripts/publish.py`（totp-codegen 仓库） |
| `ghx` | 带 token 的 gh + `doctor` / `whoami` 诊断 | `scripts/ghx.py`（totp-codegen 仓库） |
| `totp` | 算 6 位 2FA 码 + `auth` 诊断 | `scripts/totp.py`（totp-codegen 仓库） |

完整的通路表、失效矩阵、token 过期重建流程在
`totp-codegen` skill 的 [`docs/github-auth.md`](../totp-codegen/docs/github-auth.md)，
决策树的详细版在该 skill 的 `SKILL.md`。

### 仍然不要做的事

- **不要修 SSH**：22 端口被中间设备劫持（host key 不符 + `unsupported KEX method`），
  改配置无效；443 端口通但公钥未注册。有 `publish` 就不需要 SSH。
- **不要 `gh auth login`**：只等 10 分钟，等指纹必超时，
  超时后的报错 `read tcp ...: wsarecv: connection attempt failed`
  **伪装成网络问题**，容易误判。
- **不要 `gh auth login --with-token`**：当前 token 缺 `read:org` scope，
  会报 `error validating token: missing required scope 'read:org'`。
  走 `ghx`（GH_TOKEN 环境变量）不受这个限制。
- **不要在 PowerShell 里直接传多行 Markdown 参数**：
  报 `字符串缺少终止符` / `TerminatorExpectedAtEndOfString`。
  先 `write` 到 `.md` 文件，再用 `--notes-file`。

### 历史记录（已过时，仅供对照）

2026-12-05 时的状态：`gh` keyring token 失效、SSH 两条路都死、
唯一可靠的是浏览器登录态 → 走浏览器建 PAT。

当时的三个坑仍有参考价值：

1. 设备码输入框是 **9 格**，第 5 格是 `-` 分隔符，
   用 JS 逐格赋值会错位 → 必须用真实键盘输入
2. 提交按钮是 `<input type=submit>`，`role:button[name='commit']` 匹配不到
3. sudo 模式验证先试本机 TOTP（现在是 `totp --json`），
   不用问用户（Passkey 弹的是 Windows 安全中心系统窗口，`ego_*` 工具够不到）

完整的历史排查过程见
[`references/publish-to-github.md`](references/publish-to-github.md)。

## Workflow

```bash
# 0. 探路（首次运行 / 怀疑配额时）
python scripts/find.py probe

# 1. 先看查询计划（强烈建议，30 秒省 20 分钟）
python scripts/find.py expand --work W \
    --seed excalidraw/excalidraw --seed tldraw/tldraw \
    --query whiteboard --query 白板 \
    --dry-run

# 2. 一条龙
python scripts/find.py all --work W \
    --seed excalidraw/excalidraw \
    --query whiteboard --query 白板 \
    --top 30 --per-tier 15
```

`--seed` 和 `--query` 至少给一个，**两个都给最好**：
seed 提供精确的 topics（这个领域的真实标签），query 提供召回广度（中文/近义词）。
只给 query 会漏掉「名字里没这个词但就是这个领域」的项目。

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--seed` | — | 种子仓库 `owner/repo`，可多次。**最关键的输入** |
| `--query` | — | 关键词，可多次。支持中文（自动走 SYNONYMS 扩展） |
| `--topic` | — | 强制指定 topic，跳过学习阶段 |
| `--top` | 200 | 参与技术指纹提取的仓库数（每个 3~4 次 API 调用） |
| `--per-tier` | 40 | 榜单每档展示多少 |
| `--star-floor` | 3 | 穷举时的星标下限 |
| `--aux-star-floor` | 200 | 辅助 topic 头部扫描的星标下限（见设计 2b） |
| `--min-stars` | 0 | 相关性打分时的下限（低于此值大幅降权） |
| `--lang` | — | 限定语言，如 `typescript` |
| `--max-topics` | 6 | 核心 topic 上限 |
| `--closure-rounds` | 2 | topic 闭包轮数，0 = 关闭 |
| `--closure-min-repos` | 8 | topic 要在多少个已抓仓库里出现才考虑 |
| `--closure-max-new` | 8 | 每轮最多新增几个 topic |
| `--closure-size-ceiling` | 4000 | topic 全局总量超过此值不穷举 |
| `--closure-min-affinity` | 0.25 | 抽样里带核心 topic 的比例下限 |
| `--dry-run` | — | 只输出查询计划，不抓 |
| `--resume` | — | 断点续跑（读 state.json + candidates.json） |

## 关键设计（改的时候别破坏）

### 1. 用 topic 图，不用关键词猜

关键词搜索的问题是：搜 `whiteboard` 得到 24401 条，绝大多数是「名字里带
whiteboard 但其实是别的」。而 **topic 是作者自己打的分类标签**，信噪比高一个量级。

所以流程是：
1. 拉种子仓库 → 它的 `topics` 就是领域的真实标签
2. 关键词查询只用来**发现更多 topic**（统计命中的 topics 频次），不当结果
3. 用 topic 做穷举

实测：`--query whiteboard --query 白板 --seed excalidraw --seed tldraw`
学出 `whiteboard / drawing / diagram / sketch / diagrams / flowchart` 六个核心 topic，
穷举后得到 5180 个候选，去噪后是真正同类的几百个。

### 2. topic 要按宽窄分层

不是所有 topic 都值得穷举。实测同一轮：

| topic | 全局仓库数 | 处理 |
|---|---|---|
| `whiteboard` | 1629 | ✅ 核心，穷举 |
| `drawing` | 3015 | ✅ 核心，穷举 |
| `canvas` | 21192 | ⚠️ 辅助，**不穷举** |
| `sdk` | 24525 | ⚠️ 辅助 |
| `claude-code` | 138814 | ❌ 弃用 |

穷举 `topic:canvas` 会拉进 4430 个仓库、烧掉 40+ 次调用，其中 95% 和你的领域无关。
阈值由 `--topic-core-max`（默认 4000）/ `--topic-aux-max`（默认 60000）控制。

### 2b. 辅助 topic 也要抓「头部」（`--aux-star-floor`）

辅助 topic 不穷举 —— 但**完全不碰是错的**。有些真同类一个核心 topic 都没有：

| 仓库 | 星 | 它的全部 topic |
|---|---|---|
| `go-vikunja/vikunja` | 6260 | `api golang project-management self-hosted todo todoapp todolist vuejs` |
| `mattermost-community/focalboard` | 26583 | `asana collaboration goal-tracking golang hacktoberfest kanban-board notion project project-management trello` |

vikunja 一个核心 topic 都没打，只靠核心 topic 穷举永远抓不到它。
所以每个辅助 topic 追加一条 `topic:{t} stars:>=200` 的头部扫描：

```
auxhead:project-management  → 150 条   ← vikunja 排第 15，在这里被捞到
auxhead:kanban              → 106 条
auxhead:task-management     →  72 条
```

星标下限 `--aux-star-floor`（默认 200）是为了避免把辅助 topic 的长尾全拖进来 ——
辅助 topic 本来就宽，不设下限会重演「canvas 拉进 4430 个」的问题。

> 这类查询的 `cap` 是 100（不是 1000），并且**必须跳过 star 分桶**：
> `auxhead:markdown stars:>=200` 有 1357 条，超过 1000 会触发按年份分桶，
> 白烧几十次调用只为了拿「头部」。

### 3. topic 闭包的五重判据（最容易写错的地方）

第一轮穷举完之后，从**已抓到的仓库**里挖新 topic 继续穷举，这是「找全」的关键 ——
有些领域标签不在种子里，只在长尾项目里。

但挖出来的候选 90% 是垃圾。五条判据缺一条就污染（都是实测踩出来的）：

**① 全局总量天花板** `--closure-size-ceiling`（默认 4000）

`topic:whiteboard` 抓完后，`canvas` 在 360/5180 个仓库里出现 —— 看起来很像领域词。
但 `topic:canvas` 全局有 21196 个仓库，穷举它会拉进 4430 个几乎全无关的仓库。
`claude-code`(138823)、`mcp`(139669) 同理。

> 踩过的坑：第一版用 **lift**（领域内出现率 ÷ 全局出现率）做判据，
> 结果 `canvas` 的 lift = 1377、`sketch-plugin` = 42665、`excalidraw` = 18236，
> **全部通过**。lift 在这里没有区分度 —— 因为局部样本本身就被领域严重偏置了。
> 绝对天花板才有区分度。

**② 不是产品名**（seed 仓库名）

`topic:excalidraw` 有 867 个仓库，但那是 excalidraw 的插件/模板生态，
不是「另一个白板项目」。种子仓库名本身不能当领域标签，自动降级。

**③ 不是生态角色**（`ECOSYSTEM_SUFFIX`）

`sketch-plugin` 在 251 个仓库里出现，但它是 Sketch.app 的**插件**，
是「围绕某个设计工具的东西」，不是同类项目本体。
`-plugin / -extension / -template / -theme / -boilerplate / -wrapper / -sdk`
这类后缀一律排除。

**④ 领域亲和度** `--closure-min-affinity`（默认 0.25）—— 专治「窄但无关」的漂移

这条是四条里最容易被忽略、也最关键的。前三关全过、但根本不是同一个领域的 topic：

| topic | 全局总量 | 亲和度 | 结论 |
|---|---|---|---|
| `katex` | 1345 | **3%** | ❌ 数学公式渲染，另一个圈子 |
| `markdown-viewer` | 1402 | **2%** | ❌ 文档预览 |
| `wysiwyg` | 1661 | **0%** | ❌ 富文本编辑器 |
| `dot` | 628 | **6%** | ❌ Graphviz 语法，不是绘图应用 |
| `erd` | 1152 | 20% | ❌ 数据库建模 |
| `diagramming` | 379 | **42%** | ✅ 采纳 |
| `drawio` | 814 | 34% | ✅ 采纳 |
| `draw` | 1014 | 34% | ✅ 采纳 |

判据：抽 `topic:t` 第一页，看有多少**同时带有本领域的核心 topic**。
亲和度低 = 这是另一个圈子，只是偶尔有交集。

**⑤ 新颖度**（novelty，默认 0.5）

过了四关再验证：抽 `topic:t` 第一页 100 条，看有多少是已抓过的。
新颖度 < 50% 说明这个 topic 只是同批仓库的另一个标签，穷举它没有增量。

### 3b. 仓库级的生态件过滤（`is_ecosystem_repo`）

topic 级的 `ECOSYSTEM_SUFFIX` 只能挡住「打了 -plugin 标签的 topic」，
挡不住**仓库自己就是插件**。实测 7197 个「同类」里混了 495 个这类东西：

| 仓库 | 星 | 为什么不是同类 |
|---|---|---|
| `kitschpatrol/vite-plugin-tldraw` | 3 | tldraw 的 Vite 插件 |
| `kitschpatrol/tldraw-cli` | 47 | tldraw 的导出 CLI |
| `ansuman-shukla/whiteboard-mcp` | 12 | Excalidraw 的 MCP server |
| `ZimengXiong/ExcaliDash` | 1882 | 自托管 Excalidraw |
| `quickdrawjs/quickdraw` | 651 | "an open-source tldraw SDK" |

三个子判据：
1. 名字里带生态角色词（`-plugin/-cli/-mcp/-sdk/-widget/obsidian/jupyter/...`）
2. 描述里自称是某产品的 SDK/插件/模板（`tldraw SDK` vs `another tldraw`，靠名词位置区分）
3. 描述里是 X 的托管版/部署版（`Self-hosted Excalidraw for Unraid`）

**星标豁免只对描述类证据生效，名字类证据不看星**：

```python
eco = is_ecosystem_repo(r["full_name"], r["description"], seed_names)
if eco:
    name_hit = eco.startswith("生态角色:名字含")
    if name_hit or r["stars"] < 2000:
        r["flags"] = sorted(set(r["flags"]) | {"ecosystem"})
```

名字里写着 `-plugin` / `-mcp` / `-skill` 就是最硬的证据，多少星都算生态件。
实测靠星标门槛躲过去的高星生态件：

| 仓库 | 星 | 漏网原因 |
|---|---|---|
| `zsviczian/obsidian-excalidraw-plugin` | 7921 | 名字带 plugin，但星 > 2000 |
| `excalidraw/excalidraw-mcp` | 5728 | 名字带 mcp，但星 > 2000 |
| `coleam00/excalidraw-diagram-skill` | 5397 | 名字带 skill，但星 > 2000 |
| `yctimlin/mcp_excalidraw` | 2718 | 名字带 mcp，且下划线边界 |

描述类证据（自称 X 的 SDK / X 的部署包）对高星项目不采信 ——
高星项目描述里顺带提到种子是常事，误杀代价更大。

**`ECOSYSTEM_ROLE` 的边界不能用 `\b`**：

```python
# ❌ \b 认为 `_` 是词字符，匹配不到 mcp_excalidraw / whiteboard_mcp
r"\b(mcp|skill|plugin|...)\b"

# ✅ 显式边界
r"(?:^|[^a-z0-9])(mcp|skill|plugin|...)(?:$|[^a-z0-9])"
```

`yctimlin/mcp_excalidraw`(★2718) 就是这么漏掉的。

### 4. star 分桶 + 星标下限

GitHub search 单条 query 硬上限 1000 条，所以要分桶。但**从 0 星开始分桶会爆炸**：

实测 `topic:whiteboard` 1629 条里，**1377 条在 0..10 星区间**，
按年份切要几十次调用，全是空壳仓库。

所以默认 `--star-floor 3`：低于 3 星的直接不收。加了下限后
`topic:whiteboard` 从 1629 降到 497，5 页抓完。

分桶策略：`>=floor..10 / 10..50 / 50..200 / 200..1000 / 1000..5000 / 5000..20000 / >=20000`，
每桶还超 1000 就再按 `pushed:年份` 切。

### 5. 相关性用「领域纯度」判定，不用 star

一个仓库的 topics 里命中几个核心 topic、占它非通用 topic 的比例 —— 这两个数
比 star 更能说明「它是不是同类」。

```
purity = 命中的核心 topic 数 / 该仓库非通用 topic 总数
```

> **踩过的坑**：第一版用 `hits <= 1 且 purity < 0.35` 判 off-topic，
> 结果误杀了大量真同类：`d2lang/d2`(★26k)、`penrose/penrose`(★8k)、
> `mingrammer/diagrams`(★42k)、`yuzutech/kroki`(★4.4k)、`xyflow/xyflow`(★39k)。
>
> 根因：purity 的分母是**仓库自己**的 topic 总数。一个打了 15 个 topic 的成熟项目，
> 只命中 1 个核心 topic，purity 就只剩 0.07 —— 越成熟的项目越容易被误杀。
>
> 修法：改成 `hits == 0 且 strong_aux == 0 且 名字/描述里没有强领域词` 才判掉。
> 同时 `dom_set` 要包含闭包阶段采纳的 topic（`d2` 打的是 `diagramming`，
> 不在最初 6 个核心 topic 里）。

#### 5b. 领域词必须分强弱两档（`WEAK_DOM_WORDS`）

判定里的 `word_hit` 如果是 `any(w in blob for w in dom_words)`，就等于
**任何图形库都算白板** —— 因为 `drawing` / `canvas` / `sketch` / `paint`
这些词出现在每一个渲染库、绘图库、PDF 库的描述里。

实测混进白板池的（收紧前 11168 个同类里）：

| 仓库 | 星 | 描述 |
|---|---|---|
| `google/skia` | 11065 | 2D graphic library for drawing Text, Geometries, and Images |
| `memononen/nanovg` | 5754 | 2D vector drawing library on top of OpenGL |
| `plotters` | 4654 | rust drawing library for data plotting |
| `gofpdf` | 4465 | PDF document generator … drawing |
| `OpenAPITools/openapi-generator` | 26893 | — |

修法：把「任何领域都可能出现」的词单独列成弱档，**弱词只在仓库名里采信**：

```python
WEAK_DOM_WORDS = {
    "drawing", "draw", "draws", "canvas", "sketch", "sketching", "paint",
    "painting", "pixel-art", "art", "graphics", "rendering", "svg",
    "绘图", "手绘", "图表", "drawing-app",
}

# 强词 = 领域专有词。注意必须显式减掉弱词 —— 白板的核心 topic 里
# 本来就有 drawing / sketch，直接 dom_set | kws 会把弱词又加回来。
dom_strong = (dom_set | {t.lower() for t in kws}) - WEAK_DOM_WORDS | {
    "whiteboard", "diagram", "diagramming", "flowchart", "mindmap",
    "excalidraw", "drawio", "mermaid", "plantuml", "graphviz",
    "bpmn", "c4-model", "erd",
    "白板", "画布", "流程图", "思维导图",
}

word_name   = any(w in name_l for w in dom_words)   # 弱词：只在名字里算
word_strong = any(w in desc_l for w in dom_strong)  # 强词：描述里也算
word_hit    = word_name or word_strong
```

**为什么保留描述里的强词**：`clientIO/joint`(★5406) 的描述只有
"SVG-based JavaScript **diagramming** library" —— 名字里没有领域词，
只靠 `diagramming` 这个强词才保住。只认名字会误杀它。

#### 5c. 辅助 topic 也要剔通用词（`aux_set_strong`）

`aux_hits >= 1` 当证据会放进 `Qiskit`(sdk)、`GSAP`(canvas)、`planka`(collaboration)。
辅助 topic 头部扫描必须跳过 `GENERIC_TOPICS`，判定时用剔过的集合：

```python
aux_set_strong = aux_set - GENERIC_TOPICS      # cmd_expand 里算一次
strong_aux = len(aux_set_strong & set(r["topics"]))
r["aux_hits"] = aux_hits                        # 保留原值，不参与判定

if hits == 0 and not word_hit and strong_aux == 0:
    r["flags"] = sorted(set(r["flags"]) | {"off-topic"})
```

`go-vikunja/vikunja`(★6260) 只打 `project-management/todo/self-hosted`，
hits=0、无领域词，全靠 `strong_aux=1`(project-management) 保住 —— 这条是召回命脉。

`GENERIC_TOPICS` 因此要收得比较狠，本 skill 现已包含约 200 个：
`sdk / library-api / api-client / wrapper / bindings / codex / claude / claude-code /
llm / ai / agent / agents / mcp / mcp-server / chatgpt / openai / gpt / rag /
wiki / docs / documentation / knowledge-base / note-taking / graphics / rendering /
3d / animation / game / games / pixel-art / iot / security / devops / kubernetes /
linux / windows / macos / android / ios / chrome-extension / vscode-extension /
obsidian / canvas / collaboration / multiplayer / realtime-collaboration /
infinite / realtime / self-hosted / open-source` 等。

还有一个隐蔽的坑：**`off-topic` 标记是累加式的**。
第一版写 `r["flags"] |= {"off-topic"}`，判据改宽松了也平反不了 ——
resume 读进来的旧结果带着上一轮的 off-topic，只能加不能减。
实测改完判据重跑，结果**一个数都没变**。

现在打分前先摘掉**所有由判据推导出来的标记**再重判：

```python
_NOISE_TAGS = {tag for _, tag in NOISE_PATTERNS}
_DERIVED = {"off-topic", "ecosystem"} | _NOISE_TAGS
r["flags"] = [f for f in r.get("flags", []) if f not in _DERIVED]
```

用集合推导而不是手写列表 —— 第一次修这个 bug 时手写了
`("off-topic", "ecosystem", "jobs", "adjacent")`，后来加了 `practice` 规则，
`opf/openproject`(★18k) 就被一个永远摘不掉的旧 `practice` 标记一直压着。
加新噪声规则时不用记得同步这个列表。

**噪声标记可以被强领域证据否决**（`noise_vetoed`）：

```python
def noise_vetoed(flags, hits):
    if hits >= 3:      # 命中 3 个以上领域 topic，噪声标记一律不采信
        return []
    return flags
```

`opf/openproject` 描述里有 "best practices"，被 `practice` 规则判成练习项目 ——
但它打了 `agile-development / boards / gantt / bug-tracker` 四个领域 topic。

**顺序很重要**：必须 `先算 hits → 再让 hits 否决噪声`。旧代码是先合并 noise_flags
再算 hits，veto 完全无效。

噪声形态单独识别（`NOISE_PATTERNS`）：awesome-list、教程、刷题、简历、练习项目、
招聘清单（`whiteboard` 是面试行话，会带进 `hiring-without-whiteboards` ★53k）、
图表库（`vue-chartjs` 这类相邻领域）、图形基础设施。
这些不进榜，但在 `facets.md` 末尾列出，不静默丢弃。

「图形基础设施」那条（tag `adjacent`）是后补的：`baldurk/renderdoc`(★11389，
"graphics debugging tool")、`google/skia`、`memononen/nanovg`、`plotters`、
`gofpdf` 都是靠描述里的 "drawing"/"graphics" 混进白板池的。它们的用户是
**开发者**，不是画板用户，属于底层而不是同类：

```python
(re.compile(r"\b(graphics?\s+(debugging|library|api|engine|programming)|"
            r"rendering\s+(engine|library)|"
            r"2d\s+(vector\s+)?graphic|3d\s+(vector\s+)?graphic|"
            r"on\s+top\s+of\s+(opengl|vulkan|directx|metal)|"
            r"pdf\s+(document\s+)?(generator|library|writer))\b", re.I), "adjacent"),
```

### 6. 排序：topic 命中要递减收益，star 权重不能低

第一版 `s = hits * 4.0` 是线性叠加，结果打了 4 个 topic 的 ★3 空壳
（`clawnify/OpenWhiteboard`）排到第 5，★91347 的 `mermaid` 排第 23。

改成递减收益 + 提高 star 权重：

```python
hit_score = min(hits, 2) * 4.0 + max(0, hits - 2) * 1.5   # 第 3、4 个 topic 增量很小
s += math.log10(max(r["stars"], 1)) * 2.5                  # star 是「真的有人在用」的唯一代理
```

修完：`mermaid` 23→第 6，`drawio` 19→第 7，`plantuml`→第 16，
`didi/LogicFlow`、`antvis/X6`、`bytedance/flowgram.ai` 都进了前列。

## 输出怎么读

### `survey.md` 的三段

1. **技术栈共识** —— 多少个项目用了同一个框架。占比 > 30% 的是事实标准，
   只有 1–2 个用的是差异化选择。
2. **分级榜单** —— A 级（≥1000★ 且 1 年内有提交）/ B 级（≥200★）/ C 级 / D 级长尾。
3. **空白信号** —— 只有 1 个项目打的 topic。要么没人卷，要么是伪需求，
   看它的 star 和最近提交判断。

> **A 级判定的 falsy 坑**：`days_since(...)` 对今天有提交的仓库返回 `0`，
> 而 `0 or 9999` 是 `9999` —— 写成 `(days_since(c["pushed_at"]) or 9999) <= 365`
> 会把**最活跃的项目全部判成一年没更新**。
> 实测 `tldraw`(★51.7k, 0 天前) 和 `excalidraw`(★136.9k, 0 天前) 因此掉进 B 级。
>
> ```python
> def _fresh(c, days):
>     d = days_since(c["pushed_at"])
>     return d is not None and d <= days      # 不能写成 `d or 9999`
> ```
>
> 同一个 `days_since` 在活跃度分布、打分加权里都用 `is None` 判，只有分级这里
> 用了 `or` —— 加新判据时对着这三处一起看。

### `facets.md` 的分布表

活跃度分布最能说明问题：如果一个领域 80% 的仓库超过 1 年没提交，
说明这是个已经凉了的赛道；如果 60% 在 90 天内有提交，说明还在激烈竞争。

topic 频次表要**同时剔掉 `GENERIC_TOPICS` 和 `ECOSYSTEM_ROLE` 命中**：

```python
for t in c["topics"]:
    if t in GENERIC_TOPICS:      continue
    if ECOSYSTEM_ROLE.search(t): continue   # sketch-plugin / agent-skills / plugin
    tc[t] += 1
```

否则表里会出现 `sketch-plugin`(209)、`agent-skills`(83)、`plugin`(72) ——
读者会误以为这些是「同类项目的共同标签」，其实是「这个领域被谁寄生」。

## 换领域怎么改

**不用改代码。** 只换命令行参数：

```bash
# 看板工具
python scripts/find.py all --work W --seed wekan/wekan --query kanban --query 看板

# 本地优先笔记
python scripts/find.py all --work W --seed toeverything/AFFiNE --query "note-taking"

# 自托管监控
python scripts/find.py all --work W --seed netdata/netdata --query monitoring --query 监控
```

中文关键词会走 `SYNONYMS` 表自动扩展（白板→whiteboard/canvas/drawing/diagram 等，
已覆盖 30+ 个常见品类）。表里没有的品类直接给英文 topic 名即可。

真要改代码只有两处：
1. `SYNONYMS` —— 加中英对照
2. `GENERIC_TOPICS` —— 加你这个领域里「太通用、不算领域标签」的词

`FRAMEWORK_TAGS` 是依赖名到技术标签的映射，遇到没收录的框架直接加一行。

## 实测规模参考

白板领域（`--seed excalidraw/excalidraw --seed tldraw/tldraw --query whiteboard --query 白板`）：

| 阶段 | 数字 | 耗时 |
|---|---|---|
| 学习领域特征 | 16 个 topic 探测 + 3 个关键词验证 | ~40s |
| 首轮穷举（9 条查询） | 5180 个候选 | ~6 分钟 |
| topic 闭包（2 轮） | 累计 13365 个候选 | ~3 分钟/轮 |
| 相关性判定 | **8673 个同类**（排除 4692） | ~1 分钟 |
| facet + export | — | <2s |
| profile（40 个仓库） | 每仓库 tree + 1~4 个 manifest + README | ~2 分钟 |

全程 419 次 API 调用，限速重试 0 次。

排除的 4692 个里，off-topic 是主体（含 `google/skia`、`memononen/nanovg`、
`plotters`、`gofpdf`、`OpenAPITools/openapi-generator` 这类被弱领域词带进来的），
其余是生态件、教程、清单、练习、相邻领域、招聘。

召回基准 **11/11 = 100%**（`scripts/bench.py`），前 12 名：

| 项目 | 分 | ★ | 命中核心 topic |
|---|---|---|---|
| `tldraw/tldraw` | 35.13 | 51724 | 5 |
| `excalidraw/excalidraw` | 32.64 | 136904 | 3 |
| `dgmjs/dgmjs` | 25.36 | 1682 | 4 |
| `quickdrawjs/quickdraw` | 25.33 | 651 | 4 |
| `plait-board/drawnix` | 24.75 | 15144 | 2 |
| `LHRUN/paint-board` | 23.86 | 2653 | 3 |
| `jgraph/drawio` | 23.27 | 9741 | 2 |
| `worktile/plait` | 22.42 | 706 | 3 |
| `plantuml/plantuml` | 21.48 | 13467 | 2 |
| `projectstorm/react-diagrams` | 21.39 | 9442 | 2 |

闭包阶段最终采纳的新 topic：`painting`（亲和度 29%）、`architecture-diagram`
（亲和度 36%）；弃用的典型：`image-editor`(亲和度 11%)、`vector-graphics`(10%)、
`sketch-plugin`(生态角色)、`model-context-protocol`(全局 51611 > 4000)。

看板领域（`--seed wekan/wekan --query kanban --query 看板`）：
首轮 16 条查询（8 核心 + 8 辅助头部）→ 累计 4713 个候选 → **3502 个同类**，
159 次调用。召回基准 **9/10 = 90%**，唯一漏的是 `taigaio/taiga`
（`topics` 为空、描述无领域词，属 API 层硬限制）。

**瓶颈是 search 的 30/min 限速**，不是带宽。想快就收窄 topic 或提高 `--star-floor`。

## 已知边界

- **GitHub search 只索引了部分仓库**。极新的、极小的、没打 topic 的仓库搜不到。
  这是 API 的限制，不是脚本的问题。
- **完全没打 topic 的项目抓不到**。`taigaio/taiga`(★580)、`tracim/tracim`(★274)
  的 `topics` 是空数组，描述里也没有领域关键词 —— 它们只能靠关键词查询碰运气。
  这是本 skill 唯一无法靠改判据解决的召回缺口（看板基准 9/10 就是它）。
- **宽泛流程词会带进非软件项目**。`agile` / `scrum` / `productivity` 这类
  topic 覆盖了方法论、培训、规划工具，不只是软件。实测看板领域 A 级里混进
  `bmad-code-org/BMAD-METHOD`(★56k，"Breakthrough Method for Agile Ai Driven
  Development") —— 它打的是 `agile`，h=1 就活下来了。
  这类词如果收进核心 topic，长尾会明显变脏；本 skill 的处理是**不把它们
  放进 `WEAK_DOM_WORDS`，也不设专门规则** —— 头部榜单影响很小，
  而加规则容易连带误杀 `thunderdome-planning-poker`（规划扑克，算同类工具）。
- **长尾里仍有少量生态件**。`airbnb/react-sketchapp`(★9k)、`sketch-hq/SketchAPI`
  打了 `sketch-plugin` 但名字里带 `sketch`（领域弱词），名字判据对它无效。
  这类星标不高、数量在百量级，不影响榜单头部，但会让 `facets.md` 的
  topic 频次略偏 —— 已在频次表里剔掉 `ECOSYSTEM_ROLE` 命中的标签。
- **topic 是作者自己打的，有人乱打**。相关性过滤能挡掉大部分，但挡不掉全部。
  `--dry-run` 看一眼查询计划能省很多时间。
- **没有增量更新**。`--resume` 靠 `state.json` 记住已完成的 query，
  但不会重新抓已抓过的（GitHub 数据变了也不会更新）。想刷新就删掉 work 目录重跑。
- **profile 阶段对每个仓库要 3~5 次调用**（tree + manifest + readme）。
  `--top 200` 就是 600~1000 次调用，按 5000/h 配额算约 10~15 分钟。
- **纯中文项目覆盖率低**。GitHub 的中文项目大多不打 topic，
  只能靠 `--query 中文词` 走 `in:name,description` 召回，覆盖不全。

## 断点续跑必须两个文件同时落盘

`--resume` 依赖 `state.json`（哪些 query 跑完了）和 `candidates.json`（抓到了什么）。
这两个文件**必须每条 query 都写一次**，不能一个逐条写、一个收尾写。

> 踩过的坑：`state.json` 每条查询都写，`candidates.json` 只在 expand 结束时写。
> 中途 Ctrl-C 之后 resume —— state 说 `auxhead:project-management` 已完成于是跳过，
> 而它抓到的 1279 个仓库一个都没存下来，而且**永远补不回来**。
> 症状是 `go-vikunja/vikunja`(★6260) 凭空消失，改判据、重跑判定、清 flags 全都无效，
> 因为它根本不在候选池里。

现在 `run_plan` 里两者同步写：

```python
state_p.write_text(...)   # 已完成哪些 query
save_cands()              # 抓到了哪些仓库 —— 这一行不能少
```

**反向也要防**：`state.json` 在、`candidates.json` 不在（手动删了、或上次崩在
两者之间）时，`--resume` 会认为所有查询都已完成于是全部跳过，结果是
「0 个候选、0 次调用、正常退出」—— 静默的空结果比报错更难发现。
实测删掉 `candidates.json` 后跑 `expand --resume`，得到 0 个候选。

```python
if done and not repos:
    print("  [!] state.json 说 N 个查询已完成，但 candidates.json 不存在或为空")
    done = set()      # 忽略 state，重跑全部查询
```

## 回归基准（改判据后必跑）

`scripts/bench.py` 内置两个领域的「没人会漏」清单，用来防止修一个漏十个：

```bash
python scripts/bench.py --list                                  # 列出内置领域
python scripts/bench.py --work OUT --domain whiteboard          # 11/11 = 100%
python scripts/bench.py --work OUT --domain kanban              #  9/10 =  90%
python scripts/bench.py --work OUT                              # 从 domain.json 自动推断
```

输出会区分两种失败：
- `MISS` —— 抓取阶段就没捞到（查查询覆盖 / 辅助 topic）
- `FILT` —— 抓到了但被判定阶段误杀（查判据）

已知无法靠改判据解决的缺口写进 `known_unreachable`，**仍计入分母**，
只是额外标注 —— 免得把「改不动」粉饰成 100%。

加新领域时在 `BENCH` 里加一段：`seeds` + `queries` + `must_have`。
`must_have` 挑 10 个左右「这个领域里但凡做过调研就一定会看到」的项目。
