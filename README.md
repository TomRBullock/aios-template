# aios

A personal AI operating system for an engineer who works in Claude Code. One folder that is three things at once:

- an **Obsidian vault**: plain markdown you read,
- the **working directory for Claude Code**: run `claude` here and it knows your day,
- a **git repo**: the whole thing moves between machines with one clone.

| Layer   | Tool        | Role                                    |
|---------|-------------|-----------------------------------------|
| Storage | Obsidian    | Viewer and editor for plain markdown    |
| Kernel  | Claude Code | Reads, writes and acts on the vault     |
| Shell   | any terminal (Warp config included) | Where you drive it |

The idea: **you read aios, you don't maintain it.** Every Claude Code session you run, in any repo, reports into the vault by itself: a task note per branch, a standup line per session, a resume command per session. Optional modules add a Slack morning brief, Linear sync, a stand-up summary, a release tracker and agents that learn how you decide. Nothing depends on you ticking or filing anything, and anything that breaks says so on Home.

This repo is a blank template: the machinery, no notes and no data.

## Layout

```
Home.md      dashboard: health, focus grid, stand-up, today's brief, work in progress, open sessions
CLAUDE.md    the constitution: conventions Claude follows in this vault (edit it to taste)
inbox/       raw captures, unsorted. Empty is the goal.
daily/       one note per day, YYYY-MM-DD.md
projects/    things with an end date and an outcome
areas/       ongoing responsibilities with no end date
knowledge/   evergreen reference, one idea per note
tasks/       one note per repo+branch, written by the session hooks
  sessions/  one note per Claude Code session, with its resume command
system/
  me.json        your identifiers (Slack user id, GitHub login): the only personal file
  modules.json   which optional modules are on
  templates/     note templates
  skills/        Claude Code skills, linked into ~/.claude/skills
  agents/        Claude Code agents, linked into ~/.claude/agents
  hooks/         vault hooks (daily note) and the global session trackers
  bin/           the scripts behind every module
  bases/         Obsidian Bases tables that Home embeds
  launchd/       schedules for the morning job and the updater
  linear/ releases/ standup/   module settings
  logs/          what Claude and the jobs did
.obsidian/   vault settings and two local plugins (aios-focus, aios-releases)
.claude/     project settings: the vault's own hooks
install.sh   wires it into your machine
```

## Requirements

- macOS (the jobs use launchd and the keychain). Linux works for the core with a cron entry instead.
- [Claude Code](https://claude.com/claude-code), signed in.
- [Obsidian](https://obsidian.md), with the core **Bases** plugin enabled.
- `jq`, `git`, and Python 3 at `/usr/bin/python3` (`xcode-select --install` provides it). With Homebrew: `brew install jq`.
- `gh` (GitHub CLI), signed in, for the releases module and review pins.

## Install

1. **Make it yours.** Click *Use this template* on GitHub, make the new repo **private** (it will hold your notes), and clone it to exactly `~/aios`; the scripts assume that path.

   ```bash
   git clone git@github.com:<you>/aios.git ~/aios
   cd ~/aios
   ./install.sh
   ```

   `install.sh` links the skills and agents into `~/.claude/`, merges the two global session hooks into `~/.claude/settings.json` (it backs the file up first), and installs the Warp launch configuration if you use Warp. Run it again any time; it is idempotent.

2. **Open the vault.** Obsidian, *Open folder as vault*, pick `~/aios`. Turn on community plugins when asked (the two plugins are local files in `.obsidian/plugins/`, nothing is downloaded). Pin `Home.md`.

3. **Say who you are.** Fill in `system/me.json`. Leave anything you don't use empty.

4. **Try it.** Run `claude` in any git repo, do some work, exit. Within a minute there is a note in `tasks/` and a line under `## Work` in today's daily note. Run `claude` in `~/aios` and it already knows today's note.

That's the core. Everything below is optional.

## Core (always on)

| Piece | What it does |
|---|---|
| Vault hooks (`.claude/settings.json`) | A session in `~/aios` creates today's note from the template and loads it into context. |
| Global hooks (`system/hooks/track-session-*.sh`) | Every session elsewhere: start upserts `tasks/<repo>--<branch>.md` and hands Claude the last next step; end summarises the transcript with Haiku into that note and today's `## Work`. |
| `sessions.py` | A note per session in `tasks/sessions/` with `cd <dir> && claude -r <id>`. `sessions.py list <words>` searches, `sessions.py resume <words>` reopens one. Idle sessions close themselves after 3 days. |
| `tasks.py` | Tidies task notes; closes a task once its branch is gone. `tasks.py close <slug>` closes one by hand. |
| `focus.py` + `aios-focus` plugin | An Eisenhower grid on Home from the brief, Linear and your task notes. Drag pins, mark Done. |
| `health.py` | One quiet line on Home when the modules you switched on work, a red callout naming the fix when one does not. |
| Skills | `/capture` drops a thought into the inbox; `/weekly-review` processes the inbox and updates project next actions. |

## Modules

Set each up, then switch it on in `system/modules.json`. Most need the **morning job**, the weekday 07:45 launchd run that does the daily work (it also runs at login, and skips days already done):

```bash
./install.sh --morning-job
```

### `slack_brief`: the morning brief

Reads Slack since the last working morning and writes four lists into today's note: **ToRush**, **ToReply**, **Promised** (things you said you'd do) and **ToRead**. Items leave by themselves when Slack shows them handled, or by age.

1. Connect the Slack connector in claude.ai (Settings, Connectors). Claude Code uses claude.ai connectors automatically.
2. Put your Slack member id in `system/me.json` (`slack_user_id`; Slack profile, *Copy member ID*).
3. Edit `system/skills/morning-brief/watch-channels.md` (alert and incident channels read in full), `ignore-channels.md` and `promise-phrases.md`.
4. Try it by hand: `/morning-brief` in a session in `~/aios`. Then `"slack_brief": true`.

### `linear`: Linear as the source of truth

Links task notes to Linear issues, posts each session's standup line as a comment on its issue, moves a Todo issue to In Progress when you start work on it, and keeps `tasks/linear.md`, your open queue.

1. Edit `system/linear/config.json`: `workspace`, `work_orgs` (the GitHub orgs whose repos count as work; nothing else is ever sent), `default_team` (your team key, like `ENG`).
2. Sign in once: `python3 system/bin/linear.py auth` (OAuth in the browser; the token goes in the keychain, never the vault), then `linear.py check` and `linear.py sync --force`.
3. `"linear": true`. A branch named like `feat/ENG-123-thing` links itself; otherwise the start hook suggests a match and `linear.py link <slug> ENG-123` (or `none`) settles it.

### `standup`: what to say at stand-up

Each morning writes `system/standup.md`: a short summary, then Done, In progress and Blocked, since your last stand-up, from your session summaries.

1. Connect Google Calendar in claude.ai. It is used only to find stand-up days.
2. In `system/standup/config.json`, set `match` to the start of your stand-up's calendar title. `fallback_weekdays` (0 = Monday) is used if the calendar can't be read.
3. `"standup": true`.

### `releases`: what's waiting to ship

For teams that release by promoting a branch (staging branch ahead of prod branch = unreleased). Writes `system/releases.md` and draws a card per service with its open pull requests.

1. In `system/releases/config.json`: `dir` is a folder holding your service checkouts; `staging_branch` and `prod_branches`; `strip_prefix` trims a common repo prefix for display.
2. `gh auth status` must be signed in. Then `"releases": true`.

### `updater`: ticks things off for you

Every 30 minutes on working hours: a review request you've reviewed, a brief item whose Slack thread shows you replied, an issue that's Done. It asks a small read-only Claude run, which may only answer DONE or OPEN. Never sends anything. Needs `slack_brief` and/or `linear`.

```bash
./install.sh --updater
```

Then `"updater": true`.

### `agent_suite`: agents that decide like you

The most experimental module. `decisions.py` reads your own Claude Code sessions for the moments you corrected, refused or chose something, forms hypotheses about how you decide ("prefers the smallest change that fixes the ticket"), and tests them against later sessions by blind prediction. Beliefs that keep predicting you correctly become rules. The four agents in `system/agents/` (`planner`, `implementer`, `review-triage`, `ticket-manager`) load the beliefs for their role before they start, and the `/build-ticket` skill runs a ticket through them to a draft pull request. `/learn` records a fact or rule straight away.

1. Read `system/agents/*.md` and `system/skills/build-ticket/SKILL.md`, and edit the standing permissions to what you are comfortable with (by default: draft pull requests only, never merge or release).
2. `"agent_suite": true`. Each session is read as it ends; `decisions.py extract --days 30` back-fills from past sessions, `decisions.py group --rebuild` forms the first beliefs, and `system/agent-suite.md` shows how well it predicts you.

Its data (`system/decisions/`) is about you: keep the repo private.

### `backup`: daily snapshot

One "Vault snapshot" commit a day from the morning job, pushed to `origin`, refused if the diff looks like it holds a credential. Add a private remote, then `"backup": true`.

## Make it your own

- `CLAUDE.md` is yours to rewrite: it is how Claude behaves in the vault.
- New skill: a folder in `system/skills/<name>/SKILL.md`, then `./install.sh`.
- Prompts the jobs use live at the top of each script in `system/bin/`, in plain English.
- Off modules cost nothing: Home's embed for one simply shows its placeholder note. Delete the embed from `Home.md` if you'll never use it.

## Privacy

- Keep your copy **private**. Notes, summaries and the agent suite are about you and your work.
- Tokens live in the macOS keychain. `.gitignore` keeps caches and logs out of git, and the backup refuses anything that looks like a secret.
- Summaries are standup level by design: no code, no secrets, no customer data, and sessions mainly about a person are not summarised at all.
