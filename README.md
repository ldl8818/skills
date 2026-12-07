# Skills

我在 Claude Code、Codex、Antigravity 等本地 AI Agent 中日常自用并持续维护的一组 Skills，公开发布在 `github.com/ldl8818/skills`。每个 Skill 独立成目录、按需安装、自带验证脚本，不做整仓捆绑。

这组 Skill 里投入精力最多的是 [`lookup`](lookup/) -- 下面先把它为什么做、怎么设计讲清楚，后面附上其余现役 Skills。

---

## [`lookup`](lookup/) -- 联网检索、多平台读取与浏览器的统一入口

### 为什么做了 `lookup`

用本地 Agent 查资料、读平台内容和看网页时，经常遇到几件很磨人的事：

装了四五个搜索、抓取和浏览器 Skill 后，Agent 每次都要猜该走哪一条路，不同工具互相抢入口，上下文越跑越重；只是查一段文字或字幕，动不动拉起一堆浏览器窗口，任务结束还留着一排标签页；搜国内资讯经常掉进英文引擎，搜公众号又容易卡在搜狗中转验证页；接了带免费额度的按量计费搜索 API，总担心哪天跑超了被悄悄扣费；目标网站一改版，原本只是想查条信息，结果 Agent 原地死磕修脚本卡住十几分钟。

`lookup`（v2.7.0）就是为了把这些反复踩过的坑收口到一个地方：只保留一个自动入口，按成本和稳定性分层选路，能用接口就别动浏览器，该停手就老实停手。

### 它的核心设计

首先是入口收敛。`lookup` 把 Agent Reach（14 个原生渠道、40 个动作）、OpenCLI（170 个站点、1,289 条公开命令，托管入口已兼容至 2.0.3）、五通道零依赖全网搜索、Context7 库文档、本地静态正文提取和 Ego Lite 浏览器收进**唯一自动入口**，覆盖微信公众号、小红书、X / Twitter、YouTube、B站、抖音、V2EX、Reddit、GitHub 和 RSS。配套的入口守卫会把上游竞争 Skill 留在自动发现目录之外，主 Agent 只从 `lookup` 进来，按需读取对应指南，不把无关说明塞进上下文。

选路和费用上按 `T0`（零费用本地 / 直连）→ `T1`（已配置免费额度）→ `T2`（付费预留，默认关闭）分层推进。内置的零依赖 Python 标准库脚本 `scripts/web-search.py` 通过一份 `~/.config/lookup/search.env` 统一接管 AnySearch、腾讯元宝 WSA、豆包、Exa 和 Tavily，按信源归属（国内 / 海外）而不是提问语言决定顺序。对于腾讯元宝 WSA 这类免费额度耗尽后会自动转按量后付费的接口，**每次搜索前都会先调官方只读 `GetFreeQuota`（0 消耗）核对实时余量**；剩余 `<= 15`（可用 `YUANBAO_FREE_QUOTA_RESERVE` 调整）或配额查询失败时直接拒发请求，公众号检索转走零费用的 OpenCLI `weixin/search`，也可以通过 `YUANBAO_DISABLE=1` 彻底禁用。

执行层面坚持**能走 API 和 CLI 就不动浏览器**。纯接口和命令行查询直接跑，不绕浏览器选路；小红书笔记、B站字幕这类高频只读动作支持同入口 ego 原生执行，配合 `--lookup-fields` 只返回任务需要的字段。确实需要开浏览器做动态读取或本地 UI 验收时，`ego-run.mjs` 会为单次任务创建独立 lease，临时验收结束自动关闭，不留残留窗口。

遇到异常时把「日常查资料」和「修适配器」拆开处理。平台改版导致 OpenCLI 适配器临时失效、且排除登录、验证码、风控和断连后，日常查询允许单会话切 `ego-lite` 兜底 1 次先把结果交付给你，末尾平实标出失效动作；只有明确要修适配器时，才进入最多 3 轮的维护修复。碰到登录、验证码或风控，一律在原绑定 `ego-lite` 交接人工，不偷 Cookie，也不尝试绕过限制。

除了作为本地 Skill 使用，`lookup` 还提供一条 `uv run` 就能启动的**统一只读 MCP Server**，暴露 `read_url`、`search_platform`、`search_web`、`read_comments`、`read_media`、`get_user_posts`、`get_docs`、`read_x_post`、`get_capabilities` 共 9 个白名单工具，拒绝任意 Shell 与写操作，并对公开 HTTPS 读取做防 SSRF 重定向校验和 Fake-IP DoH 解析。整套行为由 **370 项离线单元测试**、`scripts/selftest.sh` 一键自检，以及支持定制补丁自动比对合并的 `lookup update` / `lookup upgrade` 兜底。

### 快速开始

```bash
# 1. 拉取仓库并安装 lookup 到共享目录
git clone https://github.com/ldl8818/skills.git
mkdir -p ~/.agents/skills
rsync -a --exclude '.DS_Store' skills/lookup/ ~/.agents/skills/lookup/

# 2. 按需软链到你的 Agent 客户端（以 Claude Code / Codex 为例）
mkdir -p ~/.claude/skills ~/.codex/skills
ln -s ~/.agents/skills/lookup ~/.claude/skills/lookup
ln -s ~/.agents/skills/lookup ~/.codex/skills/lookup

# 3. 可选：配置免费搜索 API Key（不配也可使用匿名 AnySearch / OpenCLI / 本地静态提取）
mkdir -p ~/.config/lookup && chmod 700 ~/.config/lookup
cp ~/.agents/skills/lookup/.env.example ~/.config/lookup/search.env && chmod 600 ~/.config/lookup/search.env

# 4. 运行本地通道与合约自检
bash ~/.agents/skills/lookup/scripts/selftest.sh
```

装好后直接用自然语言提需求即可，不必记底层工具名：

- 「帮我查一下某个公众号关于多 Agent 的最新一篇文章，附原文链接」
- 「总结这个 B站 / YouTube 视频讲了什么，按时间点拆开」
- 「搜一下小红书最近一周关于这个产品的真实讨论，整理正文和评论」
- 「核实 React 19 最新版这个 API 的参数和默认值，对照官方文档」
- 「打开本地开发页面，检查筛选、分页和手机端布局」

完整架构图、各平台已验证范围、MCP 注册方式和按需依赖清单，见 [`lookup/README.md`](lookup/README.md)。

---

## 其他现役 Skills

除 [`lookup`](lookup/) 外，仓库还维护另外 8 个日常高频使用的独立 Skill（各自依赖、安装与验收见目录内 `README.md` 与 `SKILL.md`）：

| Skill | 维护方式 | 用途 |
| --- | --- | --- |
| [`lookup`](lookup/) | 上游融合 | 联网检索、多平台内容读取、库文档核实、只读 MCP 与浏览器统一入口 |
| [`check`](check/) | 自管（`source: local`） | 风险分级代码审查：以精简本地清单为主干，复杂变更按需接入 Alibaba OCR（见 [深入审查](check/references/深入审查.md) 与 [接入说明](check/references/open-code-review.md)） |
| [`push`](push/) | 自管（`source: local`） | 提交前三维风险分档代码审查、局部缺陷修复、定向验证、精确提交与普通 push |
| [`neat-freak`](neat-freak/) | 自管（`source: local`） | 项目收尾与交接对账：同步代码、运行态、文档、规则与任务残留，减少跨会话知识漂移 |
| [`write`](write/) | 自管（`source: local`） | 中英文技术文档、发布说明与文章起草润色，去 AI 味保留原声，内置标点检查脚本 |
| [`ui`](ui/) | 自管（`source: local`） | 产品界面创建与改版，避开模板化 AI 审美，强调真实渲染截图验收 |
| [`skill-manager`](skill-manager/) | 自管 | 已安装 Skills 的列出、溯源、查更新、更新、启停、定版本、自检与归档删除 |
| [`video-downloader`](video-downloader/) | 跟随上游 | 下载或打开视频并提取字幕、音频转写与视觉关键帧，生成 `multimodal_transcript.md`（来源 `kangarooking/kangarooking-skills`） |
| [`luobo-ppt`](luobo-ppt/) | 本地定制冻结 | 生成与美化可编辑原生 PPT，支持模板、品牌规范与原生图表 |

> `health`、`hunt` 与 `think` 已从现役主干退役（历史标签仍保留）；`check`、`ui`、`write`、`neat-freak` 保留原 MIT 许可（`check` 另保留 Alibaba 接入材料的 Apache-2.0 许可）。冻结版上游合并规范见 [冻结版本维护](skill-manager/references/冻结版本维护.md)。

---

## 仓库维护命令

运行前提：Python 3（`lookup`、`luobo-ppt`、`video-downloader` 等按需依赖 Node.js 或独立工具，详见各自 `README.md`）。

```bash
# 校验 source: local Skill 结构与仓内相对链接
python3 -B skill-manager/scripts/verify_frozen.py --repo .

# 手动清理已退役 Skill 的空壳残留目录与失效软链（不写 Git Hook）
python3 -B skill-manager/scripts/cleanup_retired_skills.py

# 安装合并／变基后的自动退役目录清理 Hook（副作用操作）
python3 -B skill-manager/scripts/cleanup_retired_skills.py --install
```

## 独立版本下载

以下标签指向独立源码快照（仅含 `<Skill名>/`、许可与分发说明，不带整仓父提交）；`main` 保存最新完整仓库。

| Skill | 版本标签 |
| --- | --- |
| lookup | [lookup-v2.4.0](https://github.com/ldl8818/skills/archive/refs/tags/lookup-v2.4.0.zip)（当前 2.7.0 请直接使用 `main` 分支） |
| check | [check-v6.1.0](https://github.com/ldl8818/skills/archive/refs/tags/check-v6.1.0.zip) |
| neat-freak | [neat-freak-v3.1.0](https://github.com/ldl8818/skills/archive/refs/tags/neat-freak-v3.1.0.zip) |
| write | [write-v4.2.0](https://github.com/ldl8818/skills/archive/refs/tags/write-v4.2.0.zip) |
| ui | [ui-v4.1.0](https://github.com/ldl8818/skills/archive/refs/tags/ui-v4.1.0.zip) |
| skill-manager | [skill-manager-v2.10.0](https://github.com/ldl8818/skills/archive/refs/tags/skill-manager-v2.10.0.zip) |
| luobo-ppt | [luobo-ppt-v1.0.1](https://github.com/ldl8818/skills/archive/refs/tags/luobo-ppt-v1.0.1.zip) |
| health（已退役） | [health-v4.1.0](https://github.com/ldl8818/skills/archive/refs/tags/health-v4.1.0.zip) |
| hunt（已退役） | [hunt-v4.3.1](https://github.com/ldl8818/skills/archive/refs/tags/hunt-v4.3.1.zip) |
| think（已退役） | [think-waza-v3.40.0](https://github.com/ldl8818/skills/archive/refs/tags/think-waza-v3.40.0.zip) |

## 相关文档

- [项目规范与公开安全红线](AGENTS.md)
- [项目进度与验证](ROADMAP.md)
- [冻结版本维护规范](skill-manager/references/冻结版本维护.md)

## 许可证

各独立 Skill 目录内分别保留各自 MIT / Apache-2.0 原始许可文件。
