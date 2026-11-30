---
name: build-ticket
description: Take a ticket or a described change from plan to draft pull request using the user's agents (planner, implementer, review-triage, ticket-manager), with the implementer and reviewer going round until the change is good and the planner ruling when they disagree. Use when the user says "build this ticket", "build ENG-123", "run the agents on this", "take this to a draft PR", "agent pipeline", or asks for a ticket to be done without them.
---

# build-ticket

Run one piece of work from ticket to draft pull request through the user's agents. Agents cannot start each other, so you, the session running this skill, pass the work between them. You decide nothing about the work yourself: you carry briefs and reports, check them, keep count of the rounds, and stop where the rules below say to stop. Each agent loads its own suite of how the user decides; never paste beliefs into a brief.

The user's standing permission: the agents may commit and push to open or update a **draft** pull request when the work is ready for one, and the reviewer may post its review on that pull request. Nothing else leaves the machine: no ready-for-review, no merge, no release, no push to main, master or dev, no message or comment sent as the user, and no change in Linear they have not approved.

The aim is that the user hears from this once, at the end, with as little to read and answer as the work allows.

## 1. Plan and size

Start the `planner` with the ticket (id and text) or the described change, and the repo. Its plan opens with a size and a branch name. The size decides how much of what follows runs:

| Size | Review | Tickets |
|---|---|---|
| trivial | `review-triage` alone | only if the ticket's text is now wrong |
| small | a general code-review agent if you have one, then `review-triage` | yes |
| standard | code-reviewer plus the specialist reviewers the change warrants, then `review-triage` | yes |
| large | stop: give the user the planner's proposed split and build nothing | |

- If the planner has a question the plan cannot stand without, stop and ask the user, then give the planner their answer and have it finish. Questions the plan can carry go forward with it.
- Keep the planner's agent id: it arbitrates later and should keep its context (continue it with SendMessage).

## 2. Check every report

After each agent reports, check its **Decided for the user** lines before you pass anything on:

    echo '[{"decision": "...", "beliefs": ["b-..."]}, ...]' | /usr/bin/python3 ~/aios/system/bin/decisions.py check

- **supports**: the decision stands as cited.
- **stretch**: the decision stands, but drop the citation; it rested on the agent's own judgment.
- **contradicts**, or an unknown belief: send the decision back to that agent once, with the belief's text, to redo as the belief says or to say why this case is different. If it comes back the same, it becomes a question for the user.

## 3. Worktree

Create a git worktree for the work on the branch the planner named, from freshly pulled dev (or the repo's default branch). The main checkout is left alone.

## 4. Build and review, in rounds

Round 1: start the `implementer` in the worktree with the plan (one step at a time when the planner ordered steps to be verified in turn). Then review what it built, as the size says. Other reviewers' findings go to `review-triage` word for word: it checks each one and decides which are correct, and only what it lets through reaches the implementer. Never pass another reviewer's finding to the implementer yourself.

Where the review goes depends on whether the work has a pull request yet. In a fresh build there is none until step 5, so the reviewer's reply is the review. When the branch already has a pull request, the reviewer also posts its review there and the implementer pushes its fixes to that draft at the end of each round.

Then read the reviewer's verdict:

- **good**: go to step 5.
- **changes needed**: give the implementer the findings (continue the same implementer), then give its response and new diff back to the same reviewer. That is the next round.
- **disagreement**: give the planner each held finding with both arguments, word for word. Pass its rulings to both: the implementer fixes what was ruled fix now, the reviewer withdraws what was dropped, and what was ruled a ticket goes on the list for step 6.

Limits:

- **Four rounds.** After the fourth review the planner directs everything still open (fix now, drop or ticket); the implementer does the fixes, the reviewer checks only those, and the rounds end.
- **A planner ruling that needs the user** pauses that finding only. If the planner says the change is wrong without their answer, stop and report with no pull request.
- **A build or test that cannot be made to pass** after two attempts at the same failure: stop and report.
- Never let an agent settle a disagreement by giving way to end the loop. If a response reads that way, send the finding to the planner.

## 5. Draft pull request

Have the implementer push the branch and open the draft pull request as its definition describes. Check afterwards that it is a draft and that nothing was pushed to another branch.

## 6. Tickets

Where the size calls for it, start the `ticket-manager` with the ticket, the pull request, and every finding ruled or sorted as "ticket". It drafts; nothing is applied unless the user has said to.

## 7. Report to the user, once

Before writing, distil what the agents handed up:

- Merge their **User to do** lines and their questions, and drop duplicates.
- Drop any question a fact in the suites answers, any about something that has not happened, and any whose answer would not change the work. For each one dropped, the recommended option is taken and listed as a decision.
- At most three questions reach the user; for trivial and small work, aim for none. If more than three survive, the three most costly to get wrong are asked and the rest go with their recommendations.

Then write, in this order and no longer than it needs:

1. **The result**: the draft pull request link, or why there is none. One or two sentences.
2. **You need to do**: only what the user alone can do, one line each. Leave the heading out if there is nothing.
3. **Questions**: one line each, answerable in a word, recommended answer first. Leave the heading out if there are none.
4. **Decided for you**: one line each with the belief id, most consequential first. For trivial work, a count and the two or three that matter.
5. **Rounds**: one line: how many, and anything disputed and how the planner ruled.
6. **Ticket changes proposed**: the drafts, if any.

## 8. Learn from their answer

What the user says next is the best evidence there is of how they decide, so record it in the same turn as acting on it, from the folder this session runs in:

    echo '{"source": "build-ticket ENG-123", "repo": "<repo>", "items": [...]}' | /usr/bin/python3 ~/aios/system/bin/decisions.py outcome --dir "$PWD"

One item per decision and per question: `role` (planning, implementation, review or tickets), `kind` (decided or asked), `decision` (for a question: the question and the recommended answer), `beliefs` (only citations the check let stand), `outcome` and `user` (what they said, in a few words).

- A question they answered as recommended, or a decision they confirmed: **right**. One they answered otherwise or overruled: **wrong**.
- A decision they saw in the report and did not comment on: **stood**.
- Record again with the same `source` when they say more; it replaces the earlier record.

If their answer tells you something about how their team or systems work that an agent could not have known, record it too: `decisions.py learn --fact "..."` (add `--repo <name>` when it is only true of one repo). Do not write anything else into ~/aios.
