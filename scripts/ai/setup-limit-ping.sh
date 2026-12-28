#!/usr/bin/env bash
# Install the limit-ping user timer. `--revert` removes it.
# Logs: journalctl --user -u limit-ping
set -euo pipefail

repo="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

if [[ ${1:-} == --revert ]]; then
    systemctl --user disable --now limit-ping.timer
    gio trash "$units/limit-ping.service" "$units/limit-ping.timer"
    systemctl --user daemon-reload
    exit
fi

mkdir -p "$units"
sed "s|@SCRIPT@|\"$repo/utils/ai/limit-ping.py\"|" "$repo/utils/ai/limit-ping.service" > "$units/limit-ping.service"
cp "$repo/utils/ai/limit-ping.timer" "$units/"
systemctl --user daemon-reload
systemctl --user enable --now limit-ping.timer
systemctl --user list-timers limit-ping.timer --no-pager
