# Skills

可复用的个人 AI Agent Skills 与显式命令仓库，公开发布在 `github.com/ldl8818/skills`，按独立 Skill 分发，不提供整仓 plugin mirror 或 Desktop bundle。

> 仓库开发规则、公开内容红线与验收标准见 [AGENTS.md](AGENTS.md)，施工与接力状态见 [ROADMAP.md](ROADMAP.md)。

## 现役 Skills 清单

每个 Skill 的依赖、安装与验证命令以其目录内 `README.md` 与 `SKILL.md` 为准。

| Skill | 维护方式 | 用途 |
| --- | --- | --- |
| [`neat-freak`](neat-freak/) | 自管（`source: local`） | 项目收尾与交接对账：同步代码、运行态、文档、规则与任务残留 |
| [`check`](check/) | 自管（`source: local`） | 风险分级代码审查：精简本地审查清单为主干，复杂业务按需接入 Alibaba OCR（详见 [深入审查](check/references/深入审查.md) 与 [接入说明](check/references/open-code-review.md)） |
| [`ui`](ui/) | 自管（`source: local`） | 产品界面创建、反 AI 审美禁令与真实渲染验收 |
| [`write`](write/) | 自管（`source: local`） | 中英文文案起草、改写与去 AI 味，内置标点检查脚本 |
| [`lookup`](lookup/) | 上游融合 | 融合 Agent Reach 与 OpenCLI 能力的联网检索与浏览器统一入口 |
| [`self-improving`](self-improving/) | 公开程序／私人记忆分离 | Doraemon 跨 Agent 自我进化记忆系统（Claude Code 与 Codex 共用） |
| [`skill-manager`](skill-manager/) | 自管 | Skill 的列出、溯源、查更新、更新、启停、定版本、自检与归档删除 |
| [`video-downloader`](video-downloader/) | 跟随上游 | 下载或打开视频并提取字幕、转写与视觉关键帧，生成 `multimodal_transcript.md`（来源 `kangarooking/kangarooking-skills`） |
| [`luobo-ppt`](luobo-ppt/) | 本地定制冻结 | 生成与美化可编辑原生 PPT，支持模板、品牌规范与原生图表 |

> 原衍生 Skill 中 `health`、`hunt`、`think` 已从现役主干退役（历史标签仍保留）；`check`、`ui`、`write`、`neat-freak` 保留原 MIT 许可（`check` 另保留 Alibaba 接入材料的 Apache-2.0 许可及双来源历史）。冻结版上游合并规范见 [冻结版本维护](skill-manager/references/冻结版本维护.md)。

## 退役目录清理

### 1. 手动执行一次清理（不修改 Git Hook）

```sh
python3 skill-manager/scripts/cleanup_retired_skills.py
```

### 2. 安装自动清理 Hook（副作用：写入克隆 Git Hook）

```sh
python3 skill-manager/scripts/cleanup_retired_skills.py --install
```

合并或变基完成后，脚本自动清理仅剩 Finder／Python 缓存的退役 Skill 目录，并移除 `~/.agents/skills/` 与各客户端 `skills/` 下指向本克隆退役目录的失效软链；存在受 Git 跟踪文件、实体目录或指向其他仓库的软链时会保留，安装也会保留克隆已有同名 Hook。

## 独立版本下载

以下标签指向独立源码快照（仅含 `<Skill名>/`、许可与分发说明，不带整仓父提交）；`main` 保存完整仓库。已发布标签保持固定，更新时先按各 Skill 版本规则登记再打新标签。

| Skill | 版本标签 |
| --- | --- |
| check | [check-v6.1.0](https://github.com/ldl8818/skills/archive/refs/tags/check-v6.1.0.zip) |
| health（已退役） | [health-v4.1.0](https://github.com/ldl8818/skills/archive/refs/tags/health-v4.1.0.zip) |
| hunt（已退役） | [hunt-v4.3.1](https://github.com/ldl8818/skills/archive/refs/tags/hunt-v4.3.1.zip) |
| lookup | [lookup-v2.4.0](https://github.com/ldl8818/skills/archive/refs/tags/lookup-v2.4.0.zip) |
| luobo-ppt | [luobo-ppt-v1.0.1](https://github.com/ldl8818/skills/archive/refs/tags/luobo-ppt-v1.0.1.zip) |
| neat-freak | [neat-freak-v3.1.0](https://github.com/ldl8818/skills/archive/refs/tags/neat-freak-v3.1.0.zip) |
| self-improving | [self-improving-v3.1.3](https://github.com/ldl8818/skills/archive/refs/tags/self-improving-v3.1.3.zip) |
| skill-manager | [skill-manager-v2.10.0](https://github.com/ldl8818/skills/archive/refs/tags/skill-manager-v2.10.0.zip) |
| think（已退役） | [think-waza-v3.40.0](https://github.com/ldl8818/skills/archive/refs/tags/think-waza-v3.40.0.zip) |
| ui | [ui-v4.1.0](https://github.com/ldl8818/skills/archive/refs/tags/ui-v4.1.0.zip) |
| write | [write-v4.2.0](https://github.com/ldl8818/skills/archive/refs/tags/write-v4.2.0.zip) |

- `think` 沿用已登记的 Waza 原版基线版本；`video-downloader` 跟随上游主分支，暂不建独立数字标签；早期曾下载过指向整仓提交的 `lookup-v2.3.1` 归档请改用独立包。
- 跨目录来源链接、外部工具与跨 Skill 协作前提见下载包根目录说明；源码分发、隔离检查与真实客户端验收分别判断。

## 显式命令

`commands/` 保存显式调用的普通命令文档，不注册为 Skill：

- [push](commands/push.md)：由主 Agent 直接完成提交与推送（不委派子 Agent），按风险分级检查并复用等价验证；覆盖普通 push、已授权直接合并及交付清理，不默认等待远端 CI。
- **客户端调用入口**：Claude Code 与 WorkBuddy 输入 `/push`，Codex CLI／IDE／桌面输入「执行push」（通过 chezmoi 单跳链接至 `~/.claude/commands/push.md`、`~/.agents/commands/push.md`、`~/.workbuddy-ai/commands/push.md`）。[Codex 自定义 prompts](https://developers.openai.com/codex/custom-prompts/) 已弃用（本机 CLI `0.154.0` 实测不识别 `/prompts:push`）；Claude Code 的 [commands Markdown 格式](https://code.claude.com/docs/en/skills#where-skills-live) 仍受支持。
