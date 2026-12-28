#!/usr/bin/env bash
# Weekly maintenance reminder: desktop notice, checklist page in the browser, checklist mailed to MAINTENANCE_EMAIL_TO. --nudge only notifies.
# Run by the systemd user timers in the vault (machine/weekly-maintenance-reminder.timer and -nudge.timer). Settings: MAINTENANCE_* and MAIL_* in .env.
set -euo pipefail

ROOT=${SHCRIPTS_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)}
[ -f "$ROOT/.env" ] && { set -a; source "$ROOT/.env"; set +a; }

checklist=${MAINTENANCE_CHECKLIST:-/mnt/data/vault/machine/weekly-maintenance-aigen.md}
css=$(dirname -- "$checklist")/weekly-maintenance-reminder.css
mailer="$ROOT/utils/mail/send-mail.py"

notify() {
    notify-send --app-name='Weekly maintenance' 'Weekly maintenance' \
        'Review the backup, cleanup, and agent retro checklist.'
}

if [[ ${1:-} == --nudge ]]; then
    notify
    exit
fi

open_checklist() {
    local out_dir=${XDG_RUNTIME_DIR:-$HOME/.cache}
    local out="$out_dir/weekly-maintenance.html"

    mkdir -p -- "$out_dir" &&
        pandoc --standalone --embed-resources \
            --metadata pagetitle='Weekly maintenance' \
            --css="$css" \
            "$checklist" -o "$out" &&
        xdg-open "$out"
}

email_checklist() {
    if [[ -z ${MAINTENANCE_EMAIL_TO:-} ]]; then
        return 0
    fi

    timeout 60s python3 "$mailer" --to "$MAINTENANCE_EMAIL_TO" \
        --subject 'Weekly maintenance' --body-file "$checklist"
}

status=0
notify || status=1
email_checklist || status=1
open_checklist || status=1
exit "$status"
