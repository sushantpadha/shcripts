#!/usr/bin/python3
import asyncio
import datetime
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

import gi
from websockets.exceptions import InvalidStatusCode, WebSocketException
from websockets.legacy.client import connect

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3 as AppIndicator, GLib, Gtk

DATA = Path(os.environ.get("T3CODE_HOME", Path.home() / ".t3")) / "userdata"
RUNTIME = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "t3code-tray"
USAGE = RUNTIME / "node_modules/.bin/ccusage"


def is_loopback_http(origin):
    return (origin.scheme == "http" and origin.hostname in {"127.0.0.1", "::1", "localhost"}
            and origin.username is None)


def service_status():
    unit = subprocess.check_output(
        ["systemctl", "--user", "show", "t3code.service", "-p", "LoadState", "-p", "ActiveState",
         "-p", "ControlGroup"],
        text=True, timeout=3,
    ).splitlines()
    properties = dict(line.split("=", 1) for line in unit)
    if properties.get("LoadState") == "not-found":
        return "User service not installed"
    active = properties.get("ActiveState")
    group = properties.get("ControlGroup")
    if active in {"inactive", "failed"}:
        return "Failed" if active == "failed" else "Off"

    try:
        runtime = json.loads((DATA / "server-runtime.json").read_text())
        memberships = (Path("/proc") / str(int(runtime["pid"])) / "cgroup").read_text()
        origin = urlsplit(runtime["origin"])
        if not is_loopback_http(origin):
            return "Health check unavailable"
        with urlopen(f"{origin.scheme}://{origin.netloc}/api/auth/session", timeout=2) as response:
            if "authenticated" not in json.load(response):
                return "Waiting for backend"
        in_unit = any(path == group for _, _, path in
                      (line.split(":", 2) for line in memberships.splitlines()))
        return "Ready" if in_unit else "Waiting for desktop backend"
    except (OSError, ValueError, KeyError):
        return "Waiting for backend"


def thread_counts():
    with closing(sqlite3.connect((DATA / "statev2.sqlite").as_uri() + "?mode=ro",
                                 uri=True, timeout=1)) as connection:
        return connection.execute("""
            WITH running AS (
                SELECT DISTINCT thread_id
                FROM orchestration_v2_projection_provider_turns
                WHERE status = 'running' AND completed_at IS NULL
            ),
            waiting AS (
                SELECT DISTINCT thread_id
                FROM orchestration_v2_projection_runtime_requests
                WHERE resolved_at IS NULL
            )
            SELECT
                (SELECT count(*) FROM running WHERE thread_id NOT IN (SELECT thread_id FROM waiting)),
                (SELECT count(*) FROM waiting)
        """).fetchone()


def usage_today():
    today = datetime.date.today().strftime("%Y%m%d")
    report = json.loads(subprocess.check_output(
        [str(RUNTIME / "node"), str(USAGE), "daily", "--offline", "--json", "--since", today, "--until", today],
        text=True, stderr=subprocess.DEVNULL, timeout=30,
    ))
    return sum(day["totalTokens"] for day in report["daily"])


class LimitReader:
    def __init__(self):
        self.token = None
        self.renew_at = 0

    async def providers(self):
        runtime = json.loads((DATA / "server-runtime.json").read_text())
        origin = urlsplit(runtime["origin"])
        if not is_loopback_http(origin):
            raise ValueError("Expected a loopback T3 backend")
        if time.monotonic() >= self.renew_at:
            cli = shutil.which("t3") or str(DATA.parent / "bin/t3")
            self.token = subprocess.check_output(
                [cli, "auth", "session", "issue", "--base-dir", str(DATA.parent),
                 "--scope", "orchestration:read", "--ttl", "1d", "--label", "T3 Code tray",
                 "--token-only"],
                text=True, stderr=subprocess.DEVNULL, timeout=5,
            ).strip()
            self.renew_at = time.monotonic() + 23 * 3600
        try:
            async with connect(
                f"ws://{origin.netloc}/ws?orchestrationProtocol=2",
                extra_headers={"Authorization": f"Bearer {self.token}"},
                open_timeout=5, close_timeout=1, max_size=16 * 1024 * 1024,
            ) as socket:
                await socket.send(json.dumps({
                    "_tag": "Request", "id": "1", "tag": "server.getConfig",
                    "payload": {}, "headers": [],
                }))
                reply = json.loads(await asyncio.wait_for(socket.recv(), timeout=5))
        except InvalidStatusCode as error:
            if error.status_code in {401, 403}:
                self.renew_at = 0
            raise
        return reply["exit"]["value"]["providers"]

    def labels(self):
        try:
            providers = asyncio.run(self.providers())
            labels = []
            for provider in providers:
                if not provider["enabled"]:
                    continue
                name = provider.get("displayName") or provider["instanceId"]
                limits = provider.get("usageLimits") or {}
                windows = [window for window in limits.get("windows", [])
                           if window.get("windowDurationMins") == 300 or window["id"] == "five_hour"]
                if limits.get("unavailable") or not windows:
                    labels.append(f"{name} (5h): Unavailable")
                    continue
                for window in windows:
                    label = name if len(windows) == 1 else f"{name} / {window['label']}"
                    label = f"{label} (5h): {100 - window['usedPercent']:g}% left"
                    try:
                        reset = datetime.datetime.fromisoformat(window.get("resetsAt") or "").timestamp()
                    except (ValueError, OverflowError, OSError):
                        pass
                    else:
                        hours, minutes = divmod(max(0, math.ceil((reset - time.time()) / 60)), 60)
                        countdown = f"{minutes} minute" + ("s" if minutes != 1 else "")
                        if hours:
                            hour_label = "hour" if hours == 1 else "hours"
                            countdown = f"{hours} {hour_label} {countdown}"
                        label += f", resets in {countdown}"
                    labels.append(label)
            return labels or ["5h limits: No agents enabled"]
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError, WebSocketException):
            return ["5h limits: Unavailable"]


class Tray:
    def __init__(self):
        self.indicator = AppIndicator.Indicator.new(
            "t3code-service-tray", "t3code",
            AppIndicator.IndicatorCategory.APPLICATION_STATUS,
        )
        self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        menu = Gtk.Menu()
        self.status = self.add_item(menu, "T3 service: Checking…")
        self.running = self.add_item(menu, "Running threads: —")
        self.waiting = self.add_item(menu, "Waiting for input: —")
        self.usage = self.add_item(menu, "Tokens today (local CLI): Checking…")
        self.menu = menu
        self.limit_reader = LimitReader()
        self.limit_rows = [self.add_item(menu, "5h limits: Checking…")]
        self.limit_separator = Gtk.SeparatorMenuItem()
        menu.append(self.limit_separator)
        self.add_item(menu, "Open T3 Code", lambda: subprocess.Popen(
            ["gtk-launch", "t3code"], start_new_session=True))
        self.add_item(menu, "Restart T3 service", lambda: subprocess.Popen(
            ["systemctl", "--user", "restart", "t3code.service"], start_new_session=True))
        self.add_item(menu, "Quit indicator", Gtk.main_quit)
        menu.show_all()
        self.indicator.set_menu(menu)
        self.refresh_status()
        self.refresh_usage()
        self.refresh_limits()
        GLib.timeout_add_seconds(10, self.refresh_status)
        GLib.timeout_add_seconds(120, self.refresh_usage)
        GLib.timeout_add_seconds(120, self.refresh_limits)

    @staticmethod
    def add_item(menu, label, callback=None, position=-1):
        item = Gtk.MenuItem(label=label)
        item.set_sensitive(callback is not None)
        if callback:
            item.connect("activate", lambda _: callback())
        menu.insert(item, position)
        return item

    def refresh_status(self):
        def work():
            try:
                status = service_status()
            except (ValueError, OSError, subprocess.SubprocessError):
                status = "Status unavailable"
            try:
                counts = thread_counts()
            except sqlite3.Error:
                counts = ("Unavailable", "Unavailable")
            GLib.idle_add(self.show_status, status, *counts)
        threading.Thread(target=work, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def show_status(self, status, running, waiting):
        self.status.set_label(f"T3 service: {status}")
        self.running.set_label(f"Running threads: {running}")
        self.waiting.set_label(f"Waiting for input: {waiting}")

    def refresh_usage(self):
        def work():
            try:
                value = f"{usage_today():,}"
            except (ValueError, KeyError, OSError, subprocess.SubprocessError):
                value = "Unavailable"
            GLib.idle_add(self.usage.set_label, f"Tokens today (local CLI): {value}")
        threading.Thread(target=work, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def refresh_limits(self):
        def work():
            GLib.idle_add(self.show_limits, self.limit_reader.labels())
        threading.Thread(target=work, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def show_limits(self, labels):
        for item in self.limit_rows:
            item.destroy()
        position = self.menu.get_children().index(self.limit_separator)
        self.limit_rows = []
        for offset, label in enumerate(labels):
            item = self.add_item(self.menu, label, position=position + offset)
            item.show()
            self.limit_rows.append(item)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        print(service_status(), thread_counts(), usage_today())
        print(*LimitReader().labels(), sep="\n")
    else:
        Tray()
        Gtk.main()
