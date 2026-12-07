# Skills -- 面向实战的 AI Agent 能力武器库

给 Claude Code、Codex、Antigravity、OpenClaw 等本地 AI Agent 直接装载的生产级 Skills 集合。每个 Skill 独立成目录、按需安装、自带测试与验证脚本，不搞整仓捆绑。

如果你只想先装一个，**直接从 [`lookup`](lookup/) 开始**。

---

## 旗舰推荐：[`lookup`](lookup/) -- 给 AI Agent 装上「全网眼睛、平台抓取与防扣费钱包」

用 AI Agent 查资料、读网页、扒平台内容时，最常见的麻烦不是搜不到，而是装了一堆 Skill 和 MCP 之后互相抢入口、动不动开一堆浏览器吃爆上下文、中文内容全跑去英文引擎，或者绑了个按量计费的搜索 API 一觉醒来被扣费。

`lookup`（v2.7.0）把这些事收口成**唯一自动入口**：能走 API 和 CLI 绝不开浏览器，免费通道排在最前，关键计费口自带服务端硬熔断，遇到登录、验证码和风控老老实实交接给人。

### 为什么值得给 `lookup` 点个 Star

- **一套入口吃透全网与主流平台**：完整融合 Agent Reach（14 个原生渠道 / 40 个动作）、OpenCLI（170 个站点 / 1,289 条公开命令，托管兼容至 2.0.3）、五通道零依赖全网搜索、Context7 版本库文档、本地静态正文提取和 Ego Lite 浏览器。覆盖 **微信公众号、小红书、X / Twitter、YouTube、B站、抖音、V2EX、Reddit、GitHub、RSS** 等高频平台，不再装七八个互相打架的抓取 Skill。
- **免费优先的成本分层（`T0 → T1 → T2`）**：纯 API / CLI 查询直接走零成本或免费额度通道，不用先走一圈浏览器。自带零依赖 Python 标准库脚本 `web-search.py`，一个 `~/.config/lookup/search.env` 统一接管 **AnySearch、腾讯元宝 WSA、豆包、Exa、Tavily** 五路搜索，国内主题和海外技术资料按信源自动选路，不按提问语言瞎猜。
- **真·防扣费硬门禁（不赌运气的账单保护）**：像腾讯元宝 WSA 这类超额会自动转按量后付费的接口，`web-search.py` 每次搜索前先调用官方只读 `GetFreeQuota`（0 消耗）核对账号实时余量；剩余免费次数触及安全线（默认 `<= 15`）或查询异常时 **Fail-Closed 直接拒发请求**，公众号检索自动切换至零费用的 OpenCLI 通道（`weixin/search`），并支持 `YUANBAO_DISABLE=1` 一键关闭。
- **原生加速 + 字段裁剪，把 Token 花在刀刃上**：针对小红书笔记、B站字幕等高频只读动作支持 ego 原生执行加速，配合 `--lookup-fields` 只回传任务需要的字段；浏览器操作采用单任务独立 lease，临时验收完自动关闭标签页，不留一堆僵尸窗口。
- **日常查询不卡死，维护模式才深修**：目标网站改版导致 OpenCLI 适配器临时失效（排除登录、风控和断连）时，日常查询允许单会话切 `ego-lite` 兜底 1 次先把结果交付给你，末尾再顺带注明失效动作；只有在你明确要求修适配器时，才进入最多 3 轮的维护修复。
- **既能当本地 Skill，也能一键变只读 MCP Server**：一条 `uv run` 即可暴露 9 个只读白名单 MCP 工具（`read_url`、`search_platform`、`search_web`、`read_comments`、`read_media`、`get_user_posts`、`get_docs`、`read_x_post`、`get_capabilities`），内置防 SSRF 与 Fake-IP DoH 校验，云端和本地 Agent 都能直接复用。
- **工程级可靠，不是两页 Prompt**：自带 **370 项离线单元测试**、`selftest.sh` 一键 36 项通道与合约体检、竞争 Skill 入口自动守卫，以及 `lookup update` / `lookup upgrade` 托管升级与本地定制补丁自动比对合并。

### 30 秒上手 `lookup`

```bash
# 1. 拉取仓库并安装 lookup 到共享 Skills 目录
git clone https://github.com/ldl8818/skills.git
mkdir -p ~/.agents/skills
rsync -a --exclude '.DS_Store' skills/lookup/ ~/.agents/skills/lookup/

# 2. 按需软链到你的 Agent 客户端（以 Claude Code / Codex 为例）
mkdir -p ~/.claude/skills ~/.codex/skills
ln -s ~/.agents/skills/lookup ~/.claude/skills/lookup
ln -s ~/.agents/skills/lookup ~/.codex/skills/lookup

# 3. 可选：配置免费搜索 API Key（不配也可直接用匿名 AnySearch / OpenCLI / 本地静态抓取）
mkdir -p ~/.config/lookup && chmod 700 ~/.config/lookup
cp ~/.agents/skills/lookup/.env.example ~/.config/lookup/search.env && chmod 600 ~/.config/lookup/search.env

# 4. 一键跑通道与合约自检
bash ~/.agents/skills/lookup/scripts/selftest.sh
```

装好之后不用记任何命令，直接用自然语言跟 Agent 说话就行：

- 「帮我查一下数字生命卡兹克公众号关于多 Agent 的最新一篇文章，附原文链接」
- 「总结这个 B站 / YouTube 视频的核心观点，按时间点拆出来」
- 「搜一下小红书最近一周关于这个产品的真实差评，把笔记正文和评论整理出来」
- 「查一下 React 19 最新版这个 API 的参数变化，对照官方文档核实」
- 「打开我本地跑的页面，验收筛选、分页和手机端布局」

完整架构图、平台覆盖矩阵、MCP 注册方式和依赖清单，见 [**`lookup/README.md`**](lookup/README.md)。

---

## 仓库全部现役 Skills

除了旗舰 [`lookup`](lookup/)，仓库还沉淀了覆盖「代码审查 → 提交推送 → UI 设计 → 中文写作 → 知识收尾 → 视频处理 → PPT 生成 → Skill 管理」全链路的 8 个常用 Skill：

| Skill | 维护方式 | 解决什么问题 |
| --- | --- | --- |
| [**`lookup`**](lookup/) | 上游融合（旗舰） | 联网搜索、公众号 / 小红书 / X / YouTube / B站 / 抖音抓取、库文档、只读 MCP 与浏览器统一入口 |
| [`check`](check/) | 自管（`source: local`） | 风险分级代码审查：精简高信号本地清单为主干，复杂业务按需接入 Alibaba OCR（见 [深入审查](check/references/深入审查.md) 与 [接入说明](check/references/open-code-review.md)） |
| [`push`](push/) | 自管（`source: local`） | 提交前三维风险分档代码审查、局部缺陷自动修复、定向验证、精确暂存提交与普通 push |
| [`neat-freak`](neat-freak/) | 自管（`source: local`） | 治「Agent 失忆与知识腐烂」：收尾时把代码、运行态、文档、规则与任务残留一次对账同步 |
| [`write`](write/) | 自管（`source: local`） | 中英文技术文档、发布说明与产品文案起草润色，去 AI 味保留原声，内置标点校验脚本 |
| [`ui`](ui/) | 自管（`source: local`） | 产品界面设计与改版，反通用 AI 审美模板，强调截图落地后的真实视觉验收 |
| [`skill-manager`](skill-manager/) | 自管 | 已安装 Skills 的盘点、溯源、查更新、更新、启停、定版、自检与归档删除 |
| [`video-downloader`](video-downloader/) | 跟随上游 | 下载或打开视频并提取字幕、音频转写与视觉关键帧，产出 `multimodal_transcript.md`（来源 `kangarooking/kangarooking-skills`） |
| [`luobo-ppt`](luobo-ppt/) | 本地定制冻结 | 生成与美化原生可编辑 PPT，支持模板、品牌规范与原生图表 |

> `health`、`hunt` 与 `think` 已从现役主干退役（历史标签保留）；`check`、`ui`、`write`、`neat-freak` 保留原 MIT 许可（`check` 另保留 Alibaba 接入材料的 Apache-2.0 许可）。冻结版上游合并规范见 [冻结版本维护](skill-manager/references/冻结版本维护.md)。

---

## 仓库维护命令

运行前提：Python 3（`lookup`、`luobo-ppt`、`video-downloader` 等按需依赖 Node.js 或独立 CLI，详见各自 `README.md`）。

```bash
# 校验 source: local Skill 结构与仓内相对链接
python3 -B skill-manager/scripts/verify_frozen.py --repo .

# 手动清理已退役 Skill 的空壳残留目录与失效软链（不写 Git Hook）
python3 -B skill-manager/scripts/cleanup_retired_skills.py

# 安装合并／变基后的自动退役目录清理 Hook（副作用操作）
python3 -B skill-manager/scripts/cleanup_retired_skills.py --install
```

## 独立版本下载

以下标签指向独立源码快照（仅含 `<Skill名>/`、许可与分发说明，不带整仓父提交）；`main` 分支保持最新完整仓库。

| Skill | 版本标签 |
| --- | --- |
| lookup | [lookup-v2.4.0](https://github.com/ldl8818/skills/archive/refs/tags/lookup-v2.4.0.zip)（最新 2.7.0 请直接使用 `main` 分支） |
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

各独立 Skill 目录内分别保留各自 MIT / Apache-2.0 原始许可文件。如果这套工具替你省下了折腾时间，欢迎点个 Star 支持。
