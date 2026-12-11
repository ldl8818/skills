# skills ROADMAP

> 本项目进度快照源；同一事项只留一个当前状态，历史「下一步」不构成授权。

## 当前阶段

现役可分发主干为 10 项 Skills（`check` 7.0.0、`push` 1.1.0、`ui` 5.0.0、`write` 5.0.0、`neat-freak` 4.1.0、`luobo-ppt` 1.1.0、`lookup` 2.7.0、`skill-manager` 2.11.1、`video-downloader`、`agent-cast`），旧版 `commands/` 目录已彻底退役移除。`lookup` 随包 Agent Reach 1.6.1 源码已更新至 `main@8d9ecc1`（126 文件、14 渠道／40 动作），OpenCLI 托管运行版为 2.0.3，本机 Alibaba OpenCodeReview 已升级至 `v1.14.8`。

## 进行中

- 无

## 待办

- Mac Mini 应用 `lookup` 随包 Agent Reach 新快照 `8d9ecc1`：在 `lookup/` 运行 `python3 scripts/reach.py prepare` 与 `status` 确认运行环境就绪，并按需验证各客户端新会话自然触发。
- 独立新会话中自然验证 `ui` 与 `lookup` 的 `ego-lite` 临时验收自动关闭与人工预览同空间复用。
- 在需要登录的真实平台动作中补验原绑定环境人工登录交接与原 CLI 恢复，以及 MacBook Air 跨机拉取与退役目录清理。

## 阻塞与待确认

- 无

## 最近完成

- 2026-12-11 15:50：`neat-freak` 4.1.0 合并 Khazix `main@d7d6b2b`，6 个上游安装文件已对账。Mac Mini 通过盘点脚本隔离实测、25 项定向单测与 Codex 加载检查；新会话自然触发待验。
- 2026-12-04 19:41：修复 lookup 入口守卫空跑：`install-guard` 的 `WatchPaths` 只取已存在的 `<客户端>/skills` 与 Ego 目录，去掉回退监听客户端根目录（`~/.gemini/antigravity` 等状态目录持续写入，实测守卫 30 分钟被拉起 93 次并带动系统后台项频繁登记）；新增每小时 `StartInterval` 兜底扫描，解释器固定为 Homebrew 稳定软链 `/opt/homebrew/bin/python3`（不再解析到版本化 Cellar 路径）。`test_entrypoints.py` 22 项通过，Mac Mini 已重跑 `install-guard` 部署，加载后 2 分钟观察期内未再触发（长期频率待观察）。
- 2026-12-03 22:18：定版并落地跨客户端自管 `push` Skill（`push/` 1.1.0，`source: local`，67 行自包含正文 + 异常才读的 `references/异常处置.md`）：引入静态降噪、爆炸半径+语义风险三档（T0/T1/T2）、T2 语义分组自决与可选零成本本地 `ocr delegate rule`、防循环／防假绿／防混推／1.5x 熔断门禁；彻底删除 `commands/` 目录；同步升级本机 Alibaba OpenCodeReview 至 `v1.14.8` 并更新 `check` 适配器基线。
- 2026-12-01 02:04：清除已退役 Skill 的孤儿 CI 工作流、历史版本标签、`README.md` 下载链接与 `.gitignore`／代码注释残留，不留档。
- 2026-12-01 01:16：按新模板统一本仓 `AGENTS.md`、`README.md` 与 `ROADMAP.md`（迁为 6 节轻量快照）。
- 2026-12-01 00:51：精简 `commands/push.md`（71 行 → 13 行），同步更新 `AGENTS.md` 与 `README.md` 清单（提交 `7693a7b`）。
- 2026-11-25 00:56：更新 `lookup` 随包 Agent Reach 1.6.1 完整源码至 `8d9ecc1`（126 文件对账、保留 12 项适配），MacBook Air 启用随包运行环境并实测 OpenCLI 的 X 站内搜索。
- 2026-11-21 12:13：MacBook Air 启用退役 Skill 目录自动清理 Hook，清除 `download-video`、`health`、`hunt` 空壳残留，核对 `video-downloader` 入口可读。
- 2026-11-17 08:59：修正 `check`/`ui` 验证范围规范（遵循项目 CI 政策与局部界面验证边界）。
- 2026-11-06 22:05：完成 Waza 系（70 源文件）、`neat-freak`（96 源文件）、`luobo-ppt`（114 源文件）与 `lookup` 2.6.2 整仓上游对账升级。
- 2026-10-30 22:07：完成 `ui` 4.2.1 与 `lookup` 2.6.1 浏览器任务空间生命周期收尾规范，关闭 6 个历史残留空间并补齐 20 项生命周期回归。
- 2026-10-30 14:50：`lookup` 2.6.0 新增小红书笔记原生 ego Page 执行与字段裁剪（复用 OpenCLI 注册表与错误校验）。
- 2026-10-25 19:44：`lookup` 2.4.5 确立桌面客户端内置浏览器面板选路规范与无类型门槛身份核实。
- 2026-10-25 03:03：完成 `skill-manager` 统一委派更新与飞书资源目录保护重构。
- 2026-10-24 18:53：发布 11 个独立 Skill 无父快照版本标签（含 `lookup-v2.4.0`）。

## 最近验证

- 2026-12-03 22:19：Mac Mini 验收定版 `push` Skill 1.1.0、`commands/` 彻底清理与本机 OpenCodeReview 升级至 `v1.14.8`（`8cabd573`，SHA-256 核验通过，`delegate preview`/`rule` 夹具验证通过）：`verify_frozen.py --repo .` 通过（5 项）、`check/tests` 20/20、`skill-manager/tests` 170/170、`chezmoi` `test_skills_restore` 5/5 + `test_setup` 26/26 + `test_setup_wizard` 17/17 全部通过；残留与公开红线扫描零命中，`git diff --check` 通过；`list_skills.py` 识别 `push 1.1.0`（本地），`doctor.py` 无断链；已同步至全部客户端与 `agy1`/`agy2`；MacBook Air 与新会话自然触发待验。
- 2026-12-01 02:04：Mac Mini `verify_frozen.py --repo .` 通过（4 项），`git diff --check` 通过，全仓检索残留为 0；MacBook Air 未验收。
- 2026-12-01 00:51：Mac Mini 验收主干精简与文档同步：`python3 -B skill-manager/scripts/verify_frozen.py --repo .` 通过（4 项 `source: local` Skills 结构与相对链接无误），公开红线扫描与 `git diff --check` 通过；MacBook Air 未验收。
- 2026-11-25 00:56：`lookup` Agent Reach `8d9ecc1` 126 文件完整对账、28 项回归及干净 HOME 安装／渠道检查通过；Mac Mini 随包环境准备与新会话自然触发待验。
- 2026-11-21 12:13：退役目录清理脚本在隔离仓库快进拉取、变基拉取、本地内容保护与已有 Hook 保护场景全通过。
- 2026-11-06 22:05：Mac Mini 组合回归通过（`lookup` Python 302/303、Node 91/91、`skill-manager` 与冻结 4 项结构检查通过，1 项可选依赖跳过）。
- 2026-10-30 22:07：Mac Mini 验收 20 项浏览器空间生命周期回归、真实同空间两轮复用后 lease 关闭与 85 个本地链接检查通过。
