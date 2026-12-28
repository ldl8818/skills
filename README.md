# Skills

这是我日常在 Claude Code、Codex、Antigravity 里高频使用、一点点打磨出来的一组 AI Agent Skills。每个 Skill 独立成目录，需要哪个装哪个，自带测试和体检脚本。

如果你也在用本地 AI Agent 写代码、查资料、做内容，最推荐先看 [`lookup`](lookup/) -- 它也是这个仓库里我花心思最多的一个。

---

## [`lookup`](lookup/) -- 给 AI Agent 一个真正好用的「联网与平台入口」

用 Agent 查资料、读平台内容，很多人都有过同款抓狂时刻：装了五六个搜索和抓取 Skill，结果它们互相抢活；只想总结个视频或看篇公众号，电脑哗啦啦弹出一堆浏览器窗口；搜国内资讯全跑去英文引擎，或者绑了个搜索 API 忘了控额度，总提心吊胆怕被扣费。

`lookup`（v2.10.0）想解决的就一件事：**让你以后不用再管底层装了多少工具，直接说人话，它自己挑最便宜、最稳的那条路把真东西拿回来。**

![lookup 多通道选路与防扣费架构](lookup/assets/lookup-routing-architecture.png)

### 装上 `lookup` 之后，日常用起来是什么感觉

**刷公众号、小红书、B站、抖音、X，直接一句话交代**
不用记命令行，也不用切来切去。你可以直接跟 Agent 说：
- 「帮我找某个公众号关于多 Agent 的最新一篇文章，把原文链接发我」
- 「总结这个 B站 / YouTube 视频讲了什么，按时间点拆出来」
- 「搜一下小红书最近一周关于这个产品的真实讨论，把正文和评论整理出来」
- 「看看 X 上这两天大家对这个新工具的评价，附原帖链接」

背后它把 Agent Reach、OpenCLI（覆盖 170 多个站点）、多路全网搜索、官方文档查询和浏览器合成了**唯一入口**，不会出现几个 Skill 互相打架、上下文越跑越重的情况。

**免费通道永远排前面，绝不让你被后付费「背刺」**
微信生态先走腾讯元宝，普通国内先走 AnySearch，海外技术先走 Exa 和 Tavily，再接 Keenable、DuckDuckGo 等免 Key 通道 -- 免费 API 用完自动逐级切下一个免费通道，再接力零费用的 OpenCLI 和 `ego-lite` 浏览器。全部 9 路统一过一套通用防扣费门禁：服务端 402 硬停的渠道（AnySearch / Tavily / Exa）100% 用满免费额度、触底当期秒锁；有后付费风险的腾讯元宝和豆包则留极小安全垫硬停，绝不让你一觉醒来收到扣费账单。

**能后台静默拿结果，就不把屏幕开成浏览器瀑布**
查网页正文、扒视频字幕、核对新版技术文档，能走接口和命令行就直接静默完成，还只把你真需要的字段喂给模型，又快又省 Token。只有动态页面交互或本地开发要验收页面效果时，才会拉起浏览器，验收完自动收尾，不留一排关不完的标签页。

**网站改版不打断干活，该交给人时老老实实交给你**
以前平台前端一改版，你本来只想查条信息，Agent 却原地死磕修脚本卡住十几分钟。`lookup` 把「平时查东西」和「修工具」彻底分开 -- 日常查资料遇到改版先兜底把结果交给你，顺手提醒一句哪个通道需要修；遇到要登录或验证码，老老实实停下来交给你手动操作，不偷 Cookie，也不瞎绕限制。

**本地和云端都能用，稳得住不是两页 Prompt**
装一份不只给本地 Agent 用，一条命令还能把它变成只读 MCP 服务给其他客户端复用。背后有 **378 项 Python + 91 项 Node 离线单元测试**和一键自检脚本托底，上游工具升级时也会自动保留你的本地定制。

### `lookup` 系统全景架构

如果你想一眼看清 `lookup` 内部是怎么从多客户端接入、选路与防扣费治理，一路落到四大执行底座和运维存储层的，看这张系统分层图：

![lookup 系统全景分层架构](lookup/assets/lookup-system-architecture.png)

### 快速装上试试

```bash
# 1. 拉取仓库并复制 lookup 到共享目录
git clone https://github.com/ldl8818/skills.git
mkdir -p ~/.agents/skills
rsync -a --exclude '.DS_Store' skills/lookup/ ~/.agents/skills/lookup/

# 2. 按需软链到你的客户端（以 Claude Code / Codex 为例）
mkdir -p ~/.claude/skills ~/.codex/skills
ln -s ~/.agents/skills/lookup ~/.claude/skills/lookup
ln -s ~/.agents/skills/lookup ~/.codex/skills/lookup

# 3. 可选：配置免费搜索 Key（不配也能直接用免费通道与本地抓取）
mkdir -p ~/.config/lookup && chmod 700 ~/.config/lookup
cp ~/.agents/skills/lookup/.env.example ~/.config/lookup/search.env && chmod 600 ~/.config/lookup/search.env

# 4. 跑一遍本地自检，确认环境就绪
bash ~/.agents/skills/lookup/scripts/selftest.sh
```

想看完整架构图、支持平台清单、MCP 接入和详细配置，直接点进 [`lookup/README.md`](lookup/README.md)。

---

## 仓库里还有哪些顺手的 Skills

除了 [`lookup`](lookup/)，这里还收录了写代码、写文章、做页面、收尾和多 Agent 协作的独立 Skills。

| Skill | 维护方式 | 解决什么日常问题 |
| --- | --- | --- |
| [`lookup`](lookup/) | 上游融合 | 联网搜索、公众号 / 小红书 / X / YouTube / B站 / 抖音读取、库文档与浏览器统一入口 |
| [`check`](check/) | 自管（`source: local`） | 写完代码先过一遍风险分级审查，小改动快审，复杂变更按需接入 Alibaba OCR（见 [深入审查](check/references/深入审查.md) 与 [接入说明](check/references/open-code-review.md)） |
| [`push`](push/) | 自管（`source: local`） | 一句 `push` 串完提交前审查、修小缺陷、跑定向测试、精确提交和普通推送，不误提无关文件 |
| [`neat-freak`](neat-freak/) | 自管，按需合并 [Khazix 上游](https://github.com/KKKKhazix/khazix-skills/tree/main/neat-freak) | 收尾时核对代码、运行态、文档和规则，按授权处理记忆和临时产物，区分本地验证、部署和线上验收 |
| [`write`](write/) | 自管（`source: local`） | 写文章、技术说明和发布文案时去掉 AI 腔、保留人话质感，自带标点检查脚本 |
| [`ui`](ui/) | 自管（`source: local`） | 做页面和改版时避开千篇一律的 AI 模板脸，强调截图落地后的真实视觉验收 |
| [`skill-manager`](skill-manager/) | 自管 | 统一管自己装的所有 Skills：盘点、查来源、查更新、启停、定版和自检 |
| [`video-downloader`](video-downloader/) | 跟随上游 | 把抖音、B站、YouTube、小红书等视频拆成字幕、逐字稿和关键帧素材（来源 `kangarooking/kangarooking-skills`） |
| [`agent-cast`](agent-cast/) | 自管，按需合并 [Khazix 上游](https://github.com/KKKKhazix/khazix-skills/tree/main/agent-cast) | 调用本机的其他 AI 助手独立出方案、评审、沙箱派工或放开沙箱直接执行 |
| [`luobo-ppt`](luobo-ppt/) | 本地定制冻结 | 直接生成和美化原生可编辑 PPT，支持自定义模板与原生图表 |

> `health`、`hunt` 与 `think` 已从现役主干退役（历史标签仍保留）；`check`、`ui`、`write`、`neat-freak` 保留原 MIT 许可（`check` 另保留 Alibaba 接入材料的 Apache-2.0 许可）。冻结版上游合并规范见 [冻结版本维护](skill-manager/references/冻结版本维护.md)。

---

## 仓库维护命令

运行前提：Python 3（部分 Skill 如 `lookup`、`luobo-ppt`、`video-downloader` 按需依赖 Node.js 或独立工具，详见各自 `README.md`）。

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
| lookup | [lookup-v2.8.0](https://github.com/ldl8818/skills/archive/refs/tags/lookup-v2.8.0.zip) |
| check | [check-v6.1.0](https://github.com/ldl8818/skills/archive/refs/tags/check-v6.1.0.zip) |
| neat-freak | [neat-freak-v3.1.0](https://github.com/ldl8818/skills/archive/refs/tags/neat-freak-v3.1.0.zip)（历史快照） |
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
