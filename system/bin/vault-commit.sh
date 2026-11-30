#!/bin/bash
# Daily backup of the vault: one "Vault snapshot" commit a day, pushed to origin.
# Run by morning-brief.sh, which launchd starts every weekday morning and at login.
# By hand: system/bin/vault-commit.sh [--force]   (--force commits again the same day)
# Refuses to commit when the changes look like they contain a credential; health.py
# then reports the stalled backup on Home. Log: system/logs/vault-commit.log
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export GIT_TERMINAL_PROMPT=0
LOG="$ROOT/system/logs/vault-commit.log"
TODAY=$(date +%F)
say() { echo "$(date '+%F %H:%M')  $*" >> "$LOG"; }
cd "$ROOT" || exit 1
[ "$(git rev-parse --abbrev-ref HEAD 2>/dev/null)" = "main" ] || { say "not on main, skipping"; exit 0; }

push() {
  [ -n "$(git rev-list '@{u}..HEAD' 2>/dev/null)" ] || return 0
  if git push --quiet origin main >> "$LOG" 2>&1; then say "pushed"; else say "PUSH FAILED"; return 1; fi
}

if [ "${1:-}" != "--force" ] && git log -1 --format='%cs %s' | grep -q "^$TODAY Vault snapshot"; then
  push; exit $?
fi
if [ -z "$(git status --porcelain)" ]; then push; exit $?; fi

git add -A
# Secrets never live in the vault. Stop rather than publish one.
HITS=$(git diff --cached -U0 | grep '^+' | grep -v '^+++' \
  | grep -nE 'lin_(api|oauth)_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-ant-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}\.' \
  | cut -c1-60)
if [ -n "$HITS" ]; then
  git reset --quiet
  say "NOT COMMITTED: something that looks like a credential is in the changes. Find it with: git diff | grep -nE 'lin_api_|xox|ghp_|sk-ant-|AKIA|PRIVATE KEY|eyJ'"
  exit 1
fi
N=$(git diff --cached --name-only | wc -l | tr -d ' ')
if git commit --quiet -m "Vault snapshot $TODAY" >> "$LOG" 2>&1; then say "committed $N files"; else say "COMMIT FAILED"; exit 1; fi
push
