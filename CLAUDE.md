# aios conventions

This directory is an Obsidian vault and a git repo. You are operating inside a
personal knowledge system, not a codebase. Follow these rules in every session.

## Where things go

- `inbox/` : anything captured quickly and not yet filed. Process it, don't add to it unless asked.
- `daily/YYYY-MM-DD.md` : the day's note. Create from `system/templates/daily.md` if missing.
- `projects/<slug>/` : work with a finish line. Each has a `README.md` whose frontmatter carries `type: project`, `status: active | stalled | done`, and `next: <one concrete next action>`.
- `areas/<slug>.md` : ongoing responsibilities. No end date.
- `knowledge/` : evergreen reference. One idea per note. Link rather than duplicate.
- `tasks/<repo>--<branch>.md` : one note per piece of work, keyed on git repo and branch. Created and updated automatically by the global session hooks; `status` is `inprogress | blocked | done`, `next` is the one concrete next step. Edit by hand only when the hooks get it wrong. `kind` is `branch` (real work), `trunk` (main, master, dev: a log of sessions, never in progress) or `workspace`; Home shows only `branch` notes. A task closes itself when its branch is gone locally and on origin, or when a session summary says the work is done; `system/bin/tasks.py close <slug>` does it sooner.
- `tasks/sessions/` : one note per Claude Code session, with a ready `claude -r <id>` command to resume it. Written by `system/bin/sessions.py`.
- `system/` : the OS itself. Templates, skills, agents, hooks, scripts, logs.

## Note format

Every note starts with YAML frontmatter:

```yaml
---
title: Human readable title
created: YYYY-MM-DD
updated: YYYY-MM-DD
type: daily | project | area | knowledge | capture | system
tags: []
---
```

- Filenames are kebab-case. Daily notes are `YYYY-MM-DD.md`.
- Link other notes with `[[wikilinks]]` using the filename without extension.
- Prefer editing an existing note over creating a near-duplicate. Search first.
- Keep notes short. Split when a note grows past one screen.

## Sessions anywhere feed the vault

Two global hooks (installed into `~/.claude/settings.json` by `install.sh`) run in every Claude Code session outside the vault. SessionStart upserts the task note for the repo and branch and hands back its last next step. SessionEnd summarises the transcript with a cheap model and writes one standup-level line (what was done, what is next; no code, no secrets, no customer data) to that task note and to the `## Work` section of today's note. A session that is mainly about a person (HR, health, an individual customer) is recorded as "Sensitive session, not summarised here." `system/bin/summarise-recent.sh` catches up on any session the hooks missed.

## Modules

Everything beyond the core is a module, switched on in `system/modules.json` once it is set up (see README). An off module is skipped by the hooks, the morning job and the health check. Never assume a module is on; read the file.

- `slack_brief` : the `morning-brief` skill writes a `## Brief` into the daily note with four callouts: `[!danger]` ToRush, `[!warning]` ToReply, `[!todo]` Promised, `[!abstract]` ToRead, plus a collapsed `[!quote]` Parked. Items age out by themselves (`system/bin/brief-history.py`); ticks are optional.
- `linear` : `system/bin/linear.py` links task notes to Linear issues (issue key in the branch name, a commit, or `linear: KEY` in frontmatter; `linear: none` opts out), posts each session's standup line on the issue and keeps `tasks/linear.md` as the queue of open issues assigned to the user. Linear is the source of truth: settle status disagreements there, not in the note. Only repos in `work_orgs` (`system/linear/config.json`) are ever sent.
- `standup` : `system/bin/standup.py` writes `system/standup.md`, what to say at the next stand-up.
- `releases` : `system/bin/releases.py` writes `system/releases.md`, services with changes in staging not yet in prod. Read only.
- `updater` : `system/bin/updater.py`, every 30 minutes, ticks off brief items and focus pins that Slack, GitHub or Linear show are done. Never sends anything.
- `agent_suite` : `system/bin/decisions.py` learns how the user decides from their sessions, and the agents in `system/agents/` (planner, implementer, review-triage, ticket-manager) load it with `decisions.py suite --role <role> --dir <folder>`. Agents never read `system/decisions/*.json` directly.
- `backup` : `system/bin/vault-commit.sh` makes one "Vault snapshot" commit a day and pushes it, refusing if the changes look like they hold a credential.

Always on: `system/bin/focus.py` writes the Eisenhower grid (`system/focus.md`, drawn by the `aios-focus` Obsidian plugin) from whatever modules feed it, and `system/bin/health.py` writes `system/health.md`: one quiet line when the switched-on modules are working, a `[!failure]` callout naming the fix when one is not.

Generated notes (`system/health.md`, `focus.md`, `standup.md`, `releases.md`, `agent-suite.md`, `tasks/linear.md`) are never edited by hand.

## Home

`Home.md` is the dashboard. It embeds the generated notes above, today's `## Brief`, and the In progress and Sessions tables from `system/bases/`. The vault's SessionStart hook keeps its date current. Don't add content there; add it to the notes it reads.

The user reads aios; they do not maintain it. Nothing may depend on them ticking, closing, filing or committing. When a job fails it has to say so by itself.

## How to behave

- Read today's daily note at the start of a session if it exists.
- When you change the vault, append one line to `system/logs/YYYY-MM.md`:
  `- HH:MM  <what you did>  (<files touched>)`
- Never delete a note. Move it to `inbox/archive/` instead and say so.
- Never commit or push unless asked. The one standing exception is the daily backup when the `backup` module is on.
- Secrets and credentials never go in this vault. Tokens live in the macOS keychain.
- Colleagues may appear by first name with a one-line work ask, nothing more. Customer and candidate identifiers are always masked. Sensitive personal matters are never summarised here; point at the source system instead.

## Git

- `main` is the only branch. Hand-made commits are small and describe the note change; the daily snapshot carries everything else.
- `.obsidian/workspace*.json` is per-machine and ignored. Everything else syncs.
