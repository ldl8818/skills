# skills ROADMAP

> 本项目进度快照源；同一事项只留一个当前状态，历史「下一步」不构成授权。

## 当前阶段

现役可分发主干为 10 项 Skills（`check` 7.0.0、`push` 1.1.0、`ui` 5.0.0、`write` 5.0.0、`neat-freak` 4.1.0、`luobo-ppt` 1.1.0、`lookup` 2.11.1（独立下载快照仍为 2.8.0）、`skill-manager` 2.11.2、`video-downloader`、`agent-cast` 0.2.0 自管），旧版 `commands/` 目录已彻底退役移除。`lookup` 随包 Agent Reach 1.6.1 源码已更新至 `main@8d9ecc1`（126 文件、14 渠道／40 动作），OpenCLI 托管运行版为 2.2.0（原版，定制由 `lookup/adapters/` 中间层提供），本机 Alibaba OpenCodeReview 已升级至 `v1.14.8`。

## 进行中

- 无

## 待办

- `lookup` 新接入页面签名的 LinkedIn、LinkedIn Learning、脉脉命令，以及 X、YouTube 与 LinkedIn 写命令，待有真实需要时补真机验证。
- MacBook Air 拉取后在 `lookup/` 运行 `python3 scripts/install-cli.py --opencli`，让系统 `opencli` 命令也走 Space。
- 下次遇到平台需要登录时，实测 `ego-login.mjs` 的打开、交接与登录后恢复。
- MacBook Air 拉取后在 `lookup/` 依次运行 `python3 scripts/upstream.py adapters install --replace` 与 `upgrade opencli`，再跑 `adapters check`；不需要合并补丁。
- 为 `lookup` 补充独立的多平台图片搜索与校验下载扩展模块（后续阶段按需实现，保持主链路零三方依赖）。
- MacBook Air 拉取后应用 `lookup` 随包 Agent Reach 1.6.2 快照 `3bf3f00`：在 `lookup/` 运行 `python3 scripts/reach.py prepare` 与 `status` 确认运行环境就绪，并按需验证各客户端新会话自然触发。
- 独立新会话中自然验证 `ui` 与 `lookup` 的 `ego-lite` 临时验收自动关闭与人工预览同空间复用。
- 在需要登录的真实平台动作中补验原绑定环境人工登录交接与原 CLI 恢复，以及 MacBook Air 跨机拉取与退役目录清理。

## 阻塞与待确认

- 无

## 最近完成

- 2027-01-01 20:01：`lookup` Bridge 巡检可在同一轮拉起未运行的 OpenCLI daemon 并打开没有运行的 ego-lite（常见于电脑重启后），恢复后不发卡：只有 19825 端口拒绝连接（`daemon_refused`）才拉起，只启动托管版本，同一轮只记一次恢复，与重开浏览器共用冷却、次数上限和熔断。ego-lite 正在运行或有任务占用时不动它，记 `daemon_started`，只通知一次、不熔断，由连续两轮断连流程接手；打开后仍未恢复原绑定则熔断并通知。
- 2027-01-01 17:57：`lookup` 修复抖音搜索和小红书读取。抖音视频标签页变成空白页，中间层改读综合搜索页，只取带时长的视频，跳过 AI 回答与相关搜索；4 个通用词均有相关结果，作品正文与评论可读。小红书搜索返回的 `/search_result/` 链接此前被 MCP 拒绝，现可直接读正文和评论。适配器 30 项、MCP 63 项及路由合约测试通过。
- 2027-01-01 17:39：`lookup` 入口守卫覆盖 Hermes 默认目录、DeepSeek Harness、Kimi Code 和 Grok，后三者复用共享入口。Mac mini 已保留中文服务名并重新加载，归档两个独立入口。37 项定向测试通过，Hermes 清单、DeepSeek Harness 随包发现程序和 Kimi Code 的 ACP 命令清单均只发现 `lookup`。Grok 仅在隔离 HOME 模拟后装与重复注册。
- 2026-12-28 23:45：`lookup` 2.11.1：修复 YouTube 观看历史等 27 条命令因取出 Cookie 被 ego 拒绝而失败，改由页面自己填写登录令牌，`adapters check` 新增 `unsigned` 列出漏接命令；修复命令前带 `--` 时绕过 Space、升级后真实请求超时跳过回退、参数里出现站点名误触发该站点检查、审查期间重新部署适配文件被当成用户改动。MCP 改为按站点排队、最多三个站点并行，Space 与 Cookie 类失败给出明确原因和下一步；抖音缺失计数写成空值并保留真实的 0。同时合并重复的缓存、错误码与自动更新判断。
- 2026-12-28 21:55：`lookup` 2.11.0：需要页面的 OpenCLI 站点命令全部改在 `ego-lite` 的自有 Space 内执行，沿用已登录账号，用完只关该 Space，不再经扩展弹出临时窗口；不需要页面的仍直接取。规则由 `scripts/opencli-space.mjs` 与 runner 强制，`opencli browser` 与调用者指定的 CDP 地址一律拒绝；人工登录改用 `scripts/ego-login.mjs`。去掉全部按 OpenCLI 版本号放行的判断，改由命令合约、中间层核对与真实请求决定；唯一例外是托管更新遇到大版本只提醒，由用户发起；旧的单平台原生加速实现退役。新增 `install-cli.py --opencli`，让系统 `opencli` 命令也走同一入口。两张架构图统一由 `assets/src/render.mjs` 渲染，版本或图源变化后未重画会被测试与自检拦下。
- 2026-12-28 21:30：`lookup` 2.10.0：托管 OpenCLI 由 2.0.3 升级至 2.2.0，并把全部定制改为中间层：`adapters/` 在外面扩展 30 条上游命令，不改、不复制上游文件，原有整文件副本与全部补丁退役。升级流程新增三道保险：中间层未生效即报错、上游改动到相关片段时列出命令并停在原版本、切换后真实请求退化自动回退且不再重试该版本。删除近万行的上游文件与命令台账，改为只核对 lookup 用到的命令；上游新增动作默认不开放、只作提示。同时修复 X 搜索被满意度卡片打断、小红书筛选、YouTube 后台字幕与 B站课程行报错；MCP 新增抖音评论与 B站时间筛选。
- 2026-12-28 18:30：`lookup` 2.9.0 对齐 MCP 与本地 Skill：新增 `scripts/platform_routes.py` 作为平台动作、筛选、上限与不开放理由的唯一来源，MCP 白名单、参数与能力清单由其派生；补齐 X 最新排序、长文与评论、多平台筛选／翻页、`get_trending`、长文续读、短链展开、`search_web` 时间／域名筛选与 `multi` 聚合；`lookup-mcp.py` 在脚本变化后自动加载并通知客户端，加载失败保留上一可用版本。未发布独立快照。
- 2026-12-22 14:18：`lookup` 新增抖音分享与长文读取闭环：新增纯解析模块 `scripts/douyin_share.py`（支持链接／`m.douyin.com`／`v.douyin.com` 短链／粘贴分享文案与防插符纯口令，纯口令不外发、不盲搜）、只读浏览器适配器 `adapters/douyin/lookup-read.js`（支持文章页块级正文提取、详情 Markdown／视频元数据读取与综合搜索标题候选，兼容 `www-hj.douyin.com` 双活网关、北京时间格式化与 `secsdk` 等待／异常兜底）及本地 CLI `scripts/douyin_read.py`（含 `--login` 登录交接与显式 `--tikhub` 付费口令查询）；同步接入 MCP `read_url`（含 `douyin_discover`）与 `read_media`、文档和离线回归测试。
- 2026-12-22 14:12：`skill-manager` 2.11.2 解耦所有权判定与上游参考坐标：`_source_of()` 固定优先级为 `update_policy: frozen` > `source: local` > `github_url` > `unknown`，`_apply_lock()` 不再以 `.skill-lock.json` 旧记录覆盖显式 `local`/`frozen`，`update_skill.py` 拦截 `source: local` 自动覆盖；统一为 `agent-cast` 与 `neat-freak` 补齐 `github_url` 和 `github_ref: main` 作为按需合并上游的参考坐标，消除 `check` 误报。

- 2026-12-19 17:55：`agent-cast` 0.2.0 转为自管（`source: local`，按需合并 Khazix 上游，保留 `d7d6b2b` 来源与 MIT 许可）：`cast.py` 权限模型由 2 档扩为 `read` / `write` / `full` 三档，新增 `scenes/exec.md`「直接执行」场景，支持 Codex `sandbox_mode="danger-full-access"`、Claude Code `bypassPermissions` 与原地脏目录修改，同时保留不乱提交、`AGENT_CAST_ACTIVE=1` 防套娃／EasyInput 静默与续聊。

- 2026-12-15 18:05：更新 `lookup` 随包 Agent Reach 至 1.6.2 正式版 `3bf3f00`（较 `8d9ecc1` 仅版本号、CHANGELOG、CI 与发版验收清单 5 个文件变化，126 文件对账、12 项适配锚点未受影响）；`test_total_update` 隔离安装用例改为离线（本地合成上游 + `GIT_ALLOW_PROTOCOL=file`），不再随 Agent Reach 上游前进而失败。
- 2026-12-15 17:55：发布 `lookup` 2.8.0 独立源码快照：标签 `lookup-v2.8.0`（来源提交 `13ff74e`，`lookup/` 树与源提交字节一致）与 GitHub Release，根 README 下载链接同步；发布前修复 `selftest.sh` 在缺少路由契约测试时误判失败的回归。
- 2026-12-15 17:40：`lookup` 搜索路由改为单源：新增 `scripts/search_routes.py` 作为搜索 API 先后顺序唯一来源，MCP `search_web` 的降级链、工具描述与能力矩阵及 `multi` 分组均由其派生（MCP 海外链接入 Keenable／DuckDuckGo 免 Key 引擎、移除与文档不符的豆包；免 Key 引擎结果未知时继续下一路）；SKILL、search-routing、README、weixin-article、platform-routing 的路由链加 `search-route` 隐藏标记，由 `tests/test_search_routes_contract.py` 与 `selftest.sh` 默认模式校验；路由架构图升级 2.8.0 并随仓保存 HTML 源 `assets/src/`。
- 2026-12-15 15:25：`lookup` 2.8.0 借鉴重构三项纯标准库搜索能力：新增 `search_ratelimit.py`（SQLite WAL 跨进程 Host 频控、429 钳制冷却、验证码检测与安全重定向，预留 `curl_cffi` 可选传输扩展点）、`search_results.py`（Bing／Yahoo／DDG 跳转链解包、规范化 URL 跨源去重、精简视图投影与原子本地归档按 ID 零开销回读）、`search_keyless.py`（`keenable`/`ddg`/`bing`/`wikipedia` 免 Key 通道，带 Key Keenable 按月免费额计数并在 `usage.paid=true` 时永久熔断）；`quota_guard.py` 补 `utc_hour` 周期与 `paid_detected` 永久熔断结算；`web-search.py` 新增 `multi` 并发搜索、`read` 本地回读与 `cooldown` 管理命令。
- 2026-12-11 15:50：`neat-freak` 4.1.0 合并 Khazix `main@d7d6b2b`，6 个上游安装文件已对账。Mac Mini 通过盘点脚本隔离实测、25 项定向单测与 Codex 加载检查；新会话自然触发待验。
- 2026-12-03 22:18：定版并落地跨客户端自管 `push` Skill（`push/` 1.1.0，`source: local`，67 行自包含正文 + 异常才读的 `references/异常处置.md`）：引入静态降噪、爆炸半径+语义风险三档（T0/T1/T2）、T2 语义分组自决与可选零成本本地 `ocr delegate rule`、防循环／防假绿／防混推／1.5x 熔断门禁；彻底删除 `commands/` 目录；同步升级本机 Alibaba OpenCodeReview 至 `v1.14.8` 并更新 `check` 适配器基线。
- 2026-12-01 02:04：清除已退役 Skill 的孤儿 CI 工作流、历史版本标签、`README.md` 下载链接与 `.gitignore`／代码注释残留，不留档。
- 2026-12-01 01:16：按新模板统一本仓 `AGENTS.md`、`README.md` 与 `ROADMAP.md`（迁为 6 节轻量快照）。
- 2026-12-01 00:51：精简 `commands/push.md`（71 行 → 13 行），同步更新 `AGENTS.md` 与 `README.md` 清单（提交 `7693a7b`）。
- 2026-11-25 00:56：更新 `lookup` 随包 Agent Reach 1.6.1 完整源码至 `8d9ecc1`（126 文件对账、保留 12 项适配），MacBook Air 启用随包运行环境并实测 OpenCLI 的 X 站内搜索。

## 最近验证

- 2027-01-01 20:01：Mac Mini 验收 `lookup` Bridge 巡检同轮打开 ego-lite：巡检与登记定向测试 37 项通过，覆盖同轮打开、打开失败熔断、浏览器正在运行或状态不明时不动；新代码的 20:00 自然轮次（#53889）记 `ready`。限制：未在真机同时关闭 daemon 与 ego-lite 走完整流程，待下次电脑重启后核对。
- 2026-12-29 21:26：Mac Mini 验收 `lookup` Bridge 巡检熔断条件调整：巡检与登记定向测试 34 项通过，覆盖仅浏览器未连接、daemon 未启动、浏览器自行恢复与冷却后重开；用托管版本的临时副本换端口实测，无扩展连接的真实 daemon 判为 `profile_disconnected`。限制：未在真机关闭 ego-lite 走完整流程。
- 2026-12-29 21:21：Mac Mini 验收 `lookup` Bridge 巡检拉起 daemon：巡检与登记定向测试 32 项、`verify_frozen.py --repo .`、`git diff --check` 通过；无任务占用时于 21:18 正常停掉 daemon，21:20 自然轮次（#45421）用时约 20 秒恢复原绑定，记 `recovered`、未发卡，新 daemon 在轮次结束后继续运行。限制：拉起失败、端口被占、冷却与熔断只经定向测试，未在真机触发。
- 2026-12-28 23:45：Mac Mini 验收 `lookup` 2.11.1：Python 519 项、Node 80 项通过，`selftest.sh` 41 通过／0 失败／3 跳过。真机只读请求通过：YouTube 历史、六类固定请求，以及抖音搜索与详情、B站、Reddit；三个站点并行共 12.7 秒，单项合计 25.7 秒。限制：LinkedIn、脉脉与全部写命令只用上游原代码加合成页面离线核对，未做真实请求；需要把整包 Cookie 交给浏览器外程序的命令仍会报 `EGO_COOKIE_READ_BLOCKED`。
- 2026-12-28 21:55：Mac Mini 验收 `lookup` 2.11.0：全部 Python 与 Node 测试文件通过，`selftest.sh` 40 通过／0 失败／3 跳过；六类真机只读请求在 Space 通道全部通过，另测 X 关注列表与本人推文、YouTube 30 条搜索翻页、B站带 Profile 与字段裁剪、公众号搜索、Hacker News 均通过，前台应用未变化、无残留目录。限制：人工登录交接未真机实测；X 长文与列表帖子无可用样本；X 批量关注与列表写操作预计报 `EGO_COOKIE_READ_BLOCKED`，未做真实写入。
- 2026-12-28 21:30：Mac Mini 验收 `lookup` 2.10.0 中间层：Python 29 个测试文件、Node 78 项通过，`selftest.sh` 40 通过／0 失败／3 跳过；隔离演练 2.0.3 → 2.2.0 用时 9 秒、无需合并、可回退，带旧副本的机器同样通过。真机六类只读请求通过，X 按互动排序与单帖原图下载通过；用录制数据对比新旧输出，X 归档／书签／喜欢／时间线、小红书与 YouTube、B站命令一致。未实测：X 书签文件夹、列表成员、列表帖子与长文（本账号无可用数据）；X 关注与列表的写操作未接入中间层。回退到 2.0.3 时公众号与小红书搜索会明确报错。
- 2026-12-28 18:30：Mac Mini 验收 `lookup` 2.9.0：MCP 单测 65 项、契约 11 项、抖音 15 项及搜索相关定向单测通过，`selftest.sh` 40 通过／0 失败／3 跳过，平台表与已装 OpenCLI 2.0.3 一致；真实 stdio 会话实测 X 最新搜索／长文／评论／用户帖／趋势、B站、V2EX、HN、`multi` 等可用，并用脚本副本实测热加载、坏文件回退与恢复。限制：小红书搜索筛选失败，YouTube 字幕未取到成功样本，Reddit 被站点 403，公众号原文遇验证码即停止；小红书／抖音／B站用户列表、雪球及 `xhslink.com` 未经 MCP 真机验证，WebCodex 端到端未验。
- 2026-12-22 14:18：Mac Mini 验收 `lookup` 抖音分享与长文读取：`test_douyin_share.py`、`test_lookup_mcp.py`、`test_search_routes_contract.py` 与 `test_douyin_article.mjs` 全通过，`verify_frozen.py --repo .`、`git diff --check`、`CLAUDE.md` 软链与公开红线扫描全通过；本机同步 `~/.opencli/clis/douyin/lookup-read.js` 后真机实测纯口令拦截、`--discover` 搜索及真实抖音作品链接经 `www-hj.douyin.com` 双活网关读取成功（`created` 北京时间、去签名封面正常）。限制：本次缺少真实 `douyin.com/article/<id>` 直链，真机 `article_dom` 实测与 `--tikhub` 付费口令路径未运行。
- 2026-12-22 14:12：Mac Mini 验收 `skill-manager` 2.11.2 与自管 Skill 上游参考字段统一：`skill-manager/tests` 174 项全通过（含新增 4 项来源优先级、lock 隔离与更新保护测试，去 `SKILL_MANAGER_HOME` 环境覆盖复跑）、`verify_frozen.py --repo .`（5 项）、`git diff --check` 与公开红线扫描全通过；本机实测 `list_skills.py` 显示 `agent-cast`／`neat-freak` 为 `本地 (KKKKhazix/khazix-skills)`、`scan_and_check.py --include-frozen` 消除误报、`update_skill.py agent-cast` 安全拦截并提示参考上游。

- 2026-12-19 18:01：Mac Mini 验收 `agent-cast` 0.2.0：新增 `agent-cast/tests/test_access_modes.py` 6 项离线单测与 `skill-manager/tests` 170 项单测全通过；`verify_frozen.py --repo .`、`git diff --check`、公开红线扫描与 `list_skills.py` 自管识别通过；`agy_profile.py sync` 同步 `agy1`/`agy2` 完成；Codex 真机 `exec` 实测确认 `sandbox: danger-full-access`、脏目录原地改写、跨目录写入与 `AGENT_CAST_ACTIVE=1` 通过；Claude Code CLI 正常接受 `--permission-mode bypassPermissions` 但因账号 5 小时限额未完成实盘写入验证。

- 2026-12-15 18:05：Mac Mini 验收 Agent Reach 1.6.2：`reach.py verify`、候选包能力门禁（14 渠道／40 动作／15 类 CLI／34 个 Python 符号）通过；干净 HOME 与本机分别 `prepare` 后 `status` 就绪、`run version` 为 1.6.2、`run channels` 14 项、`run doctor` 正常；真实上游检查为 `up_to_date`；Python 454 项（1 项可选依赖跳过）、Node 91 项、`selftest.sh` 38 项通过。平台账号业务未重验。
- 2026-12-15 17:40：Mac Mini 验收 `lookup` 路由单源：契约测试 5 项、MCP 41 项及搜索相关共 98 项定向单测全通过；模拟只改代码顺序时契约测试精确报出 `SKILL.md:22` 与架构图行漂移；`selftest.sh` 默认模式新增路由契约检查实跑通过；零 Key 隔离环境真实调用 MCP `search_web`（global）经 Exa／Tavily 缺 Key 跳过后由 Keenable 免 Key 返回 3 条结果；新架构图 2880×1700 渲染并人工目检；`verify_frozen.py --repo .`、公开红线扫描与 `git diff --check` 通过；Node 测试数沿用 91 项未重计。
- 2026-12-15 17:22：Mac Mini 独立审查后复验 `lookup` 2.8.0：修复带 Key Keenable 防扣费缺口（改按月 100,000 次计数 + `usage.paid=true` 永久熔断）、Tavily `/usage` 探针 429 误锁搜索域名、异常响应缺 JSON 状态行，并收紧 `multi` 整批时限、`curl_cffi` 手动跳转与流式限长、重定向规则单源、归档防覆盖与回读指针校验。90 项定向单测（新增 `test_search_hardening` 10 项，含 `test_search_check`/`test_web_search`/`test_quota_guard`/`test_lookup_mcp`）全通过；临时 venv 用真实 `curl_cffi` 0.17.1 验证跳转剥离鉴权头、限长与异常映射；真实联网 `multi --group keyless` 1.03s 三源全通（9 条去重为 6 条）并 `read` 零网络回读通过；`verify_frozen.py --repo .`、公开红线扫描与 `git diff --check` 通过；跨机与搜图模块待后续实施。
- 2026-12-15 15:25：Mac Mini 验收 `lookup` 2.8.0 免 Key 通道、跨进程风控冷却、多源并发搜索与本地归档回读：69 项单测（`test_search_ratelimit`/`test_search_results`/`test_search_multi_and_keyless`/`test_web_search`/`test_quota_guard`/`test_lookup_mcp`）全通过；真实联网实测 `multi --group keyless`（1.07s 内 `keenable`/`ddg`/`bing` 三源并发全通返回 9 条规范 URL）、`wikipedia` 实测通过、`read --from-file --ids 1 2` 零网络开销回读 3,284 字符通过；`verify_frozen.py --repo .`、公开红线扫描与 `git diff --check` 通过；跨机与搜图模块待后续实施。
- 2026-12-03 22:19：Mac Mini 验收定版 `push` Skill 1.1.0、`commands/` 彻底清理与本机 OpenCodeReview 升级至 `v1.14.8`（`8cabd573`，SHA-256 核验通过，`delegate preview`/`rule` 夹具验证通过）：`verify_frozen.py --repo .` 通过（5 项）、`check/tests` 20/20、`skill-manager/tests` 170/170、`chezmoi` `test_skills_restore` 5/5 + `test_setup` 26/26 + `test_setup_wizard` 17/17 全部通过；残留与公开红线扫描零命中，`git diff --check` 通过；`list_skills.py` 识别 `push 1.1.0`（本地），`doctor.py` 无断链；已同步至全部客户端与 `agy1`/`agy2`；MacBook Air 与新会话自然触发待验。
- 2026-12-01 02:04：Mac Mini `verify_frozen.py --repo .` 通过（4 项），`git diff --check` 通过，全仓检索残留为 0；MacBook Air 未验收。
- 2026-12-01 00:51：Mac Mini 验收主干精简与文档同步：`python3 -B skill-manager/scripts/verify_frozen.py --repo .` 通过（4 项 `source: local` Skills 结构与相对链接无误），公开红线扫描与 `git diff --check` 通过；MacBook Air 未验收。
- 2026-11-25 00:56：`lookup` Agent Reach `8d9ecc1` 126 文件完整对账、28 项回归及干净 HOME 安装／渠道检查通过；Mac Mini 随包环境准备与新会话自然触发待验。
- 2026-11-21 12:13：退役目录清理脚本在隔离仓库快进拉取、变基拉取、本地内容保护与已有 Hook 保护场景全通过。
- 2026-11-06 22:05：Mac Mini 组合回归通过（`lookup` Python 302/303、Node 91/91、`skill-manager` 与冻结 4 项结构检查通过，1 项可选依赖跳过）。
