"""Guard the existing Autoloop registrar against drift. Never write shared rules here."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

PROJECT = "lookup-bridge-watchdog"
FRAGMENT = Path(__file__).resolve().parents[1] / "config/autoloop.json"
EMPTY = {"rules": []}


def normalized(rules):
    return {**rules, **{k: sorted(rules.get(k, []), key=lambda r: r["name"])
                        for k in ("rules", "elsewhere")}}


def register(action):
    source = Path.home() / ".local/share/chezmoi"
    host = runpy.run_path(str(source / "dot_local/share/agent-autoloop/runtime.py"))
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    os.environ["PATH"] = os.pathsep.join(["/opt/homebrew/bin", str(Path.home() / ".local/bin"),
                                         os.environ.get("PATH", os.defpath)])
    # Serialize this project's preflight and registrar call. The host itself
    # owns configuration.lock and the durable journal for the actual commit.
    fd = os.open(host["HOME"] / "projects", os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        apply_registration(action, source, host)
    finally:
        os.close(fd)


def apply_registration(action, source, host):
    base, read, merge = host["HOME"], host["read"], host["merge_rules"]
    snapshot = host["installed_commit"](base)
    if (base / "registration-pending.json").exists():
        raise SystemExit("Unfinished registration. Inspect the host first.")
    def sources():
        return {p.stem: read(p) for p in sorted((base / "projects").glob("*.json"))}
    before = sources()
    fragments = before.copy()
    live, root = read(base / "rules.json"), read(base / "base-rules.json")
    if normalized(merge(root, fragments.values())) != normalized(live):
        raise SystemExit("Live rules differ from project fragments. No registration.")
    fragment = read(FRAGMENT)
    rule, = fragment["rules"]
    if (set(fragment["agents"]) != {PROJECT} or rule["name"] != PROJECT or rule["to"] != PROJECT
            or rule.get("channels") != ["feishu"] or fragment.get("channels") or fragment.get("sources")
            or fragment.get("elsewhere") or fragment["agents"][PROJECT]["use"] != "command"):
        raise SystemExit("Unexpected project scope.")
    previous = fragments.pop(PROJECT, EMPTY)
    if previous not in (EMPTY, fragment) or PROJECT in merge(root, fragments.values())["agents"]:
        raise SystemExit("Project identity conflict. No registration.")
    new = EMPTY if action == "uninstall" else fragment
    if new != EMPTY and len(live["channels"].get("feishu", {}).get("answerers", [])) != 1:
        raise SystemExit("Expected the existing single-owner Feishu channel.")
    candidate = merge(root, [*fragments.values(), new])
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "candidate.json"
        path.write_text(json.dumps(candidate))
        host["cli"](base, ["check", str(path)])
        explanation = host["cli"](base, ["rules", "explain", str(path)])
        print(next((line for line in explanation.splitlines() if line.strip().startswith(PROJECT + "：")),
                   "No watchdog rule in candidate."))
        if action == "install":
            cwd = Path(rule["cwd"]).expanduser().resolve()
            if cwd != FRAGMENT.parents[1]:
                raise SystemExit("Unexpected worker directory.")
            subprocess.run([*fragment["agents"][PROJECT]["command"][:-1], "--dry-run"],
                           cwd=cwd, check=True)
        if (live != read(base / "rules.json") or root != read(base / "base-rules.json")
                or before != sources() or (base / "registration-pending.json").exists()
                or snapshot != host["installed_commit"](base)):
            raise SystemExit("Rules or runtime changed during preflight.")
        if action == "check" or previous == new:
            return
        if read(FRAGMENT) != fragment:
            raise SystemExit("Rules changed during preflight.")
        path.write_text(json.dumps(new))
        subprocess.run([source / "bin/restore", "autoloop", "register", PROJECT, path], check=True)
    if (normalized(read(base / "rules.json")) != normalized(candidate)
            or sources() != {**fragments, PROJECT: new}
            or (base / "registration-pending.json").exists()):
        raise SystemExit("Unexpected post-registration rules. Check concurrent changes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "install", "uninstall"))
    register(parser.parse_args().action)
