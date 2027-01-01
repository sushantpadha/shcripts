#!/usr/bin/env bash
# Weekly maintenance: backups, cleanup, stale laptop notes, agent retro. Run in a terminal.
# Needs VAULT_DIR in .env. The retro runs Claude Code in the vault.
set -euo pipefail

if [[ ! -t 0 || ! -t 1 ]]; then
    echo 'Run weekly maintenance in a terminal so you can answer the prompts.' >&2
    exit 1
fi

ROOT=${SHCRIPTS_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)}
[ -f "$ROOT/.env" ] && { set -a; source "$ROOT/.env"; set +a; }
vault=${VAULT_DIR:?Set VAULT_DIR in .env}

SYNC_LOCAL_CONFIG_BACKUP="$ROOT/utils/sync/backup-local.sh" \
    "$ROOT/.venv/bin/python" "$ROOT/scripts/sync/syncdrive.py" --all
bash "$ROOT/scripts/maintenance/clean.sh"

# Sections of the laptop notes open with "Checked YYYY-MM-DD."
stale=$(awk -v limit="$(date -d '90 days ago' +%F)" '$1 == "Checked" && $2 < limit' "$vault/OMEN/README.md")
if [[ -n $stale ]]; then
    printf '\nNot checked for 90 days in OMEN/README.md:\n%s\n' "$stale"
    read -r -p 'Press Enter to continue.'
fi

# Preview memory folders and CLAUDE.md files that are out of place.
skills_dir=${SKILLS_DIR:-"$HOME/projects/skills"}
python3 "$skills_dir/scripts/agents_migrate.py" scan >/dev/null
layout=$(python3 "$skills_dir/scripts/agents_migrate.py" apply)
if [[ -n $layout ]]; then
    printf '\nOut of place (agents_migrate.py apply --go fixes it):\n%s\n' "$layout"
    read -r -p 'Press Enter to continue.'
fi
cd -- "$vault"
printf '%s\n' 'After /big-meta-retro, run /big-reflect in Claude Code and pick the lessons to keep.'
exec claude /big-meta-retro
