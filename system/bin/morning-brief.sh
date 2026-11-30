#!/bin/bash
# Headless runner for the morning brief. Invoked by launchd on weekday mornings,
# or by hand: system/bin/morning-brief.sh
# Writes the brief into daily/YYYY-MM-DD.md and a transcript into system/logs/morning-brief/.
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export PATH="/opt/homebrew/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
export HOME="${HOME:-/Users/$(id -un)}"
unset CLAUDECODE
LOG_DIR="$ROOT/system/logs/morning-brief"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date +%F).log"
cd "$ROOT" || exit 1
# Modules are switched on in system/modules.json once set up (see README).
on() { [ "$(jq -r --arg m "$1" '.[$m] // false' "$ROOT/system/modules.json" 2>/dev/null)" = "true" ]; }

# Back the vault up first, on every run (login, weekend, brief already written): one snapshot commit a day.
on backup && { "$ROOT/system/bin/vault-commit.sh" || true; }

# Guard: launchd also fires this at login (RunAtLoad), so skip when there is
# nothing to do. Pass --force to run regardless.
TODAY=$(date +%F)
if [ "${1:-}" != "--force" ]; then
  if [ "$(date +%u)" -ge 6 ]; then
    echo "$(date '+%F %T') weekend, skipping" >> "$LOG"; exit 0
  fi
  # A "Slack not reachable" placeholder doesn't count, so a later run retries it.
  if grep -q '^## Brief' "$ROOT/daily/$TODAY.md" 2>/dev/null \
     && ! grep -q 'Slack not reachable' "$ROOT/daily/$TODAY.md"; then
    echo "$(date '+%F %T') brief already exists for $TODAY, skipping" >> "$LOG"; exit 0
  fi
fi

READ_TOOLS="mcp__claude_ai_Slack__slack_search_public_and_private,mcp__claude_ai_Slack__slack_search_public,mcp__claude_ai_Slack__slack_read_thread,mcp__claude_ai_Slack__slack_read_channel,mcp__claude_ai_Slack__slack_get_reactions,mcp__claude_ai_Slack__slack_search_channels,mcp__claude_ai_Slack__slack_read_user_profile,mcp__claude_ai_Linear__get_issue,mcp__claude_ai_Linear__list_issues"
WRITE_TOOLS="mcp__claude_ai_Slack__slack_send_message,mcp__claude_ai_Slack__slack_send_message_draft,mcp__claude_ai_Slack__slack_schedule_message,mcp__claude_ai_Slack__slack_add_reaction,mcp__claude_ai_Slack__slack_create_canvas,mcp__claude_ai_Slack__slack_update_canvas"

# At wake the network can lag behind launchd; wait up to 5 minutes for the API.
for i in $(seq 1 30); do
  curl -s -o /dev/null --max-time 5 https://api.anthropic.com && break
  sleep 10
done

# Summarise any session the hooks missed (still open at the time, or started before the trackers existed)
"$ROOT/system/bin/summarise-recent.sh" 36 >> "$LOG" 2>&1 || true
# Read any session of the last week whose end hook never fired, and test the beliefs against it
on agent_suite && /usr/bin/python3 "$ROOT/system/bin/decisions.py" extract --days 7 --quiet >> "$LOG" 2>&1 || true
# Then tidy the beliefs: narrow or retire the contested, form new ones from what fitted none, fade the untouched
on agent_suite && /usr/bin/python3 "$ROOT/system/bin/decisions.py" regroup --quiet >> "$LOG" 2>&1 || true
# Pull the truth from Linear: task note status, the queue of issues assigned to me
on linear && /usr/bin/python3 "$ROOT/system/bin/linear.py" sync --quiet --force >> "$LOG" 2>&1 || true

# What earlier briefs said, so the skill can age items out without the user ticking anything.
/usr/bin/python3 "$ROOT/system/bin/brief-history.py" > "$LOG_DIR/history.txt" 2>> "$LOG" || true

# The claude.ai connectors (Slack, Linear) load asynchronously and can arrive after
# a headless session's first turn, so the skill sees no Slack tools and writes the
# "Slack not reachable" placeholder. Retry a few times; each run replaces ## Brief.
on slack_brief && for attempt in 1 2 3; do
  {
    echo "=== $(date '+%F %T') morning-brief start (attempt $attempt) ==="
    claude -p "Run the morning-brief skill now, unattended. Today is $(date +%F), a $(date +%A). Write the brief into the daily note and print the one-line summary." \
      --permission-mode acceptEdits \
      --allowedTools "$READ_TOOLS,Read,Edit,Write,Bash(date *),Bash(cat *),Bash(ls *),Bash(python3 system/bin/brief-history.py*)" \
      --disallowedTools "$WRITE_TOOLS" \
      --output-format text
    echo "=== $(date '+%F %T') exit $? ==="
  } >> "$LOG" 2>&1
  # Retry when the run wrote nothing (API/network error) or only the placeholder.
  if grep -q '^## Brief' "$ROOT/daily/$TODAY.md" 2>/dev/null \
     && ! grep -q 'Slack not reachable' "$ROOT/daily/$TODAY.md"; then break; fi
  [ "$attempt" -lt 3 ] && sleep 120
done

# What to say at the next stand-up: re-read the stand-up dates from the calendar, then collect
# what was done since the last one. Before the day's stand-up, so the note is ready for it.
on standup && /usr/bin/python3 "$ROOT/system/bin/standup.py" >> "$LOG" 2>&1 || true
# Which services have changes in dev that prod does not have yet.
on releases && /usr/bin/python3 "$ROOT/system/bin/releases.py" >> "$LOG" 2>&1 || true
# Rebuild the Eisenhower grid on Home from the new brief.
/usr/bin/python3 "$ROOT/system/bin/focus.py" --quiet >> "$LOG" 2>&1 || true
# Report anything that has stopped working (Linear sync, this brief, the backup) on Home.
/usr/bin/python3 "$ROOT/system/bin/health.py" --quiet >> "$LOG" 2>&1 || true
