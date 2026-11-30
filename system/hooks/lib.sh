#!/bin/bash
# Shared helpers for the aios session trackers. Source, don't run.
VAULT="$HOME/aios"

aios_slugify() { printf '%s' "$1" | tr '/' '-' | tr -c 'A-Za-z0-9._\n-' '-'; }

aios_in_vault() { case "$1" in "$VAULT"|"$VAULT"/*|*/aios|*/aios/*) return 0;; esac; return 1; }

# Subagent transcripts (agent-*.jsonl, or isSidechain) are not the user's sessions.
aios_is_subagent_transcript() {
  case "$(basename "$1")" in agent-*) return 0;; esac
  [ "$(jq -r 'select(.isSidechain==true) | "y"' "$1" 2>/dev/null | head -1)" = "y" ] && return 0
  return 1
}

# Print "slug|title|repo|branch|path" for the git repo containing DIR, or fail.
aios_task_for_dir() {
  local dir="$1" top branch repo
  top=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) || return 1
  branch=$(git -C "$dir" rev-parse --abbrev-ref HEAD 2>/dev/null) || return 1
  [ "$branch" = "HEAD" ] && branch="detached"
  # In a git worktree the toplevel is the worktree folder; name the task after the main repo.
  common=$(git -C "$dir" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
  if [ -n "$common" ] && [ "$(basename "$common")" = ".git" ]; then repo=$(basename "$(dirname "$common")"); else repo=$(basename "$top"); fi
  printf '%s|%s|%s|%s|%s\n' "$repo--$(aios_slugify "$branch")" "$repo / $branch" "$repo" "$branch" "$top"
}

# Print the same record for a plain folder that is not a repo (a workspace).
aios_workspace_task() {
  local dir="$1" name; name=$(basename "$dir")
  printf '%s|%s|%s|%s|%s\n' "ws--$(aios_slugify "$name")" "$name (workspace)" "$name" "-" "$dir"
}

# Rebuild the session notes, tidy the task notes (tracked, kind, done) and refresh system/health.md
# and system/focus.md
# in the background. Never blocks a hook.
aios_sessions_background_index() {
  (cd "$HOME" && nohup /usr/bin/python3 "$VAULT/system/bin/sessions.py" index --quiet </dev/null >/dev/null 2>&1 &)
  (cd "$HOME" && nohup /usr/bin/python3 "$VAULT/system/bin/tasks.py" tidy --quiet </dev/null >/dev/null 2>&1 &)
  (cd "$HOME" && nohup /usr/bin/python3 "$VAULT/system/bin/health.py" --quiet </dev/null >/dev/null 2>&1 &)
  (cd "$HOME" && nohup /usr/bin/python3 "$VAULT/system/bin/focus.py" --quiet </dev/null >/dev/null 2>&1 &)
}

# Linear. What a task note resolves to: an issue key, "none" (opted out),
# "unlinked" (work repo with no issue yet) or "personal" (never Linear).
aios_linear_detect() { aios_module_on linear || { echo personal; return; }; /usr/bin/python3 "$VAULT/system/bin/linear.py" detect "$1" 2>/dev/null || echo personal; }

# Is a module switched on in system/modules.json?
aios_module_on() { [ "$(jq -r --arg m "$1" '.[$m] // false' "$VAULT/system/modules.json" 2>/dev/null)" = "true" ]; }

aios_linear_has_key() {   # the OAuth sign-in made by `linear.py auth`
  aios_module_on linear || return 1
  security find-generic-password -s "$(jq -r .keychain_service "$VAULT/system/linear/config.json")" >/dev/null 2>&1
}

# Refresh the vault from Linear in the background when the cache is stale. Never blocks a hook.
aios_linear_background_sync() {
  aios_linear_has_key || return 0
  local stamp="$VAULT/system/linear/.last-sync" ttl
  ttl=$(jq -r '.sync_ttl_minutes // 15' "$VAULT/system/linear/config.json")
  if [ -f "$stamp" ] && [ -n "$(find "$stamp" -mmin "-$ttl" 2>/dev/null)" ]; then return 0; fi
  (cd "$HOME" && unset CLAUDECODE && nohup /usr/bin/python3 "$VAULT/system/bin/linear.py" sync --quiet </dev/null >/dev/null 2>&1 &)
}

# One line of Linear context for a task slug, for SessionStart.
aios_linear_context() {
  local slug="$1" note="$VAULT/tasks/$1.md" key title state url
  key=$(aios_linear_detect "$slug")
  case "$key" in
    personal) return 0 ;;
    none) echo "Linear: opted out for this branch." ;;
    unlinked)
      hint=$(sed -n 's/^linear_hint: //p' "$note" | head -1 | tr -d '"')
      if [ -n "$hint" ]; then
        echo "Linear: not linked. This is a work repo and the branch name carries no issue key, so sessions here are not reported to Linear. Possible match from the user's open issues, by title words only: $hint. In your first reply ask the user in one line whether this is that issue or another; if they name one, run exactly (the only write to ~/aios allowed in a session): \`python3 ~/aios/system/bin/linear.py link $slug <KEY>\`. Other answers: \`python3 ~/aios/system/bin/linear.py new $slug ENG \"<title>\"\` creates the issue, \`python3 ~/aios/system/bin/linear.py link $slug none\` keeps it out of Linear."
      else
        echo "Linear: not linked. This is a work repo and the branch name carries no issue key, so sessions here are not reported to Linear. If the user says this belongs to an issue, run exactly one of these (the only write to ~/aios allowed in a session): \`python3 ~/aios/system/bin/linear.py link $slug ENG-123\`, \`python3 ~/aios/system/bin/linear.py new $slug ENG \"<title>\"\` to create the issue, or \`python3 ~/aios/system/bin/linear.py link $slug none\` to keep it out of Linear."
      fi ;;
    *)
      title=$(sed -n 's/^linear_title: //p' "$note" | head -1 | tr -d '"')
      state=$(sed -n 's/^linear_state: //p' "$note" | head -1 | tr -d '"')
      url=$(sed -n 's/^linear_url: //p' "$note" | head -1)
      if [ -n "$title" ]; then
        echo "Linear: $key \"$title\" [$state] $url. Linear is the source of truth for status; the session summary is posted there as a comment when this session ends."
      else
        echo "Linear: $key (not synced yet). The session summary is posted there as a comment when this session ends."
      fi ;;
  esac
}

# Create the task note if missing (returns 0), else bump `updated` (returns 1).
# Args: slug title repo branch path session_id
aios_ensure_task_note() {
  local slug="$1" title="$2" repo="$3" branch="$4" path="$5" sid="$6"
  local note="$VAULT/tasks/$slug.md" today now
  today=$(date +%F); now=$(date '+%F %H:%M')
  mkdir -p "$VAULT/tasks"
  if [ -f "$note" ]; then
    sed -i '' -E "s/^updated: .*/updated: $today/" "$note"
    return 1
  fi
  cat > "$note" <<NOTE_EOF
---
title: "$title"
created: $today
updated: $today
type: task
status: inprogress
repo: $repo
branch: $branch
path: $path
next: "not yet known"
tags: [task]
---

# $title

## Next
not yet known

## Log
- $now  first session ($sid)
NOTE_EOF
  return 0
}
