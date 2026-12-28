#!/usr/bin/python3
"""Say hi to each AI subscription once its 5-hour limit has reset.

A systemd timer runs this every 5 minutes. A provider is only queried once its
saved reset time has passed; until then the run just logs the time remaining.
`--dry-run` shows what it would send.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home()
STATE = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "limit-ping.json"
WINDOW = 5 * 3600
PROMPT = "Reply with just `Hi.`"

# systemd starts us with a bare PATH; codex and its node live under nvm.
nvm = sorted(HOME.glob(".nvm/versions/node/v*/bin"),
             key=lambda p: [int(n) for n in re.findall(r"\d+", p.parent.name)])
os.environ["PATH"] = os.pathsep.join(
    [str(HOME / ".local/bin"), *map(str, nvm[-1:]), os.environ.get("PATH", "/usr/bin:/bin")])


def run(cmd, cwd, stdin=""):
    return subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True,
                          text=True, timeout=180, check=True).stdout


# Each reader returns (percent used, reset epoch or None) for the 5-hour window.
# None of them spends tokens.

def read_claude(cwd):
    text = json.loads(run(["claude", "-p", "/usage", "--safe-mode", "--output-format", "json",
                           "--no-session-persistence"], cwd))["result"]
    line = re.search(r"^Current session: (\d+)% used(.*)$", text, re.M)
    if not line:
        raise ValueError(f"no session line in /usage: {text[:200]!r}")
    reset = re.search(r"resets (?:(\w{3} \d+), )?(\d+(?::\d+)?[ap]m) \(([^)]+)\)", line[2])
    if not reset:
        return int(line[1]), None
    day, clock, zone = reset.groups()
    now = datetime.datetime.now(ZoneInfo(zone))
    at = datetime.datetime.strptime(clock, "%I:%M%p" if ":" in clock else "%I%p")
    when = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    if day:
        date = datetime.datetime.strptime(f"{day} {now.year}", "%b %d %Y")
        when = when.replace(month=date.month, day=date.day)
        if when < now - datetime.timedelta(days=180):
            when = when.replace(year=now.year + 1)
    elif when < now:
        when += datetime.timedelta(days=1)
    return int(line[1]), when.timestamp()


def read_codex(cwd):
    requests = [
        {"method": "initialize", "id": 1, "params": {"clientInfo": {"name": "limit-ping", "version": "1"}}},
        {"method": "initialized"},
        {"method": "account/rateLimits/read", "id": 2},
    ]
    server = subprocess.Popen(["codex", "app-server"], cwd=cwd, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    # The server exits when stdin closes, so keep it open until the reply arrives.
    watchdog = subprocess.Popen(["sh", "-c", f"sleep 60; kill {server.pid}"])
    try:
        server.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
        server.stdin.flush()
        for line in server.stdout:
            reply = json.loads(line)
            if reply.get("id") == 2:
                window = reply["result"]["rateLimits"]["primary"]
                return window["usedPercent"], window.get("resetsAt")
        raise ValueError("codex app-server sent no rate limits")
    finally:
        watchdog.kill()
        server.kill()
        server.wait()
        watchdog.wait()


def read_antigravity(cwd):
    report = json.loads(run(["agy", "usage", "--json"], cwd))
    for group in report["command"]["data"]["groups"]:
        for bucket in group["buckets"]:
            if bucket["id"] == "gemini-5h":
                reset = bucket.get("reset_time")
                if reset:
                    reset = datetime.datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp()
                return round(100 * (1 - bucket["remaining_fraction"]), 1), reset
    raise ValueError("no gemini-5h bucket in agy usage")


PROVIDERS = {
    "claude": (read_claude, ["claude", "-p", PROMPT, "--model", "haiku", "--effort", "low",
                             "--safe-mode", "--tools", "", "--system-prompt", "Be brief.", "--no-session-persistence"]),
    "codex": (read_codex, ["codex", "exec", "--ephemeral", "--skip-git-repo-check",
                           "--ignore-user-config", "-m", "gpt-6-luna", "--sandbox", "read-only",
                           "-c", "model_reasoning_effort=low", PROMPT]),
    "antigravity": (read_antigravity, ["agy", "-p", PROMPT, "--model", "gemini-4-hydrogen-low",
                                       "--mode", "plan", "--print-timeout", "2m"]),
}


def log(name, message):
    print(f"{name}: {message}", flush=True)


def clock(epoch):
    return datetime.datetime.fromtimestamp(epoch).strftime("%a %H:%M")


def remaining(epoch):
    hours, minutes = divmod(max(0, round((epoch - time.time()) / 60)), 60)
    return f"{hours}h{minutes:02d}m (at {clock(epoch)})"


def check(name, entry, cwd, dry_run):
    """Ping one provider if due, updating its saved `next` and `checked` times."""
    now = time.time()
    checked = clock(entry["checked"]) if "checked" in entry else "never"
    if now < entry.get("next", 0):
        log(name, f"resets in {remaining(entry['next'])}, limit last checked {checked}")
        return
    read, ping = PROVIDERS[name]
    used, reset = read(cwd)
    entry["checked"] = now
    log(name, f"checked limit: {used}% used (previous check {checked})")
    # A window already in use (by you, or with nothing left) needs no ping.
    if used > 0 and reset and reset > now:
        entry["next"] = reset
        log(name, f"window already running, resets in {remaining(reset)}")
        return
    if dry_run:
        log(name, "would send the message")
        return
    answer = run(ping, cwd).strip()
    log(name, f"sent, got {answer[:80]!r}")
    # The message went through, so wait a full window even if the read below fails.
    entry["next"] = now + WINDOW
    try:
        reset = read(cwd)[1]
        entry["checked"] = time.time()
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as error:
        log(name, f"could not read the new reset time: {error}")
        reset = None
    if reset and reset > now:
        entry["next"] = reset
    log(name, f"resets in {remaining(entry['next'])}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="read limits, send nothing")
    parser.add_argument("providers", nargs="*", help=f"default: {' '.join(PROVIDERS)}")
    args = parser.parse_args()
    if unknown := set(args.providers) - set(PROVIDERS):
        parser.error(f"unknown provider: {', '.join(unknown)}")
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        state = {}
    failed = False
    with tempfile.TemporaryDirectory() as cwd:
        for name in args.providers or PROVIDERS:
            entry = state.get(name)
            entry = state[name] = entry if isinstance(entry, dict) else {}
            try:
                check(name, entry, cwd, args.dry_run)
            except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as error:
                detail = (getattr(error, "stderr", None) or "").strip()[-300:]
                log(name, f"failed, retrying next run: {error} {detail}")
                failed = True
            if not args.dry_run:
                STATE.parent.mkdir(parents=True, exist_ok=True)
                STATE.write_text(json.dumps(state))
    raise SystemExit(failed)


if __name__ == "__main__":
    main()
