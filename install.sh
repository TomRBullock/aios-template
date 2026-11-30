#!/bin/bash
# aios installer. Safe to run again: every step checks before it changes anything.
#
#   ./install.sh                 core: skills, agents, Claude Code hooks, Warp launch config
#   ./install.sh --morning-job   also schedule the weekday morning job (brief, sync, backup)
#   ./install.sh --updater       also schedule the 30-minute updater (needs the Slack brief and/or Linear)
#
# Nothing here touches your notes. It links files from this vault into ~/.claude, ~/.warp
# and ~/Library/LaunchAgents, and merges two hooks into ~/.claude/settings.json (backed up first).
set -euo pipefail
VAULT="$HOME/aios"
here="$(cd "$(dirname "$0")" && pwd)"
say() { printf '  %s\n' "$*"; }

[ "$here" = "$VAULT" ] || { echo "aios must live at ~/aios (the scripts assume it). Clone or move it there and run again."; exit 1; }
for t in claude jq git /usr/bin/python3; do command -v "$t" >/dev/null || { echo "missing: $t (see README, Requirements)"; exit 1; }; done

echo "Skills -> ~/.claude/skills"
mkdir -p ~/.claude/skills
for d in "$VAULT"/system/skills/*/; do ln -sfn "${d%/}" ~/.claude/skills/; say "$(basename "$d")"; done

echo "Agents -> ~/.claude/agents"
mkdir -p ~/.claude/agents
for f in "$VAULT"/system/agents/*.md; do ln -sfn "$f" ~/.claude/agents/; say "$(basename "$f" .md)"; done

echo "Global session hooks -> ~/.claude/settings.json"
S=~/.claude/settings.json; [ -f "$S" ] || echo '{}' > "$S"
if grep -q 'aios/system/hooks/track-session-start.sh' "$S"; then say "already wired"
else
  cp "$S" "$S.bak.$(date +%s)"
  jq '.hooks.SessionStart += [{"hooks":[{"type":"command","command":"\"$HOME\"/aios/system/hooks/track-session-start.sh","timeout":10,"statusMessage":"aios: loading task context"}]}]
    | .hooks.SessionEnd   += [{"hooks":[{"type":"command","command":"\"$HOME\"/aios/system/hooks/track-session-end.sh","timeout":10}]}]' "$S" > "$S.tmp" && mv "$S.tmp" "$S"
  say "added SessionStart and SessionEnd (backup next to it)"
fi

if [ -d ~/.warp ] || [ -d "/Applications/Warp.app" ]; then
  echo "Warp launch configuration"
  mkdir -p ~/.warp/launch_configurations
  sed "s#__HOME__#$HOME#g" "$VAULT/system/warp/aios.yaml" > ~/.warp/launch_configurations/aios.yaml
  say "~/.warp/launch_configurations/aios.yaml"
fi

agent() {   # render a launchd plist with your home path and load it
  local name="$1" src="$VAULT/system/launchd/local.aios.$1.plist" dst="$HOME/Library/LaunchAgents/local.aios.$1.plist"
  mkdir -p "$VAULT/system/logs/morning-brief" ~/Library/LaunchAgents
  sed "s#__HOME__#$HOME#g" "$src" > "$dst"
  launchctl bootout "gui/$(id -u)" "$dst" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$dst"
  say "scheduled local.aios.$name"
}
for a in "$@"; do
  case "$a" in
    --morning-job) echo "Morning job"; agent morning-brief ;;
    --updater)     echo "Updater";     agent updater ;;
    *) echo "unknown option: $a"; exit 1 ;;
  esac
done

chmod +x "$VAULT"/system/hooks/*.sh "$VAULT"/system/bin/*.sh "$VAULT"/system/bin/*.py
echo
echo "Done. Next: open ~/aios as a vault in Obsidian, then fill in system/me.json and switch on"
echo "the modules you want in system/modules.json (README, Modules)."
