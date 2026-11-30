#!/bin/bash
# SessionStart hook: make sure today's daily note exists, then inject it
# (plus the inbox count) into Claude's context.
set -u
ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
TODAY=$(date +%F)
NOTE="$ROOT/daily/$TODAY.md"
CREATED=""
if [ ! -f "$NOTE" ]; then
  sed "s/{{date}}/$TODAY/g" "$ROOT/system/templates/daily.md" > "$NOTE"
  CREATED="Created today's daily note from the template."
fi
# Keep Home.md pointing at today's note
if [ -f "$ROOT/Home.md" ]; then
  sed -i '' -E "s/!\[\[[0-9]{4}-[0-9]{2}-[0-9]{2}#Brief\]\]/![[${TODAY}#Brief]]/; s/\[\[[0-9]{4}-[0-9]{2}-[0-9]{2}\|Open the daily note\]\]/[[${TODAY}|Open the daily note]]/" "$ROOT/Home.md"
fi
INBOX=$(find "$ROOT/inbox" -maxdepth 1 -type f -name '*.md' | wc -l | tr -d ' ')
CTX="aios vault session. $CREATED
Inbox notes awaiting processing: $INBOX

Today's daily note (daily/$TODAY.md):
$(cat "$NOTE")"
jq -n --arg ctx "$CTX" '{hookSpecificOutput:{hookEventName:"SessionStart",additionalContext:$ctx}}'
