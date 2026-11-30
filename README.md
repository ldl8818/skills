# Skills

可复用的个人 AI Agent Skills 与显式命令仓库，公开发布在 `github.com/ldl8818/skills`，按独立 Skill 分发，不提供整仓 plugin mirror 或 Desktop bundle。

## 核心功能

现役 Skills 清单（各 Skill 的依赖、安装与验证以其目录内 `README.md` 与 `SKILL.md` 为准）：

| Skill | 维护方式 | 用途 |
| --- | --- | --- |
| [`neat-freak`](neat-freak/) | 自管（`source: local`） | 项目收尾与交接对账：同步代码、运行态、文档、规则与任务残留 |
| [`check`](check/) | 自管（`source: local`） | 风险分级代码审查：精简本地审查清单为主干，复杂业务按需接入 Alibaba OCR（见 [深入审查](check/references/深入审查.md) 与 [接入说明](check/references/open-code-review.md)） |
| [`ui`](ui/) | 自管（`source: local`） | 产品界面创建、反 AI 审美禁令与真实渲染验收 |
| [`write`](write/) | 自管（`source: local`） | 中英文文案起草、改写与去 AI 味，内置标点检查脚本 |
| [`lookup`](lookup/) | 上游融合 | 融合 Agent Reach 与 OpenCLI 能力的联网检索与浏览器统一入口 |
| [`skill-manager`](skill-manager/) | 自管 | Skill 的列出、溯源、查更新、更新、启停、定版本、自检与归档删除 |
| [`video-downloader`](video-downloader/) | 跟随上游 | 下载或打开视频并提取字幕、转写与视觉关键帧，生成 `multimodal_transcript.md`（来源 `kangarooking/kangarooking-skills`） |
| [`luobo-ppt`](luobo-ppt/) | 本地定制冻结 | 生成与美化可编辑原生 PPT，支持模板、品牌规范与原生图表 |

> `health`、`hunt`、`think` 与 `self-improving` 已从现役主干退役（历史标签仍保留）；`check`、`ui`、`write`、`neat-freak` 保留原 MIT 许可（`check` 另保留 Alibaba 接入材料的 Apache-2.0 许可）。冻结版上游合并规范见 [冻结版本维护](skill-manager/references/冻结版本维护.md)。

## 快速开始

运行前提：Python 3（部分 Skill 如 `lookup`、`luobo-ppt`、`video-downloader` 需 Node.js 或独立工具依赖，详见各自 `README.md`）。

```bash
# 校验 source: local Skill 结构与仓内相对链接
python3 -B skill-manager/scripts/verify_frozen.py --repo .

# 手动清理已退役 Skill 的空壳残留目录与失效软链（不写 Git Hook）
python3 -B skill-manager/scripts/cleanup_retired_skills.py

# 安装合并／变基后的自动退役目录清理 Hook（副作用操作）
python3 -B skill-manager/scripts/cleanup_retired_skills.py --install
```

## 使用说明

### 独立版本下载

以下标签指向独立源码快照（仅含 `<Skill名>/`、许可与分发说明，不带整仓父提交）；`main` 保存完整仓库。

| Skill | 版本标签 |
| --- | --- |
| check | [check-v6.1.0](https://github.com/ldl8818/skills/archive/refs/tags/check-v6.1.0.zip) |
| health（已退役） | [health-v4.1.0](https://github.com/ldl8818/skills/archive/refs/tags/health-v4.1.0.zip) |
| hunt（已退役） | [hunt-v4.3.1](https://github.com/ldl8818/skills/archive/refs/tags/hunt-v4.3.1.zip) |
| lookup | [lookup-v2.4.0](https://github.com/ldl8818/skills/archive/refs/tags/lookup-v2.4.0.zip) |
| luobo-ppt | [luobo-ppt-v1.0.1](https://github.com/ldl8818/skills/archive/refs/tags/luobo-ppt-v1.0.1.zip) |
| neat-freak | [neat-freak-v3.1.0](https://github.com/ldl8818/skills/archive/refs/tags/neat-freak-v3.1.0.zip) |
| self-improving（已退役） | [self-improving-v3.1.3](https://github.com/ldl8818/skills/archive/refs/tags/self-improving-v3.1.3.zip) |
| skill-manager | [skill-manager-v2.10.0](https://github.com/ldl8818/skills/archive/refs/tags/skill-manager-v2.10.0.zip) |
| think（已退役） | [think-waza-v3.40.0](https://github.com/ldl8818/skills/archive/refs/tags/think-waza-v3.40.0.zip) |
| ui | [ui-v4.1.0](https://github.com/ldl8818/skills/archive/refs/tags/ui-v4.1.0.zip) |
| write | [write-v4.2.0](https://github.com/ldl8818/skills/archive/refs/tags/write-v4.2.0.zip) |

### 显式命令

`commands/` 保存显式调用的普通命令文档，不注册为 Skill：

- [push](commands/push.md)：由主 Agent 直接按精确范围提交并普通推送（不启子 Agent、不建 PR、不 force-push）。
- **客户端调用入口**：Claude Code 与 WorkBuddy 输入 `/push`，Codex CLI／IDE／桌面输入「执行push」（通过单跳软链挂载至对应客户端 `commands/push.md`）。

## 相关文档

- [项目规范与公开安全红线](AGENTS.md)
- [项目进度与验证](ROADMAP.md)
- [冻结版本维护规范](skill-manager/references/冻结版本维护.md)

## 许可证

各独立 Skill 目录内分别保留各自 MIT / Apache-2.0 原始许可文件。
