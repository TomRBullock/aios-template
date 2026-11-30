---
name: weekly-review
description: Run the aios weekly review. Processes every note in inbox/, updates project next actions, archives stale items, and writes a review note. Use when the user says "weekly review", "review the week", "process my inbox", "clear the inbox", or "what did I do this week". Only applies inside the aios vault (~/aios).
---

# weekly-review

Turn a week of captures into filed notes and clear next actions. Work from the vault root `~/aios`. Follow the vault's CLAUDE.md for note format and placement.

## Steps

### 1. Gather

- List every file in `inbox/` except `archive/`.
- Read the daily notes from the last 7 days in `daily/`.
- Read each `projects/*/README.md` and note its stated next action.

### 2. Process the inbox, one note at a time

For each inbox note decide one of:

- **Project**: belongs to an existing project. Move it into `projects/<slug>/` and link it from that project's README.
- **New project**: it is a goal with a finish line and no home yet. Create `projects/<slug>/README.md` with status, outcome, and next action. Move the note in.
- **Area**: ongoing responsibility. Fold the content into `areas/<slug>.md` and move the capture to `inbox/archive/`.
- **Knowledge**: a reusable fact or reference. Write or extend a note in `knowledge/` and archive the capture.
- **Done or dead**: move to `inbox/archive/`.

Ask the user only when a note is genuinely ambiguous. Batch all questions into one message at the end of this step rather than stopping on each.

### 3. Update projects

For every project README, make sure it has a current `status` and a single concrete `next action`. Mark projects with no activity in 30 days as `stalled` and list them for the user.

### 4. Write the review note

Create `daily/YYYY-WNN-review.md` (ISO week number) with frontmatter `type: daily`, `tags: [review]` and these sections:

- **Done**: what the daily notes show was finished.
- **Filed**: what moved where from the inbox.
- **Next week**: the next action from each active project.
- **Stalled**: projects flagged in step 3.
- **Questions**: anything that needs the user's decision.

### 5. Log and report

- Append a line to `system/logs/YYYY-MM.md` summarising the review.
- Reply with the review note's contents, then the list of files changed.

## Rules

- Never delete. Archive to `inbox/archive/`.
- Never commit. End by telling the user how many files changed and that `git status` will show them.
- Keep every note short. Split rather than grow.
