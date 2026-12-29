#!/usr/bin/env python3
"""Big Trash: every trash on this machine in one window. Restore, delete forever or empty all.

Reads the freedesktop trash folders directly (home trash and each mount's .Trash-<uid>),
so it works with trash-put, gio and Files alike. Stdlib only (tkinter).
"""
import os
import shutil
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from urllib.parse import unquote

UID = os.getuid()
HOME_TRASH = Path.home() / ".local/share/Trash"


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


def dir_size(p):
    total = 0
    if p.is_symlink() or p.is_file():
        return p.lstat().st_size
    for root, _dirs, files in os.walk(p):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def load_items():
    items = []
    for label, topdir, tdir in trash_dirs():
        info_dir, files_dir = tdir / "info", tdir / "files"
        if not info_dir.is_dir() or not files_dir.is_dir():
            continue
        for info in info_dir.glob("*.trashinfo"):
            meta = {}
            for line in info.read_text(errors="replace").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    meta[k.strip()] = v.strip()
            name = info.name[: -len(".trashinfo")]
            stored = files_dir / name
            if not (stored.exists() or stored.is_symlink()):
                continue
            original = unquote(meta.get("Path", ""))
            if original and not original.startswith("/") and topdir is not None:
                original = str(topdir / original)  # spec: relative paths are relative to the volume
            items.append({
                "name": name,
                "original": original,
                "deleted": meta.get("DeletionDate", "")[:19],
                "where": label,
                "stored": stored,
                "info": info,
                "size": None,
            })
    items.sort(key=lambda i: i["deleted"], reverse=True)
    return items


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


class TrashUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Big Trash")
        self.geometry("980x560")
        self.minsize(720, 380)
        icon = Path(__file__).with_name("big-trash-ui.png")
        if icon.exists():
            self._icon = tk.PhotoImage(file=str(icon))  # keep a reference or Tk drops it
            self.iconphoto(True, self._icon)
        self.items = []
        self.shown = []

        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Big Trash", font=("", 16, "bold")).pack(side="left")
        self.summary = ttk.Label(top, text="")
        self.summary.pack(side="left", padx=12)
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.fill())
        ttk.Entry(top, textvariable=self.search, width=28).pack(side="right")
        ttk.Label(top, text="Search").pack(side="right", padx=6)

        cols = ("name", "where", "deleted", "size", "original")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", selectmode="extended")
        for c, text, w in (("name", "Name", 220), ("where", "Trash on", 110),
                           ("deleted", "Deleted", 150), ("size", "Size", 90),
                           ("original", "Original location", 330)):
            self.tree.heading(c, text=text)
            self.tree.column(c, width=w, anchor="e" if c == "size" else "w")
        self.tree.pack(fill="both", expand=True, padx=10)
        self.tree.bind("<Double-1>", lambda _e: self.restore())

        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="Restore", command=self.restore).pack(side="left")
        ttk.Button(bar, text="Restore to...", command=self.restore_to).pack(side="left", padx=6)
        ttk.Button(bar, text="Delete forever", command=self.delete_selected).pack(side="left")
        ttk.Button(bar, text="Empty trash", command=self.empty_all).pack(side="right")
        ttk.Button(bar, text="Refresh", command=self.reload).pack(side="right", padx=6)

        self.status = ttk.Label(self, text="", padding=(10, 0, 10, 8))
        self.status.pack(fill="x")
        self.bind("<Delete>", lambda _e: self.delete_selected())
        self.bind("<Return>", lambda _e: self.restore())
        self.reload()

    # data
    def reload(self):
        self.status.config(text="Reading trash folders...")
        self.update_idletasks()
        self.items = load_items()
        for it in self.items:
            if it["size"] is None:
                it["size"] = dir_size(it["stored"])
        self.fill()

    def fill(self):
        q = self.search.get().lower()
        self.tree.delete(*self.tree.get_children())
        self.shown = [i for i in self.items if not q or q in i["name"].lower() or q in i["original"].lower()]
        for idx, it in enumerate(self.shown):
            self.tree.insert("", "end", iid=str(idx), values=(
                it["name"], it["where"], it["deleted"].replace("T", " "), human(it["size"]), it["original"]))
        total = sum(i["size"] for i in self.items)
        self.summary.config(text=f"{len(self.items)} items, {human(total)}")
        self.status.config(text=f"Showing {len(self.shown)} of {len(self.items)}. "
                                "Double-click or Enter to restore. Del deletes forever.")

    def selected(self):
        return [self.shown[int(i)] for i in self.tree.selection()]

    # actions
    def restore(self, target=None):
        sel = self.selected()
        if not sel:
            return messagebox.showinfo("Trash", "Select something first.")
        for it in sel:
            dest = target or it["original"]
            if not dest:
                messagebox.showerror("Trash", f"Unknown original path for {it['name']}. Use 'Restore to...'.")
                continue
            dest = Path(dest)
            if target is None and not dest.parent.exists():
                ok = messagebox.askyesno("Trash", f"The folder {dest.parent} no longer exists.\n"
                                                  "Recreate it and restore there?")
                if not ok:
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() or dest.is_symlink():
                dest = dest.with_name(f"{dest.stem} (restored){dest.suffix}")
            try:
                shutil.move(str(it["stored"]), str(dest))
                it["info"].unlink(missing_ok=True)
            except OSError as e:
                messagebox.showerror("Trash", f"Could not restore {it['name']}:\n{e}")
        self.reload()

    def restore_to(self):
        sel = self.selected()
        if not sel:
            return messagebox.showinfo("Trash", "Select something first.")
        folder = simpledialog.askstring("Restore to", "Full path of the folder to restore into:",
                                        initialvalue=str(Path.home() / "Restored"), parent=self)
        if not folder:
            return
        Path(folder).mkdir(parents=True, exist_ok=True)
        dest_dir = Path(folder)
        for it in sel:
            target = dest_dir / it["name"]
            try:
                if target.exists() or target.is_symlink():
                    target = target.with_name(f"{target.stem} (restored){target.suffix}")
                shutil.move(str(it["stored"]), str(target))
                it["info"].unlink(missing_ok=True)
            except OSError as e:
                messagebox.showerror("Trash", f"Could not restore {it['name']}:\n{e}")
        self.reload()

    def delete_selected(self):
        sel = self.selected()
        if not sel:
            return messagebox.showinfo("Trash", "Select something first.")
        size = human(sum(i["size"] for i in sel))
        if not messagebox.askyesno("Delete forever",
                                   f"Delete {len(sel)} item(s) ({size}) permanently?\nThis cannot be undone."):
            return
        self.purge(sel)

    def empty_all(self):
        if not self.items:
            return messagebox.showinfo("Trash", "Trash is already empty.")
        size = human(sum(i["size"] for i in self.items))
        if not messagebox.askyesno("Empty trash",
                                   f"Permanently delete everything in every trash ({len(self.items)} items, {size})?\n"
                                   "This cannot be undone."):
            return
        self.purge(list(self.items))

    def purge(self, items):
        for it in items:
            try:
                p = it["stored"]
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink()
                it["info"].unlink(missing_ok=True)
            except OSError as e:
                messagebox.showerror("Trash", f"Could not delete {it['name']}:\n{e}")
        self.reload()


if __name__ == "__main__":
    TrashUI().mainloop()
