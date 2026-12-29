#!/usr/bin/env bash
# Add Big Trash (big-trash-ui.py) to the app menu with its icon. Pass --revert to remove it.
set -euo pipefail

ROOT=${SHCRIPTS_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)}
here="$ROOT/scripts/desktop"
icon_dir="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
icon="$icon_dir/big-trash-ui.png"
entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/big-trash-ui.desktop"

if [[ ${1:-} == --revert ]]; then
    [[ ! -e $entry ]] || trash-put "$entry"
    [[ ! -e $icon ]] || trash-put "$icon"
    update-desktop-database "$(dirname -- "$entry")" 2>/dev/null || true
    exit
fi

mkdir -p "$icon_dir" "$(dirname -- "$entry")"
install -m 644 "$here/big-trash-ui.png" "$icon"
cat > "$entry" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Big Trash
Comment=Restore or delete items from every trash
Exec=/usr/bin/python3 "$here/big-trash-ui.py"
Icon=big-trash-ui
Terminal=false
Categories=Utility;
DESKTOP
gtk-update-icon-cache -q "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
update-desktop-database "$(dirname -- "$entry")" 2>/dev/null || true
echo "Big Trash added to the app menu: $entry"
