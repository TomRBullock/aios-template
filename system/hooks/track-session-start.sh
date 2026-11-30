#!/bin/bash
# Global SessionStart hook (wired in ~/.claude/settings.json).
# Inside a git repo: upsert the task note for repo+branch and hand back its last next step.
# In a plain folder (a workspace of repos): hand back the open tasks under it.
set -u
. "$HOME/aios/system/hooks/lib.sh"
INPUT=$(cat)
CWD=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2>/dev/null); [ -n "$CWD" ] || CWD=$PWD
SID=$(printf '%s' "$INPUT" | jq -r '.session_id // "unknown"' 2>/dev/null)
aios_sessions_background_index   # every session, vault included, so all of them can be resumed
aios_in_vault "$CWD" && exit 0
NOW=$(date '+%F %H:%M')
mkdir -p "$VAULT/system/logs"

if REC=$(aios_task_for_dir "$CWD"); then
  IFS='|' read -r SLUG TITLE REPO BRANCH TOP <<<"$REC"
  if aios_ensure_task_note "$SLUG" "$TITLE" "$REPO" "$BRANCH" "$TOP" "$SID"; then
    LIN=$(aios_linear_context "$SLUG")
    CTX="aios: now tracking this repo and branch as tasks/$SLUG.md. No previous context exists.
${LIN:+$LIN
}Do not create or edit anything under ~/aios yourself (no task notes, daily notes or logs): the vault updates itself when this session ends."
  else
    NOTE="$VAULT/tasks/$SLUG.md"
    STATUS=$(sed -n 's/^status: //p' "$NOTE" | head -1)
    NEXT=$(sed -n 's/^next: //p' "$NOTE" | head -1)
    LOGTAIL=$(awk '/^## Log/{f=1;next} f && NF' "$NOTE" | tail -4)
    LIN=$(aios_linear_context "$SLUG")
    CTX="aios: this repo and branch is tracked as tasks/$SLUG.md (status: $STATUS).
Last recorded next step: $NEXT
${LIN:+$LIN
}Recent sessions:
$LOGTAIL

If the user's first message relates to this, mention the recorded next step in one line. Otherwise treat it as background. Do not create or edit anything under ~/aios yourself (no task notes, daily notes or logs): the vault updates itself when this session ends."
  fi
  aios_linear_background_sync
else
  IFS='|' read -r SLUG TITLE REPO BRANCH TOP <<<"$(aios_workspace_task "$CWD")"
  OPEN=""
  for f in "$VAULT"/tasks/*.md; do
    [ -f "$f" ] || continue
    p=$(sed -n 's/^path: //p' "$f" | head -1)
    st=$(sed -n 's/^status: //p' "$f" | head -1)
    case "$p" in
      "$CWD"/*) ;;
      *) continue ;;
    esac
    [ "$st" = "done" ] && continue
    case "$(sed -n 's/^kind: //p' "$f" | head -1)" in trunk|workspace) continue ;; esac   # session logs, not work
    t=$(sed -n 's/^title: //p' "$f" | head -1 | tr -d '"')
    nx=$(sed -n 's/^next: //p' "$f" | head -1 | tr -d '"')
    lk=$(sed -n 's/^linear: //p' "$f" | head -1)
    ls_=$(sed -n 's/^linear_state: //p' "$f" | head -1 | tr -d '"')
    case "$lk" in ""|none) lk="" ;; *) lk=" [$lk${ls_:+ $ls_}]" ;; esac
    OPEN="$OPEN- $t ($st)$lk: $nx
"
  done
  aios_linear_background_sync
  if [ -n "$OPEN" ]; then
    CTX="aios: this folder is a workspace, not a repo. Open tasks in repos under it:
$OPEN

If the user's first message relates to one of these, mention its next step in one line. The session is summarised at the end against whichever repo the work touched. Do not create or edit anything under ~/aios yourself (no task notes, daily notes or logs): the vault updates itself when this session ends."
  else
    CTX="aios: this folder is a workspace, not a repo, and no open tasks are recorded under it yet. The session is summarised at the end against whichever repo the work touched. Do not create or edit anything under ~/aios yourself (no task notes, daily notes or logs): the vault updates itself when this session ends."
  fi
fi
# How the user decides: only beliefs that have earned the status of rule, for this repo. Usually nothing.
RULES=$(aios_module_on agent_suite && /usr/bin/python3 "$VAULT/system/bin/decisions.py" suite --role planning --rules-only --dir "$CWD" 2>/dev/null)
[ -n "$RULES" ] && CTX="$CTX

$RULES"
echo "- $NOW  $SID  $REPO  $BRANCH  $CWD" >> "$VAULT/system/logs/sessions.md"
jq -n --arg c "$CTX" '{hookSpecificOutput:{hookEventName:"SessionStart",additionalContext:$c}}'
