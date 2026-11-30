#!/bin/bash
# Global SessionEnd hook (wired in ~/.claude/settings.json).
# Anywhere outside the vault with a real conversation: hand the transcript
# to the background summariser and return immediately. Every session also goes
# to decisions.py, which learns how the user decides from it.
set -u
. "$HOME/aios/system/hooks/lib.sh"
INPUT=$(cat)
CWD=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2>/dev/null); [ -n "$CWD" ] || CWD=$PWD
SID=$(printf '%s' "$INPUT" | jq -r '.session_id // "unknown"' 2>/dev/null)
TRANSCRIPT=$(printf '%s' "$INPUT" | jq -r '.transcript_path // empty' 2>/dev/null)
aios_sessions_background_index   # every session, vault included, so all of them can be resumed
# Every session, vault included: read its decision moments and hold the beliefs in system/decisions
# against them. The reader's own headless runs end sessions too; AIOS_DECISIONS stops them starting more.
if aios_module_on agent_suite && [ -z "${AIOS_DECISIONS:-}" ] && [ -n "$TRANSCRIPT" ] && [ -f "$TRANSCRIPT" ]; then
  (cd "$HOME" && nohup /usr/bin/python3 "$VAULT/system/bin/decisions.py" session "$TRANSCRIPT" --quiet </dev/null >/dev/null 2>&1 &)
fi
aios_in_vault "$CWD" && exit 0
[ -n "$TRANSCRIPT" ] && [ -f "$TRANSCRIPT" ] || exit 0
nohup "$VAULT/system/bin/summarise-session.sh" "$TRANSCRIPT" "$CWD" "$SID" </dev/null >/dev/null 2>&1 &
exit 0
