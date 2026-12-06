# repo-finder

给定一个领域，把 GitHub 上**所有**同类开源项目找全，再按技术栈共识、活跃度、工程完备度给出全景。

不是「搜索第一页」，是全量。

```
$ python scripts/find.py all --work ./out \
    --seed excalidraw/excalidraw --seed tldraw/tldraw \
    --query whiteboard --query 白板

########## 1/4 expand ##########
  核心 topic（窄，可穷举）: ['whiteboard', 'drawing', 'diagram', 'sketch', 'diagrams', 'flowchart']
  辅助 topic（宽，只做交叉）: ['canvas', 'collaboration', 'note-taking', 'sdk', ...]
  [core 1/9] [core ] whiteboard        →  498
  ...
########## 3/4 相关性判定 ##########
  候选 13365 → 同类 8673（排除 4692）
########## 4/4 export ##########
-> out/survey.md
   8673 个同类项目，40 个已指纹
```

白板领域实测：**8673 个同类项目**，召回率 **11/11 = 100%**，419 次 API 调用。
看板领域：**3502 个同类**，召回率 **9/10 = 90%**。

## 它解决什么问题

搜 `whiteboard` 得到 24401 条，绝大多数是「名字里带 whiteboard 但其实是别的」。
而人工调研一个品类时，你真正想知道的是：

1. 这个领域到底有多少个同类项目？
2. 大家都在用什么技术栈？哪些是事实标准，哪些是差异化？
3. 哪些项目值得先打开看？

## 怎么做到的

核心是**用 topic 图，不用关键词猜**。topic 是作者自己打的分类标签，信噪比高一个量级。

| 步骤 | 做什么 |
|---|---|
| 学习 | 拉种子仓库 → 它的 `topics` 就是领域真实标签；关键词只用来**发现更多 topic**，不当结果 |
| 分层 | 按全局仓库数把 topic 分核心（≤4000，穷举）/ 辅助（不穷举，只扫头部） |
| 穷举 | star 分桶突破 GitHub 单查询 1000 条上限 |
| 闭包 | 从已抓仓库挖新 topic 再穷举 —— 这是「找全」的关键 |
| 过滤 | 五重判据：全局总量天花板 / 非产品名 / 非生态角色 / 领域亲和度 / 新颖度 |

详细设计（含每个判据踩过的坑）见 [SKILL.md](SKILL.md)。

## 产出

| 文件 | 内容 |
|---|---|
| `candidates.json` | 全部候选 + 相关性打分 + 噪声标记 |
| `facets.md` | 语言 / topic / 活跃度 / 规模 / 许可证分布 |
| `profiles.json` | 头部仓库的技术指纹（框架、依赖、工程特征） |
| `survey.md` + `survey.csv` | 分级榜单 + 技术栈共识 + 空白信号 |

示例见 [`examples/whiteboard/`](examples/whiteboard/)。

## 安装

这是一个 Claude Code / DSH skill。放到 skill 目录即可：

```bash
# DSH
git clone <this-repo> ~/.dsh/skills/repo-finder

# Claude Code
git clone <this-repo> ~/.claude/skills/repo-finder
```

或一条命令自动探测并安装：

```bash
python install.py            # 自动探测 skill 目录并复制
python install.py --link     # 开发模式：目录联接，改一处生效
```

也可以直接当命令行工具用，不装 skill 也能跑：

```bash
python scripts/find.py --help
```

## 用法

```bash
# 0. 探路（首次运行 / 怀疑配额时）
python scripts/find.py probe

# 1. 先看查询计划（30 秒省 20 分钟）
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

`--seed` 和 `--query` 至少给一个，两个都给最好：
seed 提供精确的 topics，query 提供召回广度（中文/近义词）。

换领域不用改代码，只换参数：

```bash
# 看板工具
python scripts/find.py all --work W --seed wekan/wekan --query kanban --query 看板

# 本地优先笔记
python scripts/find.py all --work W --seed toeverything/AFFiNE --query "note-taking"

# 自托管监控
python scripts/find.py all --work W --seed netdata/netdata --query monitoring --query 监控
```

中文关键词会走 `SYNONYMS` 表自动扩展（已覆盖 30+ 个常见品类）。

## 在 agent 里跑（认证别问用户）

调研完要发 GitHub 时，**别弹框问用户要 PAT 或让他去登录**。这台机器上已经有现成的：

```bash
publish "改了什么"          # 提交 + 推送，一条搞定
ghx repo create my-repo --public   # 要调 GitHub API 时用它，参数同 gh
totp --json                 # 网页过 sudo / 2FA 时取六位码
```

三条命令都在 PATH 里。`ghx` 会自己从凭据管理器取 token，绕开 `gh` keyring 失效的问题。
完整决策树见 [SKILL.md](SKILL.md) 的「发布到 GitHub」章节。

## 环境

无第三方依赖，Python 3.10+ 标准库即可。

**网络**：脚本按 `gh-proxy → hk.gh-proxy → 直连` 顺序自动降级，遇到 403/429 读
`Retry-After` 或等待后重试并切换通路。在中国大陆直连 GitHub API 通常被限速，
前置代理是主力通路。详见 [SKILL.md 的「环境事实」](SKILL.md)。

**限速**：GitHub search 是 30 次/分钟，这是真正的瓶颈，不是带宽。
白板领域 419 次调用约 25 分钟。想快就收窄 topic 或提高 `--star-floor`。

## 回归基准

改判据后必跑 —— 防止「修一个漏十个」：

```bash
python scripts/bench.py --work out/whiteboard --domain whiteboard   # 11/11 = 100%
python scripts/bench.py --work out/kanban    --domain kanban        #  9/10 =  90%
```

输出区分两种失败：

- `MISS` —— 抓取阶段就没捞到（查查询覆盖 / 辅助 topic）
- `FILT` —— 抓到了但被判定阶段误杀（查判据）

加新领域时在 `bench.py` 的 `BENCH` 里加一段：`seeds` + `queries` + `must_have`。
`must_have` 挑 10 个左右「这个领域里但凡做过调研就一定会看到」的项目。

## 已知边界

- **GitHub search 只索引了部分仓库**。极新的、极小的、没打 topic 的仓库搜不到。
- **完全没打 topic 的项目抓不到**。`taigaio/taiga`(★580) 的 `topics` 是空数组，
  描述里也没有领域关键词 —— 只能靠关键词查询碰运气。这是唯一无法靠改判据解决的
  召回缺口（看板基准 9/10 就是它）。
- **topic 是作者自己打的，有人乱打**。相关性过滤能挡掉大部分，但挡不掉全部。
- **没有增量更新**。`--resume` 靠 `state.json` 记住已完成的 query，但不会重新抓
  已抓过的。想刷新就删掉 work 目录重跑。
- **纯中文项目覆盖率低**。GitHub 的中文项目大多不打 topic。

## 与 repo-harvest 的分工

这两个是流水线的上下游：

```
repo-finder  →  candidates.json（同类全集）
                     ↓ 挑出值得深挖的
repo-harvest →  dl/ → scan.json → rank.md → gaps.md → best.md（谁最值得抄）
```

- **repo-finder**：还不知道有哪些仓库 → 穷举 → 聚类 → 指纹。**广度**。
- **repo-harvest**：已有仓库清单 → 下载 → 扫代码 → 按「可偷工程价值」排名。**深度**。

## License

MIT
