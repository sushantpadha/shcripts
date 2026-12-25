#!/usr/bin/env python3
"""Open any .md file in Obsidian, inside a vault or not ("Open With" handler).

Run once with no args to add "Obsidian (any file)" to Open With.
Files already in a known vault open in place. Others (and files in hidden
folders, which Obsidian ignores) are symlinked into <vault>/_external/, so
edits save to the original. Caveats: Obsidian may not notice outside changes
to a linked file while it is open; delete links in _external/ whenever.
OBSIDIAN_VAULT in .env sets the vault for outside files.
"""
import hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import quote

SELF = Path(__file__).resolve()
ROOT = Path(os.environ.get("SHCRIPTS_DIR") or SELF.parents[2])
HOME = Path.home()


def setting(key, default):
    env = ROOT / ".env"
    text = env.read_text() if env.exists() else ""
    m = re.search(rf"^{key}=[\"']?([^\"'\n]+)", text, re.M)
    return os.environ.get(key) or (m[1] if m else default)


def install():
    apps = HOME / ".local/share/applications"
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "obsidian-open.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Obsidian (any file)\nIcon=obsidian\n"
        f'Exec=/usr/bin/python3 "{SELF}" %F\nMimeType=text/markdown;\nTerminal=false\n')
    print("\033[32mAdded 'Obsidian (any file)' to Open With.\033[0m Make it the default:\n"
          "  xdg-mime default obsidian-open.desktop text/markdown")


def in_vault(f):
    conf = HOME / ".config/obsidian/obsidian.json"
    vaults = json.loads(conf.read_text())["vaults"].values() if conf.exists() else []
    return any(f.is_relative_to(v["path"]) and
               not any(p.startswith(".") for p in f.relative_to(v["path"]).parts)
               for v in vaults)


def open_file(f):
    if not in_vault(f):
        vault = Path(setting("OBSIDIAN_VAULT", "/mnt/data/vault")).expanduser()
        if not vault.is_dir():
            sys.exit(f"Vault not found: {vault}")
        # hash keeps same-named files (AGENTS.md) apart
        tag = hashlib.sha1(str(f).encode()).hexdigest()[:6]
        link = vault / "_external" / f"{f.stem.lstrip('.')} ({f.parent.name.lstrip('.')} {tag}).md"
        link.parent.mkdir(exist_ok=True)
        if not link.is_symlink():
            link.symlink_to(f)
            time.sleep(1)  # let Obsidian index it
        f = link
    subprocess.run(["xdg-open", "obsidian://open?path=" + quote(str(f), safe="")], check=True)


if len(sys.argv) == 1:
    install()
for arg in sys.argv[1:]:
    try:
        open_file(Path(arg).resolve(strict=True))
    except (Exception, SystemExit) as e:
        print(e, file=sys.stderr)
        subprocess.run(["notify-send", "obsidian-open", str(e)])
