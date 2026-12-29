# shcripts

My scripts and system configs for one Linux laptop (Ubuntu, GNOME), with a terminal launcher to browse and run them.

What each script does: [GLOSSARY.md](GLOSSARY.md). Details live in each script's header.

Notes on the laptop itself (hardware, disk layout, where things live, services, the NVIDIA/CUDA setup) are in my vault at `/mnt/data/vault/OMEN`. Read them before running the cleanup, NVIDIA or swap scripts. If that path doesn't exist, ask the user where the machine notes are instead of guessing.

Some scripts need system tools: `rclone` (syncdrive), `fzf` and `fd-find` plus `wl-clipboard` or `xclip` (fzf-copy), `notify-send` (memory warnings and the weekly reminder), `pandoc` and `xdg-open` (weekly reminder), `kitty` (tray report button, changeable in `.env`).

## Layout

```text
launcher/   the TUI launcher and setup.sh
scripts/    what the launcher lists, one folder per category
utils/      helpers the scripts call (not listed in the launcher)
logs/       per-run logs and the memory log (gitignored)
.env        your config (gitignored), see Configuration
```

## Setup

```bash
export SHCRIPTS_DIR="$HOME/shcripts"      # any location
git clone https://github.com/sushantpadha/shcripts "$SHCRIPTS_DIR"
bash "$SHCRIPTS_DIR/launcher/setup.sh"
"$SHCRIPTS_DIR/.venv/bin/python" "$SHCRIPTS_DIR/launcher/launcher.py"
```

`setup.sh` creates `.venv` with the Python deps and adds an app menu entry. Commands in this README use `$SHCRIPTS_DIR`: put the `export` line in `~/.bashrc`.

The scripts don't need it. When it's unset they work out the repo root from their own location. GNOME shortcuts, the app menu and systemd don't read `~/.bashrc`, so `setup.sh` writes the path into the files it generates.

Syncdrive also needs an rclone remote: run `rclone config` and name it to match `SYNC_REMOTE` in `.env`.

## Services

`limit-ping` says hi to Claude, Codex and Antigravity once their 5-hour limits reset, so the next window starts right away. It needs the `claude`, `codex` and `agy` CLIs logged in. It checks every 5 minutes, and only queries a provider once its saved reset time has passed.

```bash
"$SHCRIPTS_DIR/scripts/ai/setup-limit-ping.sh"           # --revert removes it
journalctl --user -u limit-ping -f                       # time left, last check
"$SHCRIPTS_DIR/utils/ai/limit-ping.py" --dry-run         # send nothing
```

To start it at boot without logging in, run `loginctl enable-linger` once. Nothing is sent while the machine is asleep or off.

Memory log tray icon (turn on "Start at login" in its menu to autostart):

```bash
"$SHCRIPTS_DIR/scripts/memory/start-memlog-service.sh"
```

## Big Trash

One window that lists every trash on the machine (home, `/`, the data disks). It reads the trash folders directly, so it works with `trash-put` and GNOME Files alike.

- Search: every word must match the name, original path or trash name.
- Filters: `Size` and `Deleted` take an operator and a value, such as `> 100MB`, `< 2G`, `> 3d` (deleted more than 3 days ago) or `< 6h` (deleted in the last 6 hours). Units: B, KB, MB, GB, TB; m, h, d, w, mo, y.
- Sort: click any column heading. Click again to reverse.
- Selected items: the header shows the count, files and folders, and total size.
- Important: `Toggle important ★` marks items. Empty trash skips them. The marks are stored in `~/.local/state/big-trash/important.json`.
- Deleting is never one click. Delete forever and Empty trash open an "Are you sure?" window with the item count, total size, the oldest and newest deletion dates and a list of the items. "No, keep them" is the default: Enter and Escape say no.
- Double-click does nothing. Enter restores (moves back, nothing is removed).

```bash
"$SHCRIPTS_DIR/scripts/desktop/setup-big-trash-ui.sh"   # writes the desktop entry (~/.local/share/applications/big-trash-ui.desktop) and icon; --revert removes them
/usr/bin/python3 "$SHCRIPTS_DIR/scripts/desktop/big-trash-ui.py"   # run it directly
```

## Configuration

Secrets, machine values (IPs, users, paths) and tunables go in `.env`, which is gitignored. `.env.example` lists every variable with a placeholder or default.

```bash
cp .env.example .env
```

`.env` has one `### global ###` section, then one `### <category> ###` section per `scripts/<category>/`, with vars named `<CATEGORY>_*`. The launcher loads `.env` for every script it runs. Scripts also source it themselves, so they work outside the launcher. Scripts fall back to a default when an optional variable is missing (e.g. `MEMORY_WARN_MB`, `APP_REMOTE_TMP`).

## Launcher

Scripts go in `scripts/<category>/`. The folder name is the category. `.sh` and `.py` files run in a new terminal. `.md` and `.txt` files open in your editor. The first header comment (`.sh`) or docstring line (`.py`) is shown as the description.

The right panel shows the script path, its description, the last 3 runs (time, duration, exit code) and the latest log path. Run history is kept in `.history.json`, logs in `logs/<category>/`. Both are gitignored.

Keys: `r` run/open, `s` run with sudo, `e` edit, `t` terminal here, `l` latest log, `R` rescan, `q` quit.

## Cleaning up

`scripts/maintenance/clean.sh` (also in the launcher) is **written for one machine**. It prints a banner with the saved system info (host, model, OS, kernel, CPU, RAM, GPU, disks, salted checksums) next to the current values, and stops if the host or machine id differ or nothing is saved. The saved info lives in `.env` (`MAINTENANCE_MACHINE_*`), not in the script. Save it, and re-save it after a hardware or OS change or after editing the script, with `bash scripts/maintenance/clean.sh --refresh-header`.

It then walks through:

1. **Analysis (read-only).** *Where is the space:* filesystems (it notices when home lives in an image file), biggest folders, kernels, packages, build folders, browser data, duplicate fonts, Docker. Nothing in this part is ever deleted. *Review by hand:* every path in `/mnt/data/vault/OMEN/cleanup-list.txt`, section by section: size for a file, total and biggest items for a folder. Edit that file to change what is reviewed (`MAINTENANCE_REVIEW_LIST` in `.env` points elsewhere). After each report: Enter for next, `h` for details, `q` to stop. Then an optional `ncdu` / `baobab` / `du` explorer.
2. **Installed software overview.** apt packages you installed by hand, grouped (development, system, network, desktop, science), then snap, pip, uv, node, rust, haskell, go, Chrome web apps, and hand-installed programs (`~/.local/bin`, `/usr/local/bin`, `/opt`, AppImages, tool folders, custom launchers). `h` shows the full lists.
3. **Delete groups**, in four sections: shcripts files, user caches, leftovers and duplicates, system (sudo). You can skip a section. Every group asks before deleting, and at a group's prompt `h` explains it or lists what is inside.

Each group is shown with its size and deleted only after you say yes; there is no delete-everything option. It never touches `.env`, `.venv`, your projects, or models and data in `~/.cache`. At the end it prints the free space gained on `/` and in home.

The folders it reviews, scans and lists are set in `.env` (`MAINTENANCE_*`, see `.env.example`).

## Mail and chained jobs

`utils/mail/send-mail.py` sends a plain-text mail over SMTP. Scripts call it instead of holding their own SMTP code, so a job can end by mailing its output:

```bash
python3 "$SHCRIPTS_DIR/utils/mail/send-mail.py" --to you@example.com \
    --subject 'Backup done' --body-file /path/to/report.txt
```

`--to` repeats for more recipients. Without `--body-file` the body comes from stdin. `--dry-run` prints the full message and sends nothing.

Its settings go in the `### mail ###` section of `.env`: `MAIL_SMTP_HOST`, `MAIL_SMTP_PORT` (465 uses SSL, any other port uses STARTTLS), `MAIL_USER`, `MAIL_PASSWORD` and the optional `MAIL_FROM`. For Gmail, create an app password at <https://myaccount.google.com/apppasswords> and paste it without spaces, since `.env` is read line by line. The helper reads `.env` itself, so it works outside the launcher. It exits 0 on success and 1 on failure, and it never prints the password. Keep `.env` at mode 600 (`chmod 600 .env`).

The weekly maintenance reminder is the first chained job. `scripts/maintenance/weekly-reminder.sh` shows a desktop notice, opens the checklist, and mails the checklist file to `MAINTENANCE_EMAIL_TO`. Its checklist path is `MAINTENANCE_CHECKLIST`. The systemd user timers that call it are in `utils/maintenance/` (`weekly-maintenance-reminder.timer` and `-nudge.timer`): copy them and their `.service` files to `~/.config/systemd/user` and run `systemctl --user daemon-reload`. The vault's `OMEN/weekly-maintenance-aigen.md` note explains the schedule.

To chain a new job after another, have the first job call the next script with explicit arguments, keep the addresses and secrets in `.env`, and exit non-zero on failure so the caller can see it.

## Hotkey

The launcher is a TUI, so it needs a terminal window. GNOME: Settings → Keyboard → Custom Shortcuts (the command runs without a shell, so write out the full path instead of `$SHCRIPTS_DIR`):

```text
Name:     shcripts
Command:  gnome-terminal -- <SHCRIPTS_DIR>/.venv/bin/python <SHCRIPTS_DIR>/launcher/launcher.py
Shortcut: Super+B
```

## License

MIT
