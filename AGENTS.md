# AGENTS.md

本仓库公开发布在 `github.com/ldl8818/skills`，按独立 Skill 分发，面向所有本地 AI Agent 共用（`CLAUDE.md` 单跳指向本文件）。全局偏好与通用 Git 规则遵循用户级配置，本文件仅规定本仓特有的目录边界、公开内容红线、Skill 路由／冻结维护规范与验收标准。

## 仓库结构

| 路径 | 职责与内容 | 维护约束 |
| --- | --- | --- |
| `README.md` | 人类阅读入口：Skill 清单、退役清理、独立版本标签与命令说明 | 变更 Skill 清单或分发入口时同步更新 |
| `ROADMAP.md` | 施工与接力状态 | 版本现状、待办与验证历史只留于此，不写入 `AGENTS.md` |
| `<Skill名>/` | 独立 Skill 目录（含 `SKILL.md`、`README.md`、脚本与测试） | 各自独立分发，按需读取对应子目录文档 |
| `commands/` | 显式调用的普通命令文档（如 [push.md](commands/push.md)） | 与独立 Skills 分开维护，不加入 Skill 自动发现 |
| `self-improving/` | Doraemon 跨 Agent 自我进化记忆系统公开源码与文档 | 含新机引导 `mac-environment-migration/`，修改子目录同时遵守 [子目录 AGENTS.md](self-improving/mac-environment-migration/AGENTS.md) |
| `skill-manager/` | Skill 生命周期管理、退役清理与冻结自检脚本 | 冻结／第三方更新先读 [冻结版本维护](skill-manager/references/冻结版本维护.md) |

## 常用命令与验证

执行前必须区分只读检查命令与写入本机状态／安装 Hook 的副作用命令。

| 场景 | 命令（在仓库根目录执行） | 性质 | 完成判据 |
| --- | --- | --- | --- |
| 运行 `self-improving` 完整单测 | `cd self-improving && PYTHONPATH=src python3 -m unittest discover -s tests` | 只读 | 全部测试通过；局部改动可按影响选跑对应测试 |
| 校验 `source: local` Skill 结构与链接 | `python3 skill-manager/scripts/verify_frozen.py --repo .` | 只读 | `check`、`ui`、`write`、`neat-freak` 结构与相对链接校验通过 |
| 刷新记忆知识索引／诊断 Hook 接线 | `cd self-improving/src && python3 -m self_improving sync` ／ `doctor` | 副作用（`sync` 写索引） | 仅在知识索引输入变化时跑 `sync`；只读审计不得运行 `sync` |
| 清理已退役 Skill 残留目录 | `python3 skill-manager/scripts/cleanup_retired_skills.py`（加 `--install` 装 Git Hook） | 副作用（删退役空壳／软链） | 仅清理无跟踪文件的退役缓存目录与失效软链 |

## Skill 开发与维护规范

- **路由字段单源与原文保真**：
  - `description` 是实际路由上下文：有 GitHub 上游的 Skill 必须完整同步选定通道的上游原文，不得以本地摘要替换；中文展示说明放 `metadata.zh_description`；无上游 Skill 自行维护描述。
  - 独立 Skill 的 frontmatter 同时维护 `when_to_use` 与 `dispatch_intent`；上游已有字段必须完整保留原文，不得翻译、删减、重排、改写或添加限定；本地触发词可在合适条目间增补并分别核对，字段用途与验收见 [skill-manager 路由字段](skill-manager/SKILL.md#路由字段)。
  - 技能名称 `lookup` 在标题、说明及中文文案中统一使用小写；代码标识符与引用原文保持原格式。
- **冻结与自管 Skill 维护**：更新第三方或 `update_policy: frozen` Skill 时，必须按完整上游快照与本地差异合并，保留许可与来源信息，不得以摘录、升版、相同 commit 或测试通过代替完整性验收（详见 [冻结版本维护](skill-manager/references/冻结版本维护.md)）。已转为 `source: local` 的自管 Skill（`check`、`ui`、`write`、`neat-freak`）按 `skill-manager/scripts/verify_frozen.py` 核对结构与相对链接。
- **`self-improving`（Doraemon）开发与文档归属**：
  - 对外名称统一为 **Doraemon 跨 Agent 自我进化记忆系统**，程序包名、命令与目录保持 `self-improving`。Python 源码在 `self-improving/src/self_improving/`，源码 CLI 从 `self-improving/src/` 执行。
  - 升版本必须同步更新 `self-improving/src/self_improving/__init__.py`、`self-improving/pyproject.toml`、`self-improving/SKILL.md` frontmatter 与 `self-improving/CHANGELOG.md`（测试动态引用 `__version__`）；升版使旧版事件契约验收失效，须由真实 Claude／Codex 新会话补齐。
  - Hook 拒绝先核对原始命令，不凭拒绝提示推断发生记忆审批；边界见 [hooks.md](self-improving/docs/hooks.md)。
  - `self-improving/docs/` 仅放现役教程、排错、参考与架构文档（中文文件名，产品与工具约定入口保持原名，沿用平铺结构）；完成的计划与全文档案不新增到公开仓，值得公开的设计决策提炼进架构文档「设计取舍」。
  - `self-improving` 文档同步范围：架构／Hook／安全变更核对 [architecture-zh.md](self-improving/docs/architecture-zh.md)（实质修改递增 `VX.Y.Z`）、[hooks.md](self-improving/docs/hooks.md) 与 [troubleshooting-zh.md](self-improving/docs/troubleshooting-zh.md)；安装／命令／路由变更核对 [self-improving/README.md](self-improving/README.md)、[self-improving/SKILL.md](self-improving/SKILL.md) 与 [quickstart-zh.md](self-improving/docs/quickstart-zh.md)；仓库导航变更核对根 [README.md](README.md)；新机引导变更核对 `self-improving/mac-environment-migration/`。

## 公开内容与安全红线

- **严禁私人数据入库**：不得写入真实记忆、纠错、`.learnings/` 内容、本机用户名绝对路径、凭据、真实会话或 transcript；示例与测试数据必须使用合成值。私人记忆以 `~/.config/self-improving/config.json` 的 `memory_root` 为准，绝不复制进本仓。
- **公开提交前红线词表扫描**：新增或修改公开文档前，必须扫描本次新增内容中的本机用户路径、身份词与凭据，并核对个人隐私红线词表模式；命中即不得提交，无法读取词表时必须说明缺失验证。私人词表、身份词与项目代号不得写入公开规则或 CI。
- **禁止 Obsidian 双链与私人路径**：本仓任何文档与规则不得出现 Obsidian 双链或指向私人记忆库的本地绝对路径。

## 改动验收标准

| 改动类型 | 必须执行的验收动作 |
| --- | --- |
| 代码、Hook 或路由／授权规则 | 运行对应自动测试；修改授权、路由、执行或验收行为（含 Markdown）时核对直接引用并执行定向场景验证 |
| 安装、迁移或首次使用路径 | 除自动测试外，在干净 HOME／环境按文档实跑受影响流程，失败必须修正代码或文档；模拟检查不替代真实客户端或新机验收 |
| 纯措辞、排版或文档结构 | 读回受影响文件，完成公开红线扫描，核对仓内相对链接有效、`CLAUDE.md` 与 `AGENTS.md` 逐字节一致，且无 Obsidian 双链或私人路径泄露 |
