#!/usr/bin/env python3
"""One passive Bridge check. Only --run may start a missing daemon or gracefully restart ego-lite."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import plistlib
import stat
import shutil
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

import upstream

HERE = Path(__file__).resolve().parent
DOWN = "profile_disconnected"
REFUSED = "daemon_refused"
STATE = "watchdog.json"
ERRORS = (OSError, RecursionError, OverflowError, plistlib.InvalidFileException, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError,
          upstream.MaintenanceError)


def probe():
    try:
        p = subprocess.run(["/bin/bash", HERE / "opencli-health.sh", "--status-only"],
                           capture_output=True, timeout=10)
        r = json.loads(p.stdout)
        if (r.get("scope") == "bridge_status" and r.get("browser") == "ego-lite"
                and r.get("transport") == "bridge" and r.get("diagnostic_only") is True
                and re.fullmatch(r"[\w.-]{1,64}", r["profile"], re.ASCII)):
            key = hashlib.sha256(r["profile"].encode()).hexdigest()
            if p.returncode == 0 and r["ok"] is True and r["state"] == "ready":
                return "ready", key, "unchecked"
            if (p.returncode == 78 and r["ok"] is False and r["state"] == DOWN
                    and r["activity"] in ("idle", "busy")):
                return DOWN, key, r["activity"]
            if p.returncode == 78 and r["ok"] is False and r["state"] == REFUSED:
                return REFUSED, key, "unknown"
        if r.get("state") in ("access_denied", "status_unavailable", "profile_rejected",
                              "opencli_missing", "unsupported_package"):
            return r["state"], None, "unknown"
    except ERRORS:
        pass
    return "unknown", None, "unknown"


def output(args, timeout=5):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          check=True).stdout.strip()


# NSRunningApplication targets the observed instance, without launching by name
# or sending Automation events. Require an explicitly hidden background app.
APP = """
ObjC.import('AppKit')
function run(args) {
    const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier(
        'com.citrolabs.ego.lite').js
    const front = $.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier
    if (!(front > 0)) return 'unknown'
    if (!apps.length) return 'absent'
    if (apps.length !== 1) return 'unknown'
    const app = apps[0]
    if (ObjC.unwrap(app.bundleURL.path) !== args[0] || app.terminated || !app.finishedLaunching)
        return 'unknown'
    if (args.length === 2 && args[1] === 'hide') {
        if (!app.hidden) app.hide
        return app.hidden ? 'hidden' : 'visible'
    }
    if (app.active || front === app.processIdentifier || !app.hidden) return 'foreground'
    const id = String(app.processIdentifier)
    if (args.length === 1) return id
    if (id !== args[1]) return 'changed'
    return app.terminate ? 'requested' : 'refused'
}
"""


def application(path, *pid):
    return output(["/usr/bin/osascript", "-l", "JavaScript", "-e", APP, str(path), *pid])


def installation():
    binary = Path(shutil.which("ego-browser") or "").resolve(strict=True)
    app = next((x for x in binary.parents if x.name.endswith(".app")), None)
    if not app or binary.name != "ego-browser" or not (app / "Contents/MacOS/ego lite").is_file():
        return None
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if (info.get("CFBundleIdentifier") != "com.citrolabs.ego.lite"
            or info.get("CFBundleShortVersionString") != binary.parent.parent.name):
        return None
    return app, binary, (app / "Contents/MacOS/ego lite").stat().st_ino


def idle():
    identity = installation()
    if not identity:
        return "unknown"
    app = identity[0]
    pid = application(app)
    absent = pid == "absent"
    if not absent and (not pid.isdecimal() or int(pid) <= 0):
        return "foreground" if pid == "foreground" else "unknown"
    # Do not reopen a process with custom profile, server or launch arguments.
    if not absent and output(["/bin/ps", "-ww", "-p", pid, "-o", "command="]) != str(app / "Contents/MacOS/ego lite"):
        return "unknown"
    # Only process names for other applications. Never collect their argv.
    processes = output(["/bin/ps", "-axww", "-o", "comm="]).splitlines()
    names = [Path(line.strip()).name for line in processes]
    if names.count("ego lite") != (0 if absent else 1):
        return "unknown"
    if "ego-browser" in names:
        return "busy"
    jobs = upstream.state_root().parent / "ego-opencli"
    if jobs.is_symlink():
        return "unknown"
    if jobs.exists():
        for entry in jobs.iterdir():
            if entry.name.startswith("job-"):
                if entry.is_symlink() or (entry / "lease.json").is_symlink():
                    return "unknown"
                lease = json.loads((entry / "lease.json").read_text())
                if lease.get("state") not in ("closed", "recovered_closed"):
                    return "user_control" if lease.get("state") == "user_control" else "busy"
    if absent:
        return app, None, identity
    # Already holding the exclusive lease. Call the same read-only diagnostic
    # with the verified executable, without trying to lock ourselves out.
    script = (f'import {{listSpaces}} from {json.dumps((HERE / "ego-spaces.mjs").as_uri())};'
              f'console.log(JSON.stringify(await listSpaces([{json.dumps(str(identity[1]))}, ["nodejs"]])));')
    result = json.loads(output(["node", "--input-type=module", "-e", script], timeout=24))
    if result.get("mode") != "diagnostic" or not isinstance(result.get("spaces"), list):
        return "unknown"
    spaces = [s for s in result["spaces"] if s.get("defaultBlank") is not True]
    if any(s.get("ownership") in ("user", "agentDelegatedToUser") for s in spaces):
        return "user_control"
    if spaces:
        return "busy"
    return app, pid, identity


def hide_launched(app):
    try:
        return application(app, "hide") == "hidden"
    except ERRORS:
        return False


def restart(target, key):
    app, pid, identity = target
    if pid is not None:
        if installation() != identity or application(app, pid) != "requested":
            return False
        for _ in range(20):
            time.sleep(1)
            current = application(app)
            if current == "absent":
                break
            if current != pid:
                return False
        else:
            return False
    # Never open a different installation, or create a second instance.
    if (probe() != (DOWN, key, "idle") or installation() != identity
            or application(app) != "absent"):
        return False
    output(["/usr/bin/open", "-g", "-j", str(app)], timeout=10)
    hidden = False
    for _ in range(12):
        time.sleep(2)
        if not hidden:
            hidden = hide_launched(app)
        health, binding, _ = probe()
        if health == "ready" and binding == key:
            if not hidden:
                hide_launched(app)
            return True
        if health != DOWN or binding != key:
            break
    return False


def managed_daemon():
    """The daemon of the version lookup manages, never a system-wide OpenCLI."""
    store = upstream.Store(readonly=True)
    if not store.read("active.json").get("binary"):
        return None
    daemon = Path(upstream.resolve_opencli(store)).with_name("daemon.js")
    return daemon if daemon.is_file() and not daemon.is_symlink() else None


def start_daemon(daemon, key):
    """Return recovered, daemon_started (only the extension is missing) or daemon_start_failed."""
    # Same launch as OpenCLI's own spawnDaemonProcess. If another process takes
    # the port first, the new daemon exits by itself; never stop the owner.
    env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_AUTOLOOP_")}
    child = subprocess.Popen(["node", str(daemon)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True, cwd=Path.home(), env=env)
    # The extension reconnects on its own schedule. Stay well inside the hub's
    # 6-minute limit for the whole round.
    deadline = time.monotonic() + 120
    result = "daemon_start_failed"
    while time.monotonic() < deadline:
        time.sleep(2)
        exited = child.poll() is not None
        health, binding, _ = probe()
        if health == "ready" and binding == key:
            return "recovered"
        # DOWN needs a valid answer from a daemon of the managed version.
        result = "daemon_started" if (health, binding) == (DOWN, key) else "daemon_start_failed"
        # Without our daemon, only a matching one still awaiting its extension is worth waiting for.
        if exited and result != "daemon_started":
            break
    return result


def receipt(reason, circuit=False):
    detail = {
        "busy": "检测到活动任务或使用锁，请等任务结束。",
        "foreground": "原浏览器仍在前台或窗口可见。",
        "user_control": "任务空间已交给人工，请保留现场。",
        "cooldown": "仍在 30 分钟冷却期内。",
        "rate_limit": "滚动 1 小时内已尝试恢复 2 次。",
        "invalid_state": "本机账本不可读，请核查后再恢复巡检。",
        "storage": "无法读写巡检状态，已停止处置。请检查账本和目录权限。",
        "recovery_failed": "无法确认原应用已恢复连接，请检查原实例。",
        "daemon_started": "OpenCLI daemon 已拉起，但 ego-lite 未连接。它正在运行或有任务占用，本次未动它；若持续断连，冷却结束后按断连流程处理。",
        "daemon_start_failed": "已尝试拉起本机 OpenCLI daemon，但它没有正常响应，请检查 19825 端口占用与本机安装。",
        "daemon_unmanaged": "本机 OpenCLI daemon 未运行，且当前不是 lookup 托管版本，未自动拉起。",
        "interrupted": "上次恢复被中断，请先核实原实例。",
        "status_unavailable": "无法读取本机 OpenCLI Bridge 状态，请检查共享 daemon。",
        "changed": "复检期间应用或连接状态发生变化，本次已跳过恢复。",
        "unconfirmed_schedule": "未确认有效定时轮次，本次未执行恢复。",
        "profile_rejected": "原绑定配置无效或冲突，请核对本机绑定。",
        "opencli_missing": "未找到可用的 OpenCLI 入口，请检查本机安装。",
        "unsupported_package": "当前 opencli 不是官方安装包，已停止自动恢复。",
        "access_denied": "巡检无权访问本机配置或状态，请检查权限。",
    }.get(reason, "无法确认原绑定的连接或安全空闲状态，请检查本机巡检记录。")
    # The card is for the owner, who doesn't know the bridge: what stopped working for him, and whether to act.
    ask_ai = "修一下 lookup 的浏览器连接"
    if circuit:
        title, happened = "搜索工具连不上浏览器，已停止自动处理", "搜索工具连不上它专用的浏览器 ego-lite，自动试过几次都没成，已经停手。"
        todo, ask_ai = "找 AI 修一下。", "修好 lookup 的浏览器连接，再手动解除巡检熔断"
    else:
        title, happened = "搜索工具连不上浏览器", "搜索工具连不上它专用的浏览器 ego-lite。"
        if reason in ("busy", "foreground", "user_control", "cooldown", "changed", "unconfirmed_schedule"):
            todo, ask_ai = "先不用管，空下来会自动再试。", ""
        elif reason in ("daemon_started", "recovery_failed", "interrupted"):
            todo = "打开 ego-lite，等一两分钟就会连上。还不行，就找 AI。"
        else:
            todo = "找 AI 修一下。"
    # The hub's card shows the first line large and the step in colour; see ~/.agents/rules/task-scheduling.md.
    text = "\n".join(("小红书、X 这类要登录才能看的内容暂时抓不到。", happened + "普通联网搜索照常。", "要你做：" + todo,
                      *(["对 AI 说：" + ask_ai] if ask_ai else []), "小字：" + detail))
    notice = dict(title=title, text=text, key="lookup-bridge-watchdog", fyi=True)
    if reason == "storage":
        # Without a writable journal, let the hub deduplicate an open notice.
        notice.update(key="lookup-bridge-storage", fyi=False)
    return "lookup Bridge 巡检异常 " + reason + "。\n\n```agent-autoloop\n" + json.dumps(
        {"notice": [notice]}, ensure_ascii=False) + "\n```"


def load(store):
    try:
        info = (store.root / STATE).lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 65536):
            raise ValueError("unsafe ledger")
    except FileNotFoundError:
        return dict(attempts=[], streak=0, circuit=False, events=[], alert=None)
    s = store.read(STATE)
    if (not isinstance(s["attempts"], list) or len(s["attempts"]) > 2
            or not all(type(t) is int and t > 0 for t in s["attempts"])
            or s["attempts"] != sorted(s["attempts"]) or type(s["circuit"]) is not bool
            or type(s["streak"]) is not int or s["streak"] not in range(3)
            or (s.get("slot") is not None and type(s["slot"]) is not int)
            or not isinstance(s["events"], list) or len(s["events"]) > 64
            or any(not isinstance(e, dict) or not isinstance(e.get("result"), str) for e in s["events"])
            or (s["alert"] is not None and (not isinstance(s["alert"], dict)
                or type(s["alert"].get("circuit")) is not bool or not isinstance(s["alert"].get("result"), str)))):
        raise ValueError("invalid watchdog state")
    return s


def record(store, s, result, alert=False):
    timestamp = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    s["last"] = dict(time=timestamp, health=s.get("health"), result=result)
    if result != "ready" and (not s["events"] or s["events"][-1]["result"] != result):
        s["events"] = (s["events"] + [s["last"]])[-64:]
    # The worker treats empty stdout and nonzero exits as retryable failures.
    # Keep one incident until health returns, escalating once on a breaker trip.
    announce = alert and (not s["alert"] or (s["circuit"] and not s["alert"]["circuit"]))
    if result in ("ready", "recovered", "reconnected", "cleared"):
        s["alert"] = None
    elif announce:
        s["alert"] = dict(s["last"], circuit=s["circuit"])
        s["notice_run"] = s.get("run")
    store.write(STATE, s)
    if announce:
        print(receipt(result, s["circuit"]))
    elif result != "restart_pending":
        print("lookup Bridge 巡检记录 " + result)


def scheduled_slot():
    # A retry, manual request or late delivery is not another cron observation.
    try:
        if not os.environ.get("AGENT_AUTOLOOP_RUN", "").isdecimal():
            return None
        event, = json.loads(Path(os.environ["AGENT_AUTOLOOP_CONTEXT"]).read_text())["events"]
        prefix = "lookup-bridge-watchdog@"
        if (event["source"] != "schedule" or event["type"] != "schedule.tick"
                or not event["id"].startswith(prefix)):
            return None
        stamp = datetime.fromisoformat(event["id"][len(prefix):].replace("Z", "+00:00"))
        if stamp.tzinfo and stamp.timestamp() % 600 == 0 and 0 <= time.time() - stamp.timestamp() < 300:
            return int(stamp.timestamp())
    except ERRORS:
        pass
    return None


def limited(s):
    now = int(time.time())
    s["attempts"] = [t for t in s["attempts"] if now - t < 3600]
    if len(s["attempts"]) >= 2:
        return "rate_limit"
    if s["attempts"] and now - s["attempts"][-1] < 1800:
        return "cooldown"
    return None


def arm(store, s):
    # Pre-arm the breaker. A crash must never grant a free retry.
    s["attempts"].append(int(time.time()))
    s.update(circuit=True, streak=0)
    record(store, s, "restart_pending")


def revive(store, s, key, slot):
    """Start the missing daemon, then ego-lite if it is closed. Never touch a running process."""
    if slot is None:
        return record(store, s, "unconfirmed_schedule", True)
    reason = limited(s)
    if reason:
        return record(store, s, reason, True)
    try:
        with upstream.Store().lock("usage", blocking=False):
            # A daemon being replaced by its owner also refuses connections briefly.
            time.sleep(5)
            observed = probe()
            s["health"] = observed[0]
            if observed[:2] == ("ready", key):
                return record(store, s, "reconnected")
            if observed[:2] != (REFUSED, key) or scheduled_slot() != slot:
                return record(store, s, "changed", True)
            daemon = managed_daemon()
            if daemon is None:
                return record(store, s, "daemon_unmanaged", True)
            arm(store, s)
            result = start_daemon(daemon, key)
            if result == "daemon_started":
                # The daemon works. From here only a failed launch may trip the breaker;
                # a running browser is left to the two-round restart path.
                s.update(circuit=False, health=DOWN)
                target = idle()
                if not isinstance(target, str) and target[1] is None:
                    s["circuit"] = True
                    result = "recovered" if restart(target, key) else "recovery_failed"
            if result == "recovered":
                s.update(circuit=False, health="ready")
            return record(store, s, result, result != "recovered")
    except ERRORS as error:
        reason = "busy" if str(error) == "DEPENDENCY_BUSY" else "unknown"
        failure = "recovery_failed" if s["health"] == DOWN else "daemon_start_failed"
        record(store, s, failure if s["circuit"] else reason, True)


def tick(store, s):
    health, key, activity = probe()
    s["health"] = health
    if s["circuit"]:
        if not s["alert"] or not s["alert"]["circuit"]:
            record(store, s, "interrupted", True)
        else:
            record(store, s, s["alert"]["result"], True)
        return
    slot = scheduled_slot()
    successive = slot is not None and s.get("slot") == slot - 600 and key == s.get("binding")
    s["streak"] = min(2, s["streak"] + 1) if health == DOWN and successive else int(health == DOWN)
    s.update(binding=key, slot=slot)
    if health == REFUSED:
        return revive(store, s, key, slot)
    if health != DOWN:
        return record(store, s, health, health != "ready")
    if slot is None:
        return record(store, s, "unconfirmed_schedule", True)
    if s["streak"] < 2:
        return record(store, s, "observing")
    reason = limited(s)
    if reason:
        return record(store, s, reason, True)
    if activity != "idle":
        return record(store, s, "busy", True)
    try:
        with upstream.Store().lock("usage", blocking=False):
            target = idle()
            if isinstance(target, str):
                return record(store, s, target, True)
            # Allow native reconnection and check for new work under the lock.
            time.sleep(10)
            for final in (False, True):
                if final and (idle() != target or scheduled_slot() != slot):
                    s["streak"] = 0
                    return record(store, s, "changed", True)
                observed = probe()
                if observed != (DOWN, key, "idle"):
                    s.update(streak=0, health=observed[0])
                    if observed[:2] == ("ready", key):
                        return record(store, s, "reconnected")
                    return record(store, s, "changed", True)
            arm(store, s)
            if restart(target, key):
                s.update(circuit=False, health="ready")
                return record(store, s, "recovered")
            return record(store, s, "recovery_failed", True)
    except ERRORS as error:
        reason = "busy" if str(error) == "DEPENDENCY_BUSY" else "unknown"
        record(store, s, "recovery_failed" if s["circuit"] else reason, True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    for action in ("run", "status", "dry-run", "clear-circuit"):
        group.add_argument("--" + action, action="store_true")
    args = parser.parse_args()
    os.environ["PATH"] = os.pathsep.join(["/opt/homebrew/bin", str(Path.home() / ".local/bin"),
                                         "/usr/local/bin", os.environ.get("PATH", os.defpath)])
    if args.dry_run:
        health, _, activity = probe()
        print(json.dumps(dict(health=health, activity=activity, read_only=True)))
        return 0 if health == "ready" else 10
    root = upstream.state_root().parent / "bridge-watchdog"
    if args.status:
        s = load(upstream.Store(root, readonly=True))
        s.pop("binding", None)
        print(json.dumps(s))
        return 0
    store = upstream.Store(root)
    try:
        with store.lock("run", blocking=False):
            try:
                s = load(store)
            except ERRORS:
                # Quarantine by refusing to alter a damaged ledger. Keep the
                # alert separate so corrupt history cannot reset the limits.
                if not store.read("invalid-state.json").get("active"):
                    store.write("invalid-state.json", {"active": True})
                    print(receipt("invalid_state", True))
                else:
                    print("巡检账本仍不可读，已保留现场。")
                return 0 if args.run else 78
            if (root / "invalid-state.json").exists() and store.read("invalid-state.json").get("active"):
                store.write("invalid-state.json", {"active": False})
            run = os.environ.get("AGENT_AUTOLOOP_RUN", "")
            if args.run and run.isdecimal():
                if s.get("run") == run and s.get("last", {}).get("result") != "restart_pending":
                    # Replay only the same run's receipt. Autoloop deduplicates
                    # by run and key if the worker lost stdout after commit.
                    if s.get("notice_run") == run and s.get("alert"):
                        print(receipt(s["alert"]["result"], s["alert"]["circuit"]))
                    else:
                        print("本轮已记录。")
                    return 0
                s["run"] = run
            if args.clear_circuit:
                health, key, _ = probe()
                if health != "ready" or key != s.get("binding"):
                    print("原绑定未确认恢复，保留熔断。")
                    return 78
                s.update(circuit=False, streak=0, health=health, slot=None)
                record(store, s, "cleared")
            else:
                tick(store, s)
    except upstream.MaintenanceError as error:
        if str(error) != "DEPENDENCY_BUSY":
            raise
        print("已有巡检在运行。")
        return 0 if args.run else 75
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ERRORS:
        if "--run" in sys.argv:
            print(receipt("storage"))
        else:
            print("watchdog_state_unavailable", file=sys.stderr)
            sys.exit(78)
