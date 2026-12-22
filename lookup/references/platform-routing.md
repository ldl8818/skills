# 平台检索路由

用于平台内搜索、帖子／文章正文、评论和视频信息。OpenCLI 当前安装版本的注册表是命令事实源；本文件只保存跨工具策略与证据边界。

## 目录

- [发现与执行](#发现与执行)
- [平台速查](#平台速查)
- [时效与内容](#时效与内容)
- [失败与浏览器降级](#失败与浏览器降级)
- [Agent Reach 与维护](#agent-reach-与维护)

## 发现与执行

1. 用户明确指定的服务、专用官方能力或已连接只读工具先用。已有结果足以支持问题时不额外抓取。
2. 将目标拆成所需动作（搜索、正文、评论、字幕、图片／文件保存），优先发现适用 OpenCLI 动作，保留 yt-dlp 等更合适的专用 CLI；按下表及 [完整渠道](Agent-Reach融合.md#完整渠道) 从当前注册表和帮助核对动作、参数、授权与输出。不因浏览器已可用而跳过，也不要求先穷举全部工具。
3. 对选中的动作按 [登录准备与恢复](opencli-windows.md#登录准备与恢复) 判断登录依赖；已知未满足时先告知并准备原绑定环境的人工入口，恢复后回到原 CLI。依赖满足或没有明确阻断时执行一次最小有效业务请求，并按目标验收实际内容或文件。正常读取不预跑全环境体检；探针不能替代业务请求。一次 `not_ready`、缺字段或历史失败不能证明当前动作不可用；明确连接失败、账号挑战、权限拒绝与执行结果未知时，按 [失败作用域](failure-domains.md) 停止相应操作并核对恢复条件，不盲发业务请求。
4. 保留 exit code、stdout、stderr；按任务裁字段。download/export 即便标为 read 仍可能落盘，仅保存任务所需素材并限定输出目录。临时素材使用本任务独立目录，结束时只清理本任务不再需要的文件；长期归档按用户保存要求执行。
5. 适配器确认因站点改版失效或动作缺口影响交付时，按 [适配器修复与浏览器兜底](failure-domains.md#适配器修复与浏览器兜底) 处理：日常查询模式允许在确认非登录／风控／断连阻断后单会话切 `ego-lite` 兜底1次先交付结果，并在回复末尾用陈述句注明失效的 `site+action` 及维护修复入口，不以问句邀聊；维护修复模式才执行最多3轮本地修复。换路记录原动作、实际失败、作用域及替代路径能解决的缺口。`providers.json` 只保留必要合约与证据边界，不复制完整注册表，也不自动执行降级。

## 平台速查

| 平台 | 常用路径 | 必须保留的边界 |
|---|---|---|
| X | OpenCLI `twitter/search`；按需 `tweets / thread / article / download` | 最新搜索显式用当前支持的实时排序；作者时间和原始 URL 可核对。完整短帖已够用时不再请求详情；素材保存后核对数量、归属与实际文件 |
| YouTube | yt-dlp 搜索、人工／自动字幕；按需 OpenCLI transcript、已配置 ASR | 字幕参考 [youtube-subtitles.md](youtube-subtitles.md)；元数据、字幕、口播和画面分别标记 |
| 小红书 | OpenCLI `xiaohongshu/search / note / comments / download` | 保留搜索结果中的完整可访问 URL、`xsec_token`／`xsec_source`；不能删参数后用裸 ID 盲读；search 失败不禁用 note／download |
| B站 | bili-cli 搜索／详情；OpenCLI 搜索／字幕；按需音频转写 | 搜索、字幕、音频是不同动作；实际结果缺时间时不能证明最新 |
| 公众号 | 搜索：<!-- search-route:weixin -->`yuanbao` → `anysearch` → OpenCLI `weixin/search` → `ego-lite`；明确保存时优先 `weixin/download` | 搜狗中转链不是文章地址；必要时优先 OpenCLI Browser 解析跳转，再用适用动作取得正文／素材；验实际文件，见 [weixin-article.md](weixin-article.md) |
| Douyin | [分享与长文](#抖音分享与长文)走 `douyin/lookup-read`，普通视频保留 `douyin/search`、`douyin/detail` 和 `user-videos` | 详情或播放地址不等于转写；完整口播按 [字幕与音频参考](youtube-subtitles.md#完整音频转写)；下载落盘与多模态逐字稿交 `video-downloader`；缺少发布时间不证明最近；不可见互动数保持未知 |

具体参数从当前命令帮助读取；必要合约由台账与 selftest 核对，不在本文重复保存平台命令清单。

平台有适配器只证明注册了部分动作。按用户实际需要分别核对搜索、排序、正文、字幕、转写和下载；记录实际使用的执行工具与换路原因，不以浏览器取得内容证明该平台的 OpenCLI 已通过。OpenCLI 的扩展路径和 ego-browser 都可以使用 Ego Lite，浏览器名称不能用来区分这两条执行路径。

OpenCLI 使用 [已确认的 ego-lite 连接绑定](opencli-windows.md#profile-绑定)；`LOOKUP_OPENCLI_PROFILE` 只能指定该实际 ID 或经核实指向它的本机别名，不设产品名默认值，不暗中换到另一连接或账号。`--window background` 控制焦点，不等于所有命令都不创建窗口。

## 抖音分享与长文

本机在 lookup 目录内运行。使用 OpenCLI 用户适配器目录部署独立的 [lookup-read.js](../adapters/douyin/lookup-read.js)，保留现有 `douyin detail`。首次安装后比对内容和命令帮助。如果目标已存在且内容不同，先核对差异，保留本地定制。

```bash
mkdir -p "$HOME/.opencli/clis/douyin"
cp -n adapters/douyin/lookup-read.js "$HOME/.opencli/clis/douyin/lookup-read.js"
cmp adapters/douyin/lookup-read.js "$HOME/.opencli/clis/douyin/lookup-read.js"
node scripts/opencli-run.mjs douyin lookup-read --help -f json
```

- 将完整分享文本通过标准输入送入 [douyin_read.py](../scripts/douyin_read.py)，或将原文作为 MCP `read_url` 的 `url`。支持抖音作品链接（含 `m.douyin.com`／`m.iesdouyin.com`）、含链接的分享文本、抖音短链和带双侧装饰符的口令。短链逐跳检查域名、HTTPS 和公网地址，只向已绑定浏览器传入作品数字 ID。`douyin_read.py` 退出码约定：`0` 表示完整结果，`3` 表示部分结果或 `--login` 待人工扫码，`1` 表示失败。
- 纯口令在本机分离标题和口令，不拼接短链、不向搜索引擎提交口令。默认返回 `DOUYIN_SHARE_UNRESOLVED`。加 `--discover` 或传 `douyin_discover=true` 仅用标题在抖音综合搜索中找候选。即使只有一条同名结果也不能据此认定原稿。用原客户端打开口令后可单独传入目标作品链接，若把口令和链接同时粘贴，按链接读并标记两者关系未核实。
- 仅限本机、已获明确单次付费和外发许可时，可通过 `--tikhub` 与进程环境中的 `TIKHUB_API_KEY` 使用 [TikHub 口令查询](https://docs.tikhub.io/406098637e0)。会向该服务提交整段分享文本，可能计费。仅保留可验证的作品 ID，冲突、仅返回文章内部 ID、异常响应均停止。没有启用自动重试、MCP 付费调用或备用账户。
- 抖音主站出现 `AUTH_REQUIRED` 后暂停自动请求。用 `python3 scripts/douyin_read.py --login` 在原绑定的 Ego Lite 打开主站，按[登录交接](opencli-windows.md#登录准备与恢复)由用户扫码。用户交回后用原动作复核。创作者后台的认证结果只能用于诊断。遇到验证或风控时停止。
- 抖音文章链接按原路径打开，校验当前作品编号，仅提取日期标题下方的可见正文块（段落、小标题、列表、引用、表格行），检查文本稳定性并排除播放器、说明和评论；正文含图片或表格时标记 `article_media_omitted`（`status=partial`）。普通作品详情中的长文另取 Markdown。保留换行并检查作品 ID、已知标题、预览标志和可疑的 499 字片段，超过上限返回错误。登录页、搜索卡、摘要、普通视频描述均不能证明取得了长文。正式验收还要回对作者、发布时间、篇首篇尾和实际完整性。测试和公开报告只用合成数据。

## 时效与内容

- X 的热门与实时排序不同。用户问最近时，使用支持的实时参数并核对逐条时间；某人最近发帖选用户帖子动作，不把首页推荐流当该用户时间线。
- B站或 Douyin 的当前命令不支持所需排序／时间范围，或实际结果没有发布时间时，先核对其他适用专用动作及现有适配器能否补齐，按 [修复规则](failure-domains.md#适配器修复与浏览器兜底) 处理。可用 OpenCLI Browser 观察页面筛选与时间来辅助适配；通过兜底门槛后才转 ego-browser 接口在 ego-lite 抓取。展开实际筛选菜单，核对排序和时间选中状态，并按 [目标内容等待](动态页面读取.md#目标内容与等待) 等待结果刷新；悬停／点击回执、选中标签或仍显示的旧卡片不能证明筛选完成。逐条核对返回项时间；声称取全还须检查分页或结束标记。综合结果可能包含图文，不一概当视频；缺少日期时不能用热度或搜索窗口猜发布时间。
- 小红书优先保留完整访问 URL 到 `access_url`；用于显示或去重的 URL 不能覆盖它。仅有裸 ID 时通过搜索／feed／原始分享链接恢复合法定位信息。
- 用户只要几个讨论观点，完整短帖即可构成证据；需要整串讨论、长文、上下文或评论时才追加对应动作。截断片段与搜索摘要不能代表全文。
- 视频结果先标明 `metadata / subtitles / asr / visual`。字幕或 ASR 能支持口播摘要；讲解界面、演示结果或画面细节需要实际画面证据。拿不到时只完成可证明的部分，不换成另一个视频冒充原目标。
- 已核对的 [Douyin搜索实现](https://github.com/jackwener/opencli/blob/b06ab7780e73d3021e12e0f170086c2d55675776/clis/douyin/search.js#L168-L175) 用 `0` 填充不可见的 plays/comments/shares，这类值应视为未知；不把字段存在当实测。当前命令是否可读取评论或用户视频，仍需核对帮助和实际非空结果。
- 已足够的内容直接交付；仅为影响结论的具体缺口补充必要读取，每个请求有界，不固定限制整个任务只能再请求一次。结果归一化见 [failure-domains.md](failure-domains.md)。

## 失败与浏览器降级

连接有疑点时使用原生诊断，后续复用同任务结果。只有明确的连接失败证据才暂停共享 bridge/Profile 的 browser-backed 命令，不能从摘要 `not_ready` 推断扩展没开启或所有 CLI 均不可用。报告不完整或已恢复时，按 [连接诊断](opencli-windows.md#连接诊断) 用目标动作验证；站点动作失败只暂停相同 `site+action`，认证失败只影响相同站点／账号。合法空结果和部分证据不触发全局故障。精确规则见 [failure-domains.md](failure-domains.md)。

同一失败路径不循环尝试；业务超时先确认旧动作结束，不自动重派。普通重试与适配器改动后的验证分别按 [有界恢复](failure-domains.md#有界恢复) 和 [修复门槛](failure-domains.md#适配器修复与浏览器兜底) 执行。不能因普通重试耗尽、缺参数或页面需要渲染直接转 Ego；通过门槛后再按 [浏览器选路.md](浏览器选路.md) 选择。必须核对候选是否绕开失败依赖，不能用 `opencli browser` 绕过同一失效 bridge。

本地 Web UI 调试所用 Agent 内置浏览器的功能名、操作 API、快照和收尾机制按其实际工具／Skill 文档发现，不假设所有 Agent 都有名为 BrowserUse 的工具。ego 选中后通过 `ego-browser skill` 读取完整执行指南；不重新注册自动入口，不复制旧 API，见 [ego-space-hooks.md](ego-space-hooks.md)。

## Agent Reach 与维护

14个原生渠道、40个动作、lookup 保留的 RSS／Exa 等直接路线，以及配置、诊断、转写和维护流程统一见 [Agent Reach 融合](Agent-Reach融合.md)，按需读取压缩快照中的当前完整指南，不要求独立安装或注册其 Skill。本文保留 lookup 特有的平台证据边界，不复制另一套完整命令目录。职责与诊断边界见 [任务选路.md](任务选路.md#职责与加载边界)；实际参数以执行版本帮助和真实输出为准。
