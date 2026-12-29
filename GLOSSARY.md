# Glossary

One line per script. Open the script itself for usage and details.

## launcher/

- `launcher.py`: the TUI. Lists everything under `scripts/`, runs scripts in a new terminal, opens notes in your editor, keeps the last 3 runs per script.
- `setup.sh`: creates `.venv` with the deps, adds the app menu entry. Safe to rerun.

## scripts/ai/

- `setup-limit-ping.sh`: install a user timer that says hi to Claude, Codex and Antigravity when their 5-hour limits reset (`--revert` removes it).

## scripts/desktop/

- `enabling-copyq.sh`: bind Super+V to the CopyQ clipboard menu in GNOME.
- `fzf-copy.sh`: fuzzy-pick a file under `~` and copy its full path to the clipboard.
- `green-adblock.sh`: start Spotify with the spotify-adblock library preloaded.
- `setup-t3code-tray.sh`: install the T3 Code tray and start it at login (`--revert` removes it).
- `big-trash-ui.py`: one window for every trash on this machine (home, `/`, `/mnt/data`, `/mnt/linuxdata`, `/scratch`). Search, filter by size and deleted time, sort by any column, show selected totals, mark items important (kept by Empty trash). Restore, restore to a folder, delete forever or empty all. Deleting asks "Are you sure?" first, with No as the default. Stdlib only, no args.
- `setup-big-trash-ui.sh`: write the desktop entry `big-trash-ui.desktop` and install the icon (`big-trash-ui.png`), so Big Trash shows in the app menu. `--revert` removes both.

## scripts/app/ (Minecraft server)

- `backup_server.sh`: copy a world from the server to a local `.tar.gz`. Optional arg: world name (default `world`). Assumes the Paper/Spigot layout (`<world>`, `_nether`, `_the_end`); missing folders are skipped.
- `reset_server.sh`: restore a local backup onto the server, after you confirm the server is stopped. The current worlds are kept on the server as `<world>.bak-N.tgz`. Same Paper/Spigot layout assumption.

## scripts/maintenance/

- ⚠️ **`clean.sh` (BIG: deletes files on your whole system, not just the repo; built for this one machine).** Prints saved vs current system info and refuses on another machine. Read-only analysis of where the space is, then sizes of every path in `MAINTENANCE_REVIEW_LIST` (folders to review by hand), an installed-software overview, then delete groups: shcripts files, user caches, leftovers and duplicates, system junk (APT, old kernels, journal keeping 7 days, rotated logs, old snaps). Every group shows its size first and asks before deleting, and `h` explains it; system steps need sudo. Never touches `.env`, projects, or models in `~/.cache`. `--refresh-header` saves this machine's info into `.env`.
- `weekly-reminder.sh`: weekly maintenance reminder. Desktop notice, opens the checklist from `MAINTENANCE_CHECKLIST` in the browser, mails it to `MAINTENANCE_EMAIL_TO`. `--nudge` only sends the notice. Run by the timers in `utils/maintenance/`.
- `weekly.sh`: backups, cleanup, stale laptop notes and the agent retro, in one terminal run.

## scripts/memory/

- `memlog.sh`: append one RAM, swap and memory-pressure snapshot to `logs/memlog.txt`. Pops up a warning when free RAM drops below `MEMORY_WARN_MB` (default 1500). The tray runs it every `MEMORY_INTERVAL_S` seconds (default 60).
- `memlog-report.sh`: summary of the memory log: lowest free RAM, peak swap, last snapshots before a reboot, OOM kills.
- `start-memlog-service.sh`: start the memory log tray icon.
- `setup-swap.sh`: one-time setup of an 8 GB `/swapfile` with an fstab entry. Needs sudo.

## scripts/nvidia/

- `psm.sh`: menu to switch the NVIDIA GPU between fully off and on-demand, or check its state (read-only, never wakes the GPU). Switching needs sudo and a reboot. Confirms first and backs up every file it touches to `/var/backups/psm/<time>/` with a `RESTORE.sh`.
- `doctor.sh`: read-only dump of GPU, driver, DKMS, Secure Boot and power state. Wakes the GPU (calls `nvidia-smi`), so use `psm.sh` status for a quiet check.
- `MEREAD.md`: notes on reading GPU power state, switching GPUs and recovering, including what `psm.sh` writes.

## scripts/power/

- `power-draw.sh`: live snapshot of battery draw, CPU clocks and temps, top processes, and whether the NVIDIA GPU is asleep. Read-only. Run with sudo for CPU package watts.

## scripts/sync/

- `syncdrive.py`: sync chosen local folders to Google Drive with rclone. Previews uploads and deletes before each sync. Targets are in `.env`. Pass `--all` to preview every target in order.

## scripts/video/

- `vid.py`: make videos and screencasts shareable as MP4: trim, cut, speed up, fit a size budget, split, extract audio, transcribe. Wizard by default (with previews), CLI with options. Also on PATH as `vid` (symlink).

## utils/ai/

- `limit-ping.py`: reads each 5-hour limit and says hi once it has reset. Run by the timer beside it. `--dry-run` sends nothing.

## utils/app/

- `common.sh`: helpers shared by `scripts/app/*.sh` (loads `.env`, one reused ssh connection, failure report, free-space check). Sourced, not run.

## utils/maintenance/

- `analysis.sh`: read-only reports, detail texts and list builders for `clean.sh`. Sourced, not run.
- `software.sh`: the installed-software overview for `clean.sh`. Sourced, not run.
- `machine.sh`: the machine banner and check for `clean.sh`; saved info goes to `.env`. Sourced, not run.

## utils/sync/

- `backup-local.sh`: pack the `*.local` files and `.env` into a plain tar, or restore them. Run by `syncdrive`.

## utils/t3code-tray/

- `tray.py`: tray icon for the T3 Code service, thread counts, token totals and agent quotas. Installed by `setup-t3code-tray.sh`.

## utils/mail/

- `send-mail.py`: send a plain-text mail over SMTP. Args: `--to` (repeatable), `--subject`, `--body-file` (or stdin), `--dry-run`. SMTP settings and the password come from the `### mail ###` section of `.env`.

## utils/obsidian/

- `obsidian-open.py`: "Open With" handler that opens any `.md` file in Obsidian, in a vault or not.

## utils/video/

- `transcribe.py`: faster-whisper transcript (`.txt` and `.srt`), run by `vid`.

## utils/memory/

- `memlog-tray.py`: tray icon to start or stop memory logging, show the report (in `MEMORY_TERMINAL`) and plots, and toggle autostart.
- `memlog-plot.py`: plot the memory log. Optional arg: hours to show.
