# 各平台的规则文件、记忆和 Skill 放在哪

涉及实际加载链、写入权限和尺寸上限时，以当前官方文档与本机诊断为准。文末列有官方入口。

可按 `Claude Code`、`OpenAI Codex`、`Google Antigravity CLI` 或 `共存检查` 搜索对应小节。

## 通用原则

- 区分三类文件：人工维护的规则、Agent 自动记忆、机器生成的历史/索引。它们不能共用同一套写入规则。
- `MEMORY.md` 只是文件名，不代表跨平台语义相同。尺寸阈值必须绑定平台和文件类型。
- 规则真身可能是 CLAUDE.md、AGENTS.md、override、导入或软链；以当前工作空间声明和实际加载链为准。
- 发现多个平台目录不等于每个平台都在使用。只审当前运行平台和用户明确纳入的安装面。

## Claude Code

| 用途 | 常见路径 / 规则 |
|---|---|
| 用户指令 | `~/.claude/CLAUDE.md` |
| 项目指令 | `./CLAUDE.md`、`./.claude/CLAUDE.md`、`CLAUDE.local.md`；符合下文默认条件时读 `AGENTS.md` 或 `.claude/AGENTS.md` |
| 路径规则 | `.claude/rules/**/*.md` |
| 用户路径规则 | `~/.claude/rules/**/*.md` |
| 自动记忆 | `~/.claude/projects/<project>/memory/`（`autoMemoryDirectory` 设置可改位置） |
| 自动记忆索引 | 上述目录的 `MEMORY.md` |
| Skills | `~/.claude/skills/<name>/SKILL.md` 或项目 `.claude/skills/`；插件里的 Skill 以 `插件名:skill名` 出现 |

当前官方口径：

- CLAUDE.md 全量加载，但建议目标少于约 200 行；200 行是可读性建议。文件大小限制以当前文档为准。
- Claude 自动记忆 `MEMORY.md` 在会话启动时只加载前 200 行或 25KB（先到者）；主题文件按需读取。这个硬限制只属于 Claude 自动记忆，不适用于 Codex 生成记忆。
- 检查 Claude Code 时，从 `.claude/skills`、插件等官方位置核对实际发现结果。跨客户端共用目录可用单个 Skill 软链指向同一真身。
- Claude Code 2.1.277 起能直接读 `AGENTS.md`，但默认只在工作目录及其上级都没有 `CLAUDE.md`、`.claude/CLAUDE.md`、`CLAUDE.local.md` 时才直接读。用户级和组织级 `CLAUDE.md` 不影响这个回退。所以给一个只有 AGENTS.md 的项目新建 CLAUDE.md 或 CLAUDE.local.md，会让 Claude Code 不再读 AGENTS.md。两份都要生效时，在 CLAUDE.md 里写 `@AGENTS.md` 导入、用软链，或把设置里的 Project instructions 改成 `claude-md-and-agents-md`。更早的版本只读 CLAUDE.md。
- `AGENTS.override.md`、`AGENTS.local.md` 和 `.agents/` 下的文件 Claude Code 不读。
- 项目已经有 CLAUDE.md 或 AGENTS.md 之一，就以它为真身。哪份是真身、另一份怎么同源（导入还是软链），按项目自己的声明来，不擅自翻转，也不另建内容平行的第二份。
- `@路径` 导入相对于写它的那个文件解析，最多嵌套四层。

## OpenAI Codex

| 用途 | 常见路径 / 规则 |
|---|---|
| Codex home | `$CODEX_HOME`，默认 `~/.codex` |
| 全局指令 | `$CODEX_HOME/AGENTS.override.md`，不存在时读 `AGENTS.md` |
| 项目指令 | 从项目根到当前目录逐级找 `AGENTS.override.md`、`AGENTS.md`、配置的 fallback |
| 个人 Skills | `~/.agents/skills/<name>/SKILL.md`（Agent Skills 通用目录） |
| 项目 Skills | 从当前目录到仓库根逐级的 `.agents/skills/<name>/` |
| 管理员 / 内置 Skills | `/etc/codex/skills/`；随 Codex 自带的系统 Skill |
| 插件 Skills | `$CODEX_HOME/plugins/cache/<marketplace>/<plugin>/<version>/`，以 `插件名:skill名` 出现 |

旧版本 Codex 用过 `$CODEX_HOME/skills/`，现行公开文档把用户级自装入口列为 `~/.agents/skills/`。遇到旧路径、内置目录或兼容入口时，以当前客户端的发现结果和真实路径核对重复项。

当前官方口径：项目指令链合并后默认最多 32KiB，由 `project_doc_max_bytes` 控制；越靠近当前目录的指令越晚加载。检查 override 和 fallback，不能只找根目录 AGENTS.md。

Codex 记忆默认关闭；开启后存在 `$CODEX_HOME/memories_v2/`（新装默认）或已有的 `$CODEX_HOME/memories/`。某些环境还有 rollout summaries 或 Chronicle 派生索引。这类文件由 Codex 自己生成：

- 先读当前环境给出的记忆说明；没有明确授权时只读。
- 不直接改生成的 `MEMORY.md`、`memory_summary.md`、`raw_memories.md` 或 rollout summary。
- 用户明确要求更新记忆且环境允许时，只走这个 Codex 环境规定的纠正入口，或用官方的 `/memories`、设置和 `memories.*` 配置控制记忆的生成与使用，然后等 Codex 自己重新整合。不给生成的记忆自定尺寸目标、压缩格式或项目级的检查。

发现 `TEAM_GUIDE.md`、`.agents.md` 等文件时，只有它们出现在 Codex fallback 配置中才把它们当指令文件。

## Google Antigravity CLI（`agy`）

| 用途 | 路径与加载行为 |
|---|---|
| 项目规则 | 每一级目录及其 `.agents/` 下的 `AGENTS.md`、`GEMINI.md`，以及 `.agents/rules/*.md` |
| 全局规则 | `~/.gemini/` 和 `~/.gemini/config/` 下的 `AGENTS.md`、`GEMINI.md`，以及 `~/.gemini/config/rules/*.md`。启用的全局插件可从 `~/.gemini/config/plugins/<plugin>/rules/` 加载规则 |
| 项目 Skills | 每一级的 `.agents/skills/<name>/SKILL.md`，兼容旧目录 `.agent/skills/` |
| 用户 Skills | App 与 CLI 共用 `~/.gemini/config/skills/`。CLI 额外读取 `~/.gemini/antigravity-cli/skills/` 和 `~/.gemini/skills/`，这两处优先于其他来源的同名 Skill，且不会被 manifest 的 `exclude` 屏蔽 |
| CLI 设置 | `~/.gemini/antigravity-cli/settings.json` 只保存偏离默认值的设置。用 `/config` 查看实际值 |
| 会话资料 | CLI 的会话产物和 `.system_generated/logs/` 日志位于 `~/.gemini/antigravity-cli/brain/<conversationId>/`。App 与 IDE 分别使用 `~/.gemini/antigravity/brain/` 和 `~/.gemini/antigravity-ide/brain/` |

**查找范围。** 项目规则与 Skills 都从工作区目录逐级向上查到仓库根。工作区包括启动 `agy` 的目录和额外添加的目录。非 Git 工作区只查本级。命中的规则会累加，项目约定以 `AGENTS.md` 为真源时应沿用这一份，避免重复加载相同内容。

**规则排障。** `.agents/rules/` 默认只扫直接子级的 `.md`。嵌套规则通过 `.agents/rules.json` 显式登记。模块规则缺少 frontmatter 或 `trigger` 无效时会被静默忽略。`always_on` 常驻，`model_decision` 按任务加载，`glob` 按文件匹配，CLI 不支持用 `@` 调用 `manual` 规则。

**两类预算。** 规则文件内联引用展开后超过 24,000 字节才截断。全局规则和 `always_on` 共用 20,000 token，超限时较大的规则先降为按需读取的指针。Skill 的名称、路径和描述与自定义子 Agent、工作流及 MCP 工具共用另一份 20,000 token 定制预算，超限时较大的 Skill 可只保留名称。预加载的 `SKILL.md` 正文上限为 24,000 字节。按需加载时，每次读文件最多返回 800 行或 45 KiB，以先到者为准。

**核对实际加载。** `/context` 的 System files 显示检测到的规则路径，可配合 `/rules` 查看。`/skills` 可看 Skill 的来源、描述和路径，变更后用 `/skills reload` 刷新。使用外部多账号包装器时，按目标进程的 `HOME` 核对规则、软链真身和同名优先级。

**持久化经验。** 经用户授权后，`/learn` 可从会话或指定经验中提出规则或 Skill 更新，优先修订已有条目。提案经用户批准后才写入。会话日志和自动生成的索引按只读资料处理。

## 其他 Agent Skills 平台（GitHub Copilot、Qoder、Kimi Code、iFlow、CodeBuddy、Cursor 等）

其他兼容 Agent Skills 标准的平台按以下方式核对。

1. **规则文件**：GitHub Copilot 项目先检查 `.github/copilot-instructions.md` 和 `.github/instructions/`，仍以当前宿主实际加载链为准。在项目根和上级目录找 `AGENTS.md`（跨平台事实标准）、`CLAUDE.md`，以及平台专属形态（如 `.cursor/rules/`、`.cursorrules`、平台设置里的项目指令）。哪份实际被加载，以当前平台文档和诊断入口为准，不猜。
2. **三分法归类**：把发现的每个知识文件归入三类之一——人工维护的规则、Agent 自动记忆、机器生成的历史/索引。归类不明时按机器生成处理（最保守）。
3. **记忆边界**：未知平台的记忆机制找不到官方控制面时默认只读；不把任何其他平台的尺寸阈值或写入规则套过来。
4. **降级用法**：宿主不支持 Agent Skills 时本 skill 仍可用——把 SKILL.md 全文作为规则文件或对话指令交给 Agent，references 内容按需跟进；执行边界不变。

## 共存检查

1. 列出实际存在的平台目录（含通用目录 `~/.agents/skills` 和项目 `.agents/skills`）和 skill realpath。
2. 核对同名 skill 是否软链到同一真身、复制安装、或由更高优先级版本覆盖。
3. 只改权威真身；复制安装需要明确同步机制，不能假设会自动更新。
4. 软链在 Windows 或受限环境可能不可用，允许项目采用导入或生成镜像，只要现场规则明确且有一致性门禁。
5. 验证加载而不是只验证文件存在：使用平台提供的 instruction/skill list、`/memory`、status 或等价诊断入口。

## 官方复核入口

- Agent Skills specification: <https://agentskills.io/specification>
- Agent Skills 兼容产品名录: <https://agentskills.io/clients>
- Claude Code memory and CLAUDE.md: <https://code.claude.com/docs/en/memory>
- Claude Code skills: <https://code.claude.com/docs/en/skills>
- OpenAI Codex AGENTS.md: <https://learn.chatgpt.com/docs/agent-configuration/agents-md>
- OpenAI Codex skills: <https://learn.chatgpt.com/docs/build-skills>
- OpenAI Codex Memories: <https://learn.chatgpt.com/docs/customization/memories>
- Google Antigravity 规则：[Rules](https://antigravity.google/docs/rules/)
- Google Antigravity Skill 查找、优先级和限额：[Customization discovery](https://antigravity.google/docs/customization-discovery/)、[Agent skills](https://antigravity.google/docs/skills/)
- Google Antigravity CLI 设置与会话路径：[Settings](https://antigravity.google/docs/settings/)、[Hooks](https://antigravity.google/docs/hooks/)
- Google Antigravity CLI 上下文与持久化：[`/context`](https://antigravity.google/docs/cli/commands/context/)、[`/learn`](https://antigravity.google/docs/commands/learn/)
