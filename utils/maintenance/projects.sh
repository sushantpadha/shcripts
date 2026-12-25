#!/bin/bash

project_worktrees() {
    local repo=$1 base="" ref field path="" head="" branch="" blocked="" first=1 state status size
    for ref in refs/remotes/origin/HEAD refs/remotes/origin/main refs/remotes/origin/master refs/heads/main refs/heads/master; do
        if git -C "$repo" rev-parse --verify --quiet "$ref^{commit}" >/dev/null; then
            base=$ref
            break
        fi
    done
    while IFS= read -r -d '' field; do
        case "$field" in
            'worktree '*) path=${field#worktree } ;;
            'HEAD '*) head=${field#HEAD } ;;
            'branch '*) branch=${field#branch refs/heads/} ;;
            locked*|prunable*) blocked=$field ;;
            '')
                if (( first )); then
                    first=0
                elif [ -n "$path" ]; then
                    if [ -n "$blocked" ]; then
                        state=$blocked
                    elif [ -z "$base" ]; then
                        state="default branch unknown"
                    elif git -C "$repo" merge-base --is-ancestor "$head" "$base"; then
                        state="merged into ${base#refs/}"
                    else
                        state="merge not verified against ${base#refs/}"
                    fi
                    size="-"
                    if [ ! -d "$path" ]; then
                        state="$state, checkout missing"
                    elif status=$(git --no-optional-locks -C "$path" status --porcelain --ignored=matching); then
                        if [ -n "$status" ] && grep -qv '^!! ' <<< "$status"; then
                            state="$state, local changes"
                        fi
                        if grep -q '^!! ' <<< "$status"; then
                            state="$state, ignored files"
                        fi
                    else
                        state="$state, status unavailable"
                    fi
                    [ ! -d "$path" ] || size=$(sz "$path")
                    printf '  Worktree  %-7s %s [%s, %s]\n' "$size" "$path" "${branch:-detached}" "$state"
                fi
                path="" head="" branch="" blocked=""
                ;;
        esac
    done < <(git -C "$repo" worktree list --porcelain -z)
}

review_projects() {
    local list=$1 line root path repo common
    local -A seen=()
    if [ ! -r "$list" ]; then printf '  Project list unavailable: %s\n' "$list"; return 0; fi
    echo '  Review only. Worktree comparisons use local refs. Check running sessions before retiring a checkout.'
    while IFS= read -r line || [ -n "$line" ]; do
        line=${line%"${line##*[![:space:]]}"}
        case "$line" in ''|'#'*) continue ;; esac
        if ! root=$(realpath -e -- "${line/#\~/$HOME}") || [ ! -d "$root" ]; then
            printf '  Project path unavailable: %s\n' "$line"
            continue
        fi

        while IFS= read -r -d '' path; do
            if [ "${path##*/}" = .git ]; then
                repo=${path%/.git}
                common=$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir) || continue
                [ -z "${seen[$common]:-}" ] || continue
                seen[$common]=1
                project_worktrees "$repo"
            else
                printf '  Trash     %-7s %s\n' "$(sz "$path")" "$path"
            fi
        done < <(find "$root" -xdev \( -name .git -o -type d \( -iname .trash -o -name _trash -o -name 'Trash.bak' -o -name '*-trash' \) \) -print0 -prune \
            -o -type d \( -name node_modules -o -name .venv -o -name __pycache__ -o -name .cache \) -prune)
    done < "$list"
}
