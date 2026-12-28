# skills 项目规范

## 项目定位与核心功能

公开发布在 `github.com/ldl8818/skills` 的可复用 AI Agent Skills 仓库，按独立 Skill 分发，面向所有本地 AI Agent 共用（`CLAUDE.md` 单跳软链指向本文件）。

- 维护自管、上游融合和跟随上游的 Skills，现役清单见 `README.md`。
- 维护自管／冻结／退役 Skill 的结构校验、上游对账及残留清理工具。

## 核心目录结构

```text
skills/
├── check/              # 风险分级代码审查（source: local）
├── push/               # 提交前三维风险分档审查、修复、验证与精确推送（source: local）
├── ui/                 # 产品 UI 创建与截图视觉精修（source: local）
├── write/              # 中英文文案起草与去 AI 味（source: local）
├── neat-freak/         # 项目收尾与文档／运行态对账（自管，按需合并上游）
├── agent-cast/         # 本机多 Agent 协作（自管，按需合并上游，含放开沙箱 exec 场景）
├── lookup/             # 联网检索、主流平台内容与浏览器统一入口
├── skill-manager/      # Skill 生命周期管理、冻结校验与退役清理脚本
├── video-downloader/   # 视频下载与多模态逐字稿预处理（跟随上游）
└── luobo-ppt/          # 原生可编辑 PPT 生成与美化（本地定制冻结）
```

## 文档入口

- 现役清单、退役清理与独立标签下载：`README.md`
- 当前进度与验证快照：`ROADMAP.md`
- 路由字段规范：`skill-manager/SKILL.md#路由字段`
- 冻结／上游合并规范：`skill-manager/references/冻结版本维护.md`

## 模块名

对话、文档、提交信息与会话标题只用下表的模块名，听到别名时换成对应模块名；新模块先入表再使用，改名时把旧名移到别名。跨模块或无法归类的会话标题用「通用」。会话标题脚本会读取本表，保留标题与表头。

| 模块名 | 别名 |
| --- | --- |
| lookup | ego-lite、OpenCLI、联网搜索 |
| agent-cast | agent-case、多 Agent 协作 |
| luobo-ppt | 萝卜 PPT、lubo PPT |
| skill-manager | Skill 更新、上游核查 |
| video-downloader | 视频下载、逐字稿 |
| neat-freak | 洁癖、项目收尾 |
| check | 代码审查 |
| push | 审查并推送 |
| ui | 视觉精修 |
| write | 润色、去 AI 味 |

## 约定与注意事项

- **路由字段单源与原文保真**：
  - `description` 为实际路由上下文：有 GitHub 上游的 Skill 必须完整同步选定通道上游原文，中文展示放 `metadata.zh_description`；无上游 Skill 自行维护。
  - 独立 Skill 的 frontmatter 同时维护 `when_to_use` 与 `dispatch_intent`；上游已有字段完整保留原文，本地触发词仅在合适条目间增补并分别核对。
  - 技能名称 `lookup` 在标题、说明及中文文案中统一小写；代码标识符与引用原文保持原格式。
- **冻结与自管 Skill 维护**：更新第三方或 `update_policy: frozen` Skill 时，按完整上游快照与本地差异合并，保留许可与来源信息，不以摘录、升版或测试通过代替完整性验收。
- **`neat-freak` 上游维护**：保持自管策略。按需合并 Khazix `main`，用 `audit_upstream.py --repo . --skill neat-freak --upstream <上游检出目录>` 对账，保留轻量收尾、授权范围和部署证据判定。
- **`lookup` 搜索路由单源**：搜索 API 先后顺序只在 `lookup/scripts/search_routes.py` 定义，MCP `search_web` 与 `multi` 由它派生；文档与架构图源（`lookup/assets/src/`）中的路由链带 `search-route` 隐藏标记，由 `lookup/tests/test_search_routes_contract.py` 校验。改顺序先改该模块、再同步全部标记行并重渲染架构图，不在 MCP 或文档里另写顺序。
- **`lookup` 架构图随版本更新**：每次改 `lookup/SKILL.md` 的版本号，先按本次改动核对 `lookup/assets/src/` 两张图的内容，再在 `lookup/` 运行 `node assets/src/render.mjs`（版本号自动填入）并看图确认。`lookup/tests/test_diagrams.py` 与 `selftest.sh` 会拦下过期的图；图中不写第三方版本号、命令数和测试数。
- **`lookup` 平台能力单源**：MCP 开放哪些平台动作、筛选参数和上限，只在 `lookup/scripts/platform_routes.py` 定义；本地 Skill 新增只读动作时，在该表开放或于 `LOCAL_ONLY` 写明理由；上游新增的动作默认不开放，由 `selftest.sh` 与升级结果列出待定项。不在 `lookup_mcp.py` 另写平台清单。
- **`lookup` 的 OpenCLI 定制只进中间层**：不改、不复制上游文件，不写补丁；全部放 `lookup/adapters/<site>/lookup.js`，写法与检查命令见 `lookup/references/opencli-windows.md#中间层适配`。代码与文档不按 OpenCLI 具体版本号分支或计数。
- **`lookup` 需要页面的 OpenCLI 命令只在自有 Space 内执行**：由 `lookup/scripts/opencli-space.mjs` 与 runner 强制，`lookup/tests/test_opencli_space.mjs` 会检查有没有脚本绕开；不新增经扩展开窗口、指定 CDP 地址或按版本号放行的旁路。
- **改动验收分层**：代码、Hook 或路由变更须跑对应单测与定向场景验证；安装／迁移路径须在干净 HOME 实跑受影响流程；纯文档变更须完成公开红线扫描、相对链接核对与 `CLAUDE.md` 软链检查。

## 项目红线

- **严禁私人数据入库**：不得写入真实记忆、纠错、本机用户名绝对路径、凭据、真实会话或 transcript；示例与测试夹具一律使用合成值。
- **公开提交前红线扫描**：新增或修改公开文档前，必须扫描本次改动中的本机用户路径、私人身份词与凭据形态；命中即停止提交。
- **禁止 Obsidian 双链与私人路径**：本仓任何文档与规则不得出现 Obsidian 双链（`[[...]]`）或指向私人知识库的本地绝对路径。

## 常用命令与验证

日常局部改动（只读结构与相对链接校验）：

```bash
python3 -B skill-manager/scripts/verify_frozen.py --repo .
```

清理已退役 Skill 残留目录（副作用操作，需确认；加 `--install` 安装 Git Hook）：

```bash
python3 -B skill-manager/scripts/cleanup_retired_skills.py
```

跨模块核心改动或发布前（定向单测与公开红线检查）：

```bash
python3 -B -m unittest discover -s skill-manager/tests -v
rg -n '/Users/|\[\[' AGENTS.md README.md ROADMAP.md
git diff --check
```
