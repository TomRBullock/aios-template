---
name: learn
description: Record something for the user's agents to know from now on, without waiting for the session to end. A fact about how their team, process or systems work, a rule about how they decide, or a read of the current session so far. Use when the user says "learn this", "learn from this", "note that for the agents", "the agents should know", "remember how I decide", "take note of that", "add that as a fact", "that's a rule", or "/learn". Not for quick captures to the inbox (that is the capture skill).
---

# learn

Put what the user just told you into the agent suite, so every agent has it the next time it starts. It takes one command; do not discuss it first.

Work out which of three things it is:

**A fact**: something true about their world that an agent could not find in the code: how the team's process works, what a state or label means, who owns a system, what is retired or special. Write it as one plain sentence that will still be true next month.

    /usr/bin/python3 ~/aios/system/bin/decisions.py learn --fact "<sentence>"

Add `--repo <repo-name>` when it is only true of one repo.

**A rule about how they decide**: what they would choose in a kind of situation. Write it as one sentence beginning "The user ", stating one tendency, concrete enough that a later decision could confirm or contradict it. Pick the role that needs it: planning (scope, trade-offs, when to ask), implementation (how a change is written), review (which findings matter), tickets (how tickets are written and moved), collaboration (how an assistant should work with them).

    /usr/bin/python3 ~/aios/system/bin/decisions.py learn --rule "The user <...>" --role <role>

Add `--repo <repo-name>` when it only applies in one repo. A rule they state themselves starts as supported, above the ones inferred from their sessions.

**"Learn from this session"**, with nothing specific named: read the session so far.

    /usr/bin/python3 ~/aios/system/bin/decisions.py learn --now --dir "$PWD"

Rules:

- If what they said holds both a fact and a rule, record both.
- Their words decide the content; tidy the sentence, do not widen it.
- Nothing about an individual person, and no code, paths, secrets or customer data.
- Reply with one line saying what was recorded and as what. If it is unclear whether they meant a fact or a rule, record your best reading and say which you chose.
