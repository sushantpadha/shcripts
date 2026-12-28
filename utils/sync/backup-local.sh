#!/usr/bin/env bash
# Pack *.local files from ~/dotfiles and the shcripts .env into an archive, or restore them. syncdrive runs it.
set -euo pipefail
umask 077

case "$#:${1:-}" in
    1:backup|2:restore) ;;
    *) echo 'Usage: backup-local.sh backup | backup-local.sh restore NEW_DIRECTORY' >&2; exit 2 ;;
esac

archive=local-config.tar
remote="${SYNC_REMOTE:-drive-0}:vault/$archive"
state_dir="$HOME/.local/state/syncdrive"
stage_dir="$state_dir/local-config"
mkdir -p -- "$state_dir"
temp_dir=$(mktemp -d "$state_dir/.backup-local.XXXXXX")
trap 'rm -f -- "$temp_dir/backup.tar"; rmdir -- "$temp_dir"' EXIT

case "$1" in
    backup)
        (
            cd "$HOME"
            find dotfiles/ \( -name .git -o -name .trash \) -prune -o \
                \( -type f -o -type l \) \( -name '*.local' -o -name '*.local.*' \) -print0
            printf 'shcripts/.env\0'
        ) | tar -C "$HOME" --null -T - -cf "$temp_dir/backup.tar"
        mkdir -p -- "$stage_dir"
        mv -T -- "$temp_dir/backup.tar" "$stage_dir/$archive"
        printf 'Packed %s.\n' "$stage_dir/$archive"
        ;;
    restore)
        rclone copyto "$remote" "$temp_dir/backup.tar"
        mkdir -m 700 -- "$2"
        tar -xf "$temp_dir/backup.tar" -C "$2"
        printf 'Restored to %s\n' "$2"
        ;;
esac
