#!/usr/bin/env python3
"""Big Trash: every trash on this machine in one window.

Restore, restore to a folder, delete forever, empty all. Search, filter by size and
deleted time, sort by any column, mark items as important (kept by Empty trash).

Filters:
  Size      > 100MB   bigger than 100 MB      < 2G   smaller than 2 GB
  Deleted   > 3d      deleted more than 3 days ago    < 6h   deleted in the last 6 hours
  units: size B KB MB GB TB, time m h d w mo y.

Reads the freedesktop trash folders directly (home trash and each mount's .Trash-<uid>),
so it works with trash-put, gio and Files alike. Stdlib only (tkinter).
"""
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
from tkinter import messagebox, simpledialog, ttk
from urllib.parse import unquote

UID = os.getuid()
HOME_TRASH = Path.home() / ".local/share/Trash"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "big-trash" / "important.json"
ROOT = Path(os.environ.get("SHCRIPTS_DIR") or Path(__file__).resolve().parents[2])
LOG_FILE = ROOT / "logs" / "desktop" / "big-trash.log"
LOG = logging.getLogger("big-trash")
ICON = Path(__file__).with_name("big-trash-ui.png")
LIST_LIMIT = 25  # rows shown in the delete confirmation before "and N more"

# colours
BG = "#f5f6f8"
FG = "#1f2328"
MUTED = "#6e7781"
ACCENT = "#0969da"       # blue: folders, selection summary
GREEN = "#1a7f37"        # restore, recent deletions
RED = "#cf222e"          # delete forever, warnings
AMBER_BG = "#fff1c2"     # important rows
AMBER_FG = "#7d4e00"
ROW_FOLDER = "#0550ae"

SIZE_UNITS = {"": 1, "b": 1, "k": 1024, "kb": 1024, "m": 1024**2, "mb": 1024**2,
              "g": 1024**3, "gb": 1024**3, "t": 1024**4, "tb": 1024**4}
AGE_UNITS = {"m": 60, "min": 60, "h": 3600, "hr": 3600, "d": 86400, "day": 86400, "days": 86400,
             "w": 604800, "wk": 604800, "mo": 2592000, "y": 31536000, "yr": 31536000}


def mount_points():
    points = []
    with open("/proc/self/mountinfo") as f:
        for line in f:
            points.append(line.split()[4].encode().decode("unicode_escape"))
    return points


def trash_dirs():
    """(label, topdir or None, trash path) for every trash folder that exists."""
    found = []
    if HOME_TRASH.is_dir():
        found.append(("Home", None, HOME_TRASH))
    for mp in mount_points():
        for cand in (Path(mp) / f".Trash-{UID}", Path(mp) / ".Trash" / str(UID)):
            try:
                if not cand.is_dir():
                    continue
                real = cand.resolve()
            except OSError:  # virtual mounts such as /sys/fs/pstore refuse the lookup
                continue
            if real != HOME_TRASH.resolve() and real not in [t[2].resolve() for t in found]:
                found.append(("/" if mp == "/" else mp, Path(mp), cand))
    return found


def dir_size(p, cancelled):
    total = 0

    def warn(error):
        LOG.warning("Folder size may be incomplete: %s", error)

    for root, _dirs, files in os.walk(p, onerror=warn):
        if cancelled.is_set():
            break
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except FileNotFoundError:
                LOG.debug("Entry disappeared while sizing %s", p)
            except OSError as e:
                warn(e)
    return total


def load_marks():
    try:
        return set(json.loads(STATE.read_text()))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError):
        LOG.warning("Could not read important marks", exc_info=True)
        return set()


def save_marks(marks):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(sorted(marks), indent=1))
    except OSError as e:
        LOG.exception("Could not save important marks")
        messagebox.showerror("Big Trash", f"Could not save important marks:\n{e}")


def load_items():
    items = []
    for label, topdir, tdir in trash_dirs():
        info_dir, files_dir = tdir / "info", tdir / "files"
        if not files_dir.is_dir():
            LOG.warning("Trash location has no files directory: %s", tdir)
            continue
        start_count = len(items)
        missing_info = unknown_dates = 0
        for stored in files_dir.iterdir():
            try:
                attrs = stored.lstat()
            except FileNotFoundError:
                LOG.debug("Entry disappeared during scan of %s", tdir)
                continue
            name = stored.name
            info = info_dir / (name + ".trashinfo")
            try:
                lines = info.read_text(errors="replace").splitlines()
            except FileNotFoundError:
                missing_info += 1
                lines = []
            except OSError as e:
                LOG.warning("Could not read trash metadata: %s", e)
                lines = []
            meta = {}
            for line in lines:
                if "=" in line:
                    k, v = line.split("=", 1)
                    meta[k.strip()] = v.strip()
            original = unquote(meta.get("Path", ""))
            if original and not original.startswith("/") and topdir is not None:
                original = str(topdir / original)  # spec: relative paths are relative to the volume
            try:
                dt = datetime.fromisoformat(meta.get("DeletionDate", "")[:19])
            except ValueError:
                dt = None
                unknown_dates += 1
            is_dir = stat.S_ISDIR(attrs.st_mode)
            items.append({
                "name": name,
                "original": original,
                "dt": dt,
                "deleted": dt.strftime("%Y-%m-%d %H:%M") if dt else "",
                "where": label,
                "stored": stored,
                "info": info,
                "key": str(stored),
                "is_dir": is_dir,
                "size": None if is_dir else attrs.st_size,
                "important": False,
            })
        LOG.debug("Found %d items in %s", len(items) - start_count, tdir)
        if missing_info or unknown_dates:
            LOG.warning("%s: %d items without metadata, %d without a valid deletion date",
                        tdir, missing_info, unknown_dates)
    items.sort(key=lambda i: i["dt"] or datetime.min, reverse=True)
    return items


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def total_size(items):
    total = human(sum(i["size"] or 0 for i in items))
    return f"{total} measured" if any(i["size"] is None for i in items) else total


def parse_size(text):
    """'100MB' -> bytes. Raises ValueError on bad input."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*", text)
    if not m or m.group(2).lower() not in SIZE_UNITS:
        raise ValueError(f"Size like 100MB or 2G, not '{text}'")
    return float(m.group(1)) * SIZE_UNITS[m.group(2).lower()]


def parse_age(text):
    """'3d' -> seconds. Raises ValueError on bad input."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+)\s*", text)
    if not m or m.group(2).lower() not in AGE_UNITS:
        raise ValueError(f"Time like 3d, 6h or 2w, not '{text}'")
    return float(m.group(1)) * AGE_UNITS[m.group(2).lower()]


class ConfirmDelete(tk.Toplevel):
    """Ask before any permanent delete. 'No' is the default: Enter and Escape both say no."""

    def __init__(self, parent, title, items, kept=0):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=BG)
        self.result = False
        self.transient(parent)
        ordered = sorted(items, key=lambda i: i["dt"] or datetime.min)
        dates = [i["deleted"] for i in ordered if i["dt"] is not None]
        unknown = len(items) - len(dates)
        LOG.debug("Delete confirmation for %d items; %d kept, %d undated",
                  len(items), kept, unknown)
        date_summary = "Deletion dates unknown"
        if dates:
            date_summary = (f"Deleted {dates[0]}" if dates[0] == dates[-1] else
                            f"Deleted from {dates[0]} to {dates[-1]}")
            if unknown:
                date_summary += f"  ·  Unknown date for {unknown} item(s)"
        folders = sum(1 for i in items if i["is_dir"])

        ttk.Label(self, text="Are you sure?", font=("", 15, "bold"), foreground=RED,
                  background=BG).pack(anchor="w", padx=16, pady=(14, 2))
        ttk.Label(self, text="This deletes the files for good. It cannot be undone.",
                  background=BG, foreground=FG).pack(anchor="w", padx=16)
        stats = (f"{len(items)} item(s)  ·  {folders} folder(s)  ·  {total_size(items)}\n"
                 f"{date_summary}")
        ttk.Label(self, text=stats, background=BG, foreground=ACCENT,
                  font=("", 11, "bold")).pack(anchor="w", padx=16, pady=(8, 6))
        if kept:
            ttk.Label(self, text=f"{kept} important item(s) will be kept.", background=BG,
                      foreground=AMBER_FG).pack(anchor="w", padx=16)

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=16, pady=6)
        lines = [f"{i['name']}   {human(i['size']) if i['size'] is not None else 'Unknown size'}"
                 f"   {i['deleted'] or 'Unknown date'}   {i['original']}"
                 for i in ordered[:LIST_LIMIT]]
        if len(ordered) > LIST_LIMIT:
            lines.append(f"... and {len(ordered) - LIST_LIMIT} more")
        text = tk.Text(frame, height=min(len(lines), 12) or 1, width=110, wrap="none",
                       bg="white", fg=FG, relief="flat", borderwidth=1)
        text.insert("1.0", "\n".join(lines))
        text.configure(state="disabled")
        text.pack(side="left", fill="both", expand=True)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=16, pady=(6, 14))
        no = tk.Button(bar, text="No, keep them", width=16, bg=GREEN, fg="white",
                       activebackground="#116329", activeforeground="white", relief="flat",
                       font=("", 11, "bold"), command=self.say_no)
        no.pack(side="right")
        tk.Button(bar, text="Yes, delete forever", width=20, bg="white", fg=RED,
                  activebackground="#ffebe9", relief="flat", highlightthickness=1,
                  highlightbackground=RED, command=self.say_yes).pack(side="right", padx=8)
        self.bind("<Escape>", lambda _e: self.say_no())
        self.bind("<Return>", lambda _e: self.say_no())
        self.protocol("WM_DELETE_WINDOW", self.say_no)
        no.focus_set()
        self.grab_set()
        self.wait_window()

    def say_no(self):
        self.result = False
        self.destroy()

    def say_yes(self):
        self.result = True
        self.destroy()


class BigTrash(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Big Trash")
        self.geometry("1080x600")
        self.minsize(820, 420)
        self.configure(bg=BG)
        if ICON.exists():
            self._icon = tk.PhotoImage(file=str(ICON))  # keep a reference or Tk drops it
            self.iconphoto(True, self._icon)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG)
        style.configure("Treeview", background="white", fieldbackground="white", foreground=FG, rowheight=24)
        style.configure("Treeview.Heading", background="#e6e9ee", foreground=FG, font=("", 10, "bold"))
        style.map("Treeview", background=[("selected", "#b6d7ff")], foreground=[("selected", FG)])
        style.configure("Restore.TButton", foreground=GREEN, font=("", 10, "bold"))
        style.configure("Danger.TButton", foreground=RED, font=("", 10, "bold"))
        style.configure("Empty.TButton", foreground="white", background=RED, font=("", 10, "bold"))
        style.map("Empty.TButton", background=[("active", "#a40e26")])

        self.items = []
        self.by_key = {}
        self.size_scan = None
        self.marks = load_marks()
        self.sort_col, self.sort_rev = "deleted", True
        self.headings = {"star": "★", "name": "Name", "where": "Trash on", "deleted": "Deleted",
                         "size": "Size", "original": "Original location"}
        self.keys = {
            "star": lambda i: (not i["important"], i["name"].lower()),
            "name": lambda i: i["name"].lower(),
            "where": lambda i: i["where"],
            "deleted": lambda i: i["dt"] or datetime.min,
            "size": lambda i: -1 if i["size"] is None else i["size"],
            "original": lambda i: i["original"].lower(),
        }

        head = ttk.Frame(self, padding=(10, 10, 10, 4))
        head.pack(fill="x")
        ttk.Label(head, text="Big Trash", font=("", 16, "bold")).pack(side="left")
        self.summary = ttk.Label(head, text="")
        self.summary.pack(side="left", padx=12)

        filt = ttk.Frame(self, padding=(10, 4))
        filt.pack(fill="x")
        self.search = tk.StringVar()
        self.size_op, self.size_val = tk.StringVar(value="any"), tk.StringVar()
        self.age_op, self.age_val = tk.StringVar(value="any"), tk.StringVar()
        self.imp_only = tk.BooleanVar(value=False)
        ttk.Label(filt, text="Search").pack(side="left")
        ttk.Entry(filt, textvariable=self.search, width=24).pack(side="left", padx=(4, 14))
        ttk.Label(filt, text="Size").pack(side="left")
        ttk.Combobox(filt, textvariable=self.size_op, values=("any", ">", "<"), width=5,
                     state="readonly").pack(side="left", padx=4)
        ttk.Entry(filt, textvariable=self.size_val, width=9).pack(side="left", padx=(0, 14))
        ttk.Label(filt, text="Deleted").pack(side="left")
        ttk.Combobox(filt, textvariable=self.age_op, values=("any", ">", "<"), width=5,
                     state="readonly").pack(side="left", padx=4)
        ttk.Entry(filt, textvariable=self.age_val, width=9).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(filt, text="Important only", variable=self.imp_only,
                        command=self.fill).pack(side="left")
        ttk.Button(filt, text="Clear", command=self.clear_filters).pack(side="right")
        for var in (self.search, self.size_op, self.size_val, self.age_op, self.age_val):
            var.trace_add("write", lambda *_: self.fill())

        body = ttk.Frame(self, padding=(10, 4))
        body.pack(fill="both", expand=True)
        cols = ("star", "name", "where", "deleted", "size", "original")
        self.tree = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        widths = {"star": 40, "name": 230, "where": 120, "deleted": 150, "size": 95, "original": 340}
        for c in cols:
            self.tree.heading(c, text=self.headings[c], command=lambda c=c: self.sort_by(c))
            self.tree.column(c, width=widths[c], anchor="e" if c == "size" else
                             ("center" if c == "star" else "w"))
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.tree.tag_configure("important", background=AMBER_BG, foreground=AMBER_FG)
        self.tree.tag_configure("folder", foreground=ROW_FOLDER)
        self.tree.tag_configure("recent", foreground=GREEN)
        self.tree.tag_configure("old", foreground=MUTED)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.update_selection_status())

        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="Restore", style="Restore.TButton", command=self.restore).pack(side="left")
        ttk.Button(bar, text="Restore to...", style="Restore.TButton", command=self.restore_to).pack(side="left", padx=6)
        ttk.Button(bar, text="Toggle important ★", command=self.toggle_important).pack(side="left")
        ttk.Button(bar, text="Delete forever", style="Danger.TButton", command=self.delete_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="Empty trash", style="Empty.TButton", command=self.empty_all).pack(side="right")
        ttk.Button(bar, text="Refresh", command=self.reload).pack(side="right", padx=6)

        self.status = ttk.Label(self, text="", padding=(10, 0, 10, 8), foreground=MUTED)
        self.status.pack(fill="x")
        # Deliberately no double-click action and no Delete-key shortcut: deleting always goes
        # through the Are you sure? dialog. Enter restores (moves back, nothing is removed).
        self.tree.bind("<Return>", lambda _e: self.restore())
        self.tree.bind("<Control-a>", lambda _e: self.tree.selection_set(self.tree.get_children()))
        self.reload()

    # data
    def report_callback_exception(self, exc_type, value, traceback):
        LOG.error("Tkinter callback failed", exc_info=(exc_type, value, traceback))
        super().report_callback_exception(exc_type, value, traceback)

    def reload(self):
        start = monotonic()
        if self.size_scan is not None:
            LOG.debug("Cancelling previous folder-size scan")
            self.size_scan.set()
            self.size_scan = None
        self.status.config(text="Reading trash folders...")
        self.update_idletasks()
        self.items = load_items()
        self.marks = {m for m in self.marks if any(i["key"] == m for i in self.items)}
        save_marks(self.marks)
        for it in self.items:
            it["important"] = it["key"] in self.marks
        self.by_key = {i["key"]: i for i in self.items}
        folders = [i["stored"] for i in self.items if i["is_dir"]]
        if folders:
            self.size_scan = Event()
        self.fill()
        LOG.debug("Loaded %d items (%d folders) in %.3fs", len(self.items), len(folders), monotonic() - start)
        if folders:
            self.scan_sizes(folders, self.size_scan)

    def scan_sizes(self, folders, cancelled):
        results = SimpleQueue()

        def scan():
            start = monotonic()
            sizes = {}
            for folder in folders:
                if cancelled.is_set():
                    return
                try:
                    sizes[str(folder)] = dir_size(folder, cancelled)
                except Exception:
                    LOG.exception("Could not calculate folder size: %s", folder)
            LOG.debug("Calculated %d of %d folder sizes in %.3fs", len(sizes), len(folders), monotonic() - start)
            results.put(sizes)

        def finish():
            if cancelled.is_set():
                return
            try:
                sizes = results.get_nowait()
            except Empty:
                self.after(50, finish)
                return
            for key, size in sizes.items():
                self.by_key[key]["size"] = size
            self.size_scan = None
            self.fill()

        Thread(target=scan, daemon=True).start()
        self.after(50, finish)

    def passes(self, it, text_terms, size_test, age_test):
        hay = f"{it['name']} {it['original']} {it['where']}".lower()
        if any(t not in hay for t in text_terms):
            return False
        if self.imp_only.get() and not it["important"]:
            return False
        if size_test and (it["size"] is None or not size_test(it["size"])):
            return False
        if age_test and not age_test(it["dt"]):
            return False
        return True

    def fill(self):
        self.errors = []
        terms = self.search.get().lower().split()
        size_test = self.make_test(self.size_op.get(), self.size_val.get(), parse_size, "size")
        age_test = self.make_test(self.age_op.get(), self.age_val.get(), parse_age, "deleted")
        selected = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        shown = [i for i in self.items if self.passes(i, terms, size_test, age_test)]
        shown.sort(key=self.keys[self.sort_col], reverse=self.sort_rev)
        self.shown = shown
        now = datetime.now()
        for it in shown:
            tags = []
            if it["important"]:
                tags.append("important")
            if it["is_dir"]:
                tags.append("folder")
            if it["dt"]:
                age = now - it["dt"]
                tags.append("recent" if age < timedelta(days=1) else "old" if age > timedelta(days=30) else "")
            tags = [t for t in tags if t]
            self.tree.insert("", "end", iid=it["key"], tags=tags, values=(
                "★" if it["important"] else "", it["name"], it["where"], it["deleted"],
                self.display_size(it), it["original"]))
        self.tree.selection_set([k for k in selected if self.tree.exists(k)])
        for c, text in self.headings.items():
            arrow = (" ▼" if self.sort_rev else " ▲") if c == self.sort_col else ""
            self.tree.heading(c, text=text + arrow)
        msg = f"Showing {len(shown)} of {len(self.items)}"
        if self.size_scan is not None:
            msg += "   ·   Calculating folder sizes…"
        if self.errors:
            msg += "   ⚠ " + "; ".join(self.errors)
        self.status.config(text=msg)
        self.update_selection_status()

    def display_size(self, it):
        if it["size"] is None:
            return "…" if self.size_scan is not None else "Unknown"
        return human(it["size"])

    def make_test(self, op, text, parse, what):
        if op == "any" or not text.strip():
            return None
        try:
            limit = parse(text)
        except ValueError as e:
            LOG.debug("Ignoring invalid %s filter", what)
            self.errors.append(f"{what} filter ignored: {e}")
            return None
        now = datetime.now()
        if what == "size":
            return (lambda s: s > limit) if op == ">" else (lambda s: s < limit)
        # deleted: "> 3d" means deleted more than 3d ago; "< 3d" means within the last 3d
        def age_ok(dt):
            if dt is None:
                return False
            age = (now - dt).total_seconds()
            return age > limit if op == ">" else age < limit
        return age_ok

    def clear_filters(self):
        self.imp_only.set(False)
        self.search.set("")
        self.size_op.set("any")
        self.size_val.set("")
        self.age_op.set("any")
        self.age_val.set("")

    def sort_by(self, col):
        if self.sort_col == col:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_col, self.sort_rev = col, col in ("deleted", "size")
        self.fill()

    def selected(self):
        return [self.by_key[k] for k in self.tree.selection() if k in self.by_key]

    def update_selection_status(self):
        sel = self.selected()
        if not sel:
            self.summary.config(text=f"{len(self.items)} items, {total_size(self.items)} in trash"
                                     f"   ·   showing {total_size(self.shown)}")
            return
        folders = sum(1 for i in sel if i["is_dir"])
        files = len(sel) - folders
        self.summary.config(text=f"Selected {len(sel)} ({files} file{'s' if files != 1 else ''}, "
                                 f"{folders} folder{'s' if folders != 1 else ''}): {total_size(sel)}")

    # actions
    def forget(self, items):
        self.marks -= {i["key"] for i in items}
        save_marks(self.marks)

    def restore(self, target=None):
        sel = self.selected()
        if not sel:
            return messagebox.showinfo("Big Trash", "Select something first.")
        for it in sel:
            dest = Path(target or it["original"]) if (target or it["original"]) else None
            if dest is None:
                LOG.warning("Cannot restore to original location: no path in %s", it["info"])
                messagebox.showerror("Big Trash", f"Unknown original path for {it['name']}. Use 'Restore to...'.")
                continue
            if target is None and not dest.parent.exists():
                if not messagebox.askyesno("Big Trash", f"The folder {dest.parent} no longer exists.\n"
                                                        "Recreate it and restore there?"):
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
            self.move_out(it, dest)
        self.reload()

    def restore_to(self):
        sel = self.selected()
        if not sel:
            return messagebox.showinfo("Big Trash", "Select something first.")
        folder = simpledialog.askstring("Restore to", "Full path of the folder to restore into:",
                                        initialvalue=str(Path.home() / "Restored"), parent=self)
        if not folder:
            return
        Path(folder).mkdir(parents=True, exist_ok=True)
        for it in sel:
            self.move_out(it, Path(folder) / it["name"])
        self.reload()

    def move_out(self, it, dest):
        target = dest
        number = 1
        while os.path.lexists(target):
            suffix = "restored" if number == 1 else f"restored {number}"
            target = dest.with_name(f"{dest.stem} ({suffix}){dest.suffix}")
            number += 1
        try:
            result = subprocess.run(
                ["mv", "--no-clobber", "--no-target-directory", "--", it["stored"], target],
                capture_output=True, text=True, errors="replace",
            )
            if result.returncode:
                raise OSError(result.stderr.strip() or f"Could not move to {target}")
            if os.path.lexists(it["stored"]):
                raise OSError(f"Could not move to {target}. The item is still in Trash.")
            it["info"].unlink(missing_ok=True)
            self.forget([it])
            LOG.debug("Restored one item%s", " under a new name" if target != dest else "")
        except OSError as e:
            LOG.exception("Restore failed for %s", it["stored"])
            messagebox.showerror("Big Trash", f"Could not restore {it['name']}:\n{e}")

    def toggle_important(self):
        sel = self.selected()
        if not sel:
            return messagebox.showinfo("Big Trash", "Select something first.")
        make = not all(i["important"] for i in sel)
        for it in sel:
            it["important"] = make
            (self.marks.add if make else self.marks.discard)(it["key"])
        save_marks(self.marks)
        self.fill()

    def delete_selected(self):
        sel = self.selected()
        if not sel:
            return messagebox.showinfo("Big Trash", "Select something first.")
        kept = sum(1 for i in sel if i["important"])
        todo = [i for i in sel if not i["important"]]
        if not todo:
            return messagebox.showinfo("Big Trash", "All selected items are marked important. Unmark them to delete.")
        if ConfirmDelete(self, "Delete forever?", todo, kept=kept).result:
            self.purge(todo)

    def empty_all(self):
        if not self.items:
            return messagebox.showinfo("Big Trash", "Trash is already empty.")
        todo = [i for i in self.items if not i["important"]]
        kept = len(self.items) - len(todo)
        if not todo:
            return messagebox.showinfo("Big Trash", "Everything left is marked important, so nothing was emptied.")
        if ConfirmDelete(self, "Empty trash?", todo, kept=kept).result:
            self.purge(todo)

    def purge(self, items):
        LOG.debug("Confirmed permanent deletion of %d items", len(items))
        for it in items:
            try:
                p = it["stored"]
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink()
                it["info"].unlink(missing_ok=True)
            except OSError as e:
                LOG.exception("Permanent deletion failed for %s", it["stored"])
                messagebox.showerror("Big Trash", f"Could not delete {it['name']}:\n{e}")
        self.forget(items)
        self.reload()


def main():
    log_error = None
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(LOG_FILE, encoding="utf-8", errors="backslashreplace")
    except OSError as e:
        handler = logging.StreamHandler()
        log_error = e
    logging.basicConfig(level=logging.DEBUG, handlers=[handler],
                        format="%(asctime)s %(levelname)s [%(process)d] %(message)s")
    if log_error is not None:
        LOG.warning("Could not open log file: %s", log_error)
    LOG.debug("Starting Big Trash")
    try:
        BigTrash().mainloop()
    except Exception:
        LOG.exception("Big Trash stopped with an unhandled error")
        raise
    finally:
        LOG.debug("Big Trash session ended")


if __name__ == "__main__":
    main()
