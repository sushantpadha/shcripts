#!/usr/bin/env bash
# Install the T3 Code tray and start it at login. Pass --revert to remove it.
# Needs: see utils/t3code-tray/README.md. npm packages go in ~/.local/share/t3code-tray.
set -euo pipefail

ROOT=${SHCRIPTS_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)}
src="$ROOT/utils/t3code-tray"
unit=t3code-tray.service
launcher="$HOME/.local/bin/t3code-tray"
runtime="${XDG_DATA_HOME:-$HOME/.local/share}/t3code-tray"

if [[ ${1:-} == --revert ]]; then
    systemctl --user disable --now "$unit"
    [[ ! -L $launcher ]] || trash-put "$launcher"
    exit
fi

if ! command -v t3code >/dev/null || ! command -v npm >/dev/null || ! command -v t3 >/dev/null ||
    ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 22 ? 1 : 0)' ||
    ! /usr/bin/python3 -c 'import gi; from websockets.legacy.client import connect; gi.require_version("Gtk", "3.0"); gi.require_version("AyatanaAppIndicator3", "0.1")' 2>/dev/null; then
    echo "T3 tray dependencies are missing. See $src/README.md." >&2
    exit 1
fi

mkdir -p "$runtime" "$(dirname -- "$launcher")"
if [[ ! -x "$runtime/node_modules/.bin/ccusage" ]] ||
    ! cmp -s "$src/package.json" "$runtime/package.json" ||
    ! cmp -s "$src/package-lock.json" "$runtime/package-lock.json"; then
    install -m 644 "$src/"{package.json,package-lock.json} "$runtime/"
    npm ci --prefix "$runtime" --no-audit --no-fund
fi
ln -sfn "$(type -P node)" "$runtime/node"
ln -sfn "$src/tray.py" "$launcher"
# repoint links to an older copy of the unit before enabling this one
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
for link in "$units/$unit" "$units/graphical-session.target.wants/$unit"; do
    [[ ! -L $link ]] || ln -sfn "$src/$unit" "$link"
done
systemctl --user enable "$src/$unit"
if systemctl --user is-active --quiet graphical-session.target; then
    systemctl --user restart "$unit"
fi
echo "T3 Code tray installed."
