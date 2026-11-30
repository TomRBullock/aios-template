#!/bin/bash
# Catch-up: summarise any Claude Code session the hooks missed.
# Finds transcripts touched in the last N hours (default 36) that are not
# in the summarised list and have been quiet for 15 minutes, and runs the
# summariser on each. Safe to run repeatedly. Usage: summarise-recent.sh [hours]
set -u
. "$HOME/aios/system/hooks/lib.sh"
HOURS="${1:-36}"
SEEN="$VAULT/system/logs/summarised.txt"; touch "$SEEN"
# Oldest first, so the most recent session has the last word on status and next step.
find "$HOME/.claude/projects" -name '*.jsonl' -mmin "-$((HOURS*60))" -mmin +15 -size +2k -print0 2>/dev/null \
  | xargs -0 stat -f '%m %N' | sort -n | cut -d' ' -f2- | while read -r f; do
  sid=$(basename "$f" .jsonl)
  /usr/bin/grep -qx "$sid" "$SEEN" && continue
  aios_is_subagent_transcript "$f" && continue
  cwd=$(jq -r 'select(.cwd) | .cwd' "$f" 2>/dev/null | head -1); [ -n "$cwd" ] || continue
  aios_in_vault "$cwd" && continue
  "$VAULT/system/bin/summarise-session.sh" "$f" "$cwd" "$sid"
done
