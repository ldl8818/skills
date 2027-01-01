# lookup Bridge 巡检

沿用 Agent Autoloop 业务定时任务和本人飞书通道，项目片段只登记一个固定命令。每 10 分钟检查原绑定，不使用模型或平台业务请求。正常只记回执，无法安全恢复或熔断时按故障去重，保留本机脱敏记录。

只有原绑定在相邻两个 10 分钟计划点都明确断连，才考虑恢复。要求每轮在计划点后 5 分钟内取得单一有效定时事件。手动、迟到、缺轮、绑定变化和证据不足均不能凑齐两轮。共享使用锁、活动任务、TaskSpace、人工接管、前台状态和原实例都要复核。等待原连接自愈后仍断连且能证明空闲，才正常退出并隐藏重开原应用；若原应用未运行，在同样完成安装校验、无残留进程与活动任务及复检后，直接以隐藏后台方式拉起原应用。执行前记账，冷却 30 分钟，滚动 1 小时最多 2 次。恢复失败熔断，须手动解除。不强杀、不切账号、不重派业务。

本机 OpenCLI daemon 没有运行时（`127.0.0.1:19825` 拒绝连接，状态记为 `daemon_refused`），首个有效定时轮次就尝试拉起，不必等第二轮；拉起后若 ego-lite 没有运行（常见于电脑重启后），同一轮接着打开它，已在运行的不动。它与重开浏览器共用同一份冷却、次数上限和熔断。超时、连接被重置、响应异常等仍记为 `status_unavailable`，说明端口可能有进程占用，只通知、不拉起。

## 受管宿主操作

在已有业务执行池和本人飞书通道的 Mac 上单独选择本组件。切到本项目目录，使用现有 chezmoi 登记入口。安装前检查来源与现役规则是否一致，只忽略排列差异。先核对中台安装快照、现有片段和暂停状态。其他项目正在登记时等它完成，发现未完成事务则先由宿主处理。登记脚本不读取私有通道密钥。

```bash
cd "$HOME/projects/skills/lookup" || exit 1
restore="$HOME/.local/share/chezmoi/bin/restore"
"$restore" autoloop status
/opt/homebrew/bin/python3 -B scripts/watchdog_registration.py check
/opt/homebrew/bin/python3 -B scripts/bridge_watchdog.py --dry-run
/opt/homebrew/bin/python3 -B scripts/watchdog_registration.py install
```

仅适用于上面固定路径、已配置 Homebrew Python 和 Node 的受管宿主。要求业务服务已加载、原绑定返回 `ready`。登记脚本调用 `bin/restore autoloop register`，只提交 [lookup 项目片段](../config/autoloop.json)。脚本不直接写共享规则。安装后等中台自动加载，核对规则、历史回执和本机状态。

```bash
agent-autoloop check
agent-autoloop rules explain | grep '^  lookup-bridge-watchdog：'
agent-autoloop runs lookup-bridge-watchdog
/opt/homebrew/bin/python3 -B scripts/bridge_watchdog.py --status
```

正常轮次摘要含 `ready`，飞书不发卡。等首个自然轮次。手工检查使用 `--dry-run`，避免产生新回执或通知。用 `agent-autoloop why <轮次编号>` 核对结果，业务执行池同编号目录应有成功退出记录。

确认原应用和连接恢复后，执行 `/opt/homebrew/bin/python3 -B scripts/bridge_watchdog.py --clear-circuit`。只允许在原绑定确认恢复后解除熔断，保留滚动次数。升级沿用同名规则、原暂停记录和旧账本。旧账本没有计划点时重新观察。不要通过卸载重装迁移暂停中的规则。卸载用 `/opt/homebrew/bin/python3 -B scripts/watchdog_registration.py uninstall`，通过同一入口将专属项目改为空片段，保留历史，不影响其他项目。再次检查规则和下一次执行时间。

## 判据与限制

[健康入口](../scripts/opencli-health.sh) 的 `--status-only` 只查本机 OpenCLI 的原绑定状态。普通 doctor 可能替换共享 daemon，巡检不调用它。除端口拒绝连接外，版本不一致、响应矛盾、缺证据均不恢复。连接正常只证明原 Bridge 已连接，不能证明平台业务可用。

[巡检脚本](../scripts/bridge_watchdog.py) 以独占锁拦住 lookup 受管请求，检查共享任务、命令、原应用身份与启动参数，要求原应用已隐藏且除默认空白主窗口（`id: 0`、无任务、未固定、至多一个空白新标签页）外没有任何 TaskSpace 或用户页面；若原应用未运行，则额外确认无残留 `ego lite` / `ego-browser` 进程且无未关闭共享租约。两次空闲检查间等待 10 秒让原连接自愈，退出或拉起前再查绑定、进程与前台。启动使用 `open -g -j` 并在新实例就绪后调用 `NSRunningApplication.hide` 保持隐藏后台，避免重启后落入前台状态。另一个已连接的 Profile 也会阻止恢复。共享锁只覆盖使用同一状态目录的受管调用。外部直接使用浏览器的程序不受本锁约束，最后一次检查与退出请求无法跨应用原子化。若退出不成功或复检失败，保留现场，不强杀。浏览器已退出且重开前状态改变时可能需要人工重开。

拉起 daemon 前先取得独占使用锁，等 5 秒复检，端口仍拒绝连接、绑定与计划点未变才启动，避开他人正在重启 daemon 的空档。只启动 `active.json` 指向且通过校验的托管版本；当前用的是系统安装的 OpenCLI 时记 `daemon_unmanaged` 并通知。启动方式与 OpenCLI 自身一致，独立于本轮进程，不带中台的运行变量。端口若被别的进程抢先占用，新 daemon 会自行退出，巡检不停止、不替换占用者。启动后最多等 120 秒让扩展重连，仍未连接且确认 ego-lite 没有运行、没有任务占用时，按上文同样的校验隐藏打开它，同一轮只记一次恢复。已启动的 daemon 都保留，结果分四种：

| 结果 | 条件 | 熔断 | 通知 |
| --- | --- | --- | --- |
| `recovered` | 原绑定返回 `ready` | 否 | 不发卡 |
| `daemon_started` | daemon 版本匹配且正常响应，但 ego-lite 正在运行或被占用，原绑定仍未连接 | 否 | 一次 |
| `recovery_failed` | daemon 正常，打开 ego-lite 后原绑定仍未恢复 | 是 | 一次 |
| `daemon_start_failed` | 启动失败、端口被占、响应异常或绑定变化 | 是 | 一次 |

记 `daemon_started` 后，ego-lite 自行重连则下一轮记 `ready`。若一直断连，由上述连续两轮断连流程重开浏览器。拉起已计入冷却，所以自动重开要等 30 分钟冷却结束。

中台片段的 `timeout: 6` 单位是分钟。拉起 daemon 并打开 ego-lite 的一轮通常不超过 3 分钟，改动等待时间时须留足余量。

状态保存在 `~/.local/state/lookup/bridge-watchdog/watchdog.json`（遵循 `XDG_STATE_HOME`），最多保留 64 条脱敏事件。同一故障只发一次通知，升级到熔断时再发一次。脚本仅输出中台回执，投递由既有通道处理，同轮重试沿用中台按轮次和键去重的回执。业务池的 `done` 表示完成了本轮处置，异常原因见摘要，不证明已恢复或已送达。暂时忙或无法验证时等下一自然轮次，失败熔断后不再自动尝试。不能写账本时停止恢复，由中台按未结通知去重。
