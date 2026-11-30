---
name: capture
description: Capture a quick thought, link, task, or idea into the aios vault inbox so it is not lost. Use whenever the user says "capture", "note this", "jot down", "remember this for later", "add to inbox", "inbox this", or pastes something and says "save that". Only applies when working inside the aios vault (~/aios).
---

# capture

Get the thing out of the user's head and into `inbox/` in under ten seconds. Do not file, tag, or expand it. Processing happens in the weekly review.

## Steps

1. Work out the vault root: `~/aios`. If the current directory is not inside it, still write there.
2. Make a short kebab-case slug (3 to 6 words) from the content.
3. Write `inbox/YYYY-MM-DD-HHMM-<slug>.md` using the current local date and time:

```markdown
---
title: <one-line title>
created: YYYY-MM-DD
updated: YYYY-MM-DD
type: capture
tags: [inbox]
---

<the captured content, verbatim, lightly tidied>

Source: <URL, person, or "conversation" if none>
```

4. Append one line under `## Captured` in today's note `daily/YYYY-MM-DD.md`:
   `- [[YYYY-MM-DD-HHMM-<slug>]]  <title>`
   Create the daily note from `system/templates/daily.md` first if it does not exist.
5. Append one line to `system/logs/YYYY-MM.md`: `- YYYY-MM-DD HH:MM  captured <title>  (inbox/<file>)`.
6. Reply with one line: the title and the filename. Nothing else.

## Rules

- Never commit.
- Never edit an existing inbox note. Each capture is a new file.
- If the content contains a credential or someone else's personal data, capture a reference to it instead of the data and say so.
