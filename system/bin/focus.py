#!/usr/bin/env python3
"""Eisenhower grid: where the user's attention should go, on one screen.

Writes system/focus.md, which Home embeds above the brief. Work only. Nothing is typed
in by hand: the grid is rebuilt from what the vault already knows, by rules, so the same
inputs always give the same grid and every Do-now line says why it is there.

  Do now            urgent and important
                      brief ToRush; Linear issues that are Urgent, overdue or due within
                      2 working days; promises that are overdue or due this week
  Plan              important, not urgent
                      Linear issues in progress, High priority or in the current cycle;
                      promises with a later deadline or tied to such an issue;
                      branches worked on in the last 3 days that no issue covers
  Quick or hand off urgent, not important
                      brief ToReply; promises with no deadline; pull requests waiting on
                      the user's review (more urgent the longer they wait)
  Ignore for now    neither: counts only
                      parked promises, stale tasks, on-hold and backlog issues

Urgency comes from dates and the brief's own lists. Importance comes from Linear
priority, state and cycle, so with Linear out of sync the Plan box is thin; the note
says so.

Each item gets a position, x for urgency and y for importance, 0 to 1, and its box
follows from which side of 0.5 it falls. system/focus.json carries the positions to the
aios-focus Obsidian plugin (.obsidian/plugins/aios-focus), which draws them as pins on
a real grid. The user can drag a pin or mark it Done; both are saved in
system/focus-overrides.json, win over the rules here, and last until the item goes away.

system/bin/updater.py runs every 30 minutes and marks an item done by itself when it can see
that it is: The user replied in the Slack thread, reviewed the pull request, or the Linear issue was
closed (system/focus-auto.json). Such an item leaves the board like one the user marked Done, and
"Bring back" on the board overrules it.

Every day gets a record in system/focus/YYYY-MM-DD.json: what was on the board, where, and
what was done (marked Done by the user, or closed elsewhere during the day). The first run of a
later day freezes it and puts an aios-focus block in that day's daily note, so the plugin
can show any past day's grid with the done pins ringed in green.

A Done brief item is also kept out of later briefs (brief-history.py reads the same file). The callouts in focus.md are
the fallback when the plugin is off, laid out 2x2 by .obsidian/snippets/eisenhower.css.

  focus.py [--quiet] [--print]

Run by the morning brief and by both session hooks in the background; safe by hand.
"""
import datetime, glob, json, os, re, sys

VAULT = os.path.join(os.path.expanduser("~"), "aios")
NOTE = os.path.join(VAULT, "system", "focus.md")
ISSUES = os.path.join(VAULT, "system", "linear", "issues.json")
DATA = os.path.join(VAULT, "system", "focus.json")
OVERRIDES = os.path.join(VAULT, "system", "focus-overrides.json")
DAYS = os.path.join(VAULT, "system", "focus")
AUTO = os.path.join(VAULT, "system", "focus-auto.json")     # what updater.py found done by itself
REVIEWS = os.path.join(VAULT, "system", "reviews.json")     # pull requests waiting on the user's review
PER_BOX = 4
ACTIVE_DAYS = 3
STALE_DAYS = 14
TODAY = datetime.date.today()
NOW = datetime.datetime.now()
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
SECTIONS = {"danger": "ToRush", "warning": "ToReply", "todo": "Promised", "abstract": "ToRead", "quote": "Parked"}
DO, PLAN, QUICK, IGNORE = 0, 1, 2, 3


def working_days_until(day):
    """Working days from today to `day`; negative when it has passed."""
    if day < TODAY:
        return -1
    d, n = TODAY, 0
    while d < day:
        d += datetime.timedelta(days=1)
        n += d.weekday() < 5
    return n


def nice(day):
    return day.strftime("%a %-d %b")


def shorten(text, limit=96):
    text = re.sub(r"\s*\[open\]\([^)]*\)\s*$", "", text).strip()
    text = re.sub(r"\*\*(#incident-\d{4}-\d\d-\d\d)[^*]*\*\*", r"**\1…**", text)   # incident channel names run long
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:. ")
    if cut.count("**") % 2:
        cut += "**"
    if cut.count("`") % 2:
        cut += "`"
    return cut + "…"


def deadline_in(text):
    """(date, overdue) parsed from a brief line such as 'due this Fri 27 Nov' or 'Was due Mon'."""
    if re.search(r"\bwas due\b", text, re.I):
        return None, True
    m = re.search(r"\b(?:due|by|deadline)\b[^.;\[]{0,24}?\b(\d{1,2}) (%s)[a-z]*\b" % "|".join(MONTHS), text, re.I)
    if not m:
        return None, False
    day, month = int(m.group(1)), MONTHS.index(m.group(2).lower()[:3]) + 1
    for year in (TODAY.year, TODAY.year + 1):
        try:
            d = datetime.date(year, month, day)
        except ValueError:
            return None, False
        if d >= TODAY - datetime.timedelta(days=120):
            return d, d < TODAY
    return None, False


def read_brief():
    """Open action items from the newest brief, plus that brief's day and time."""
    for path in sorted(glob.glob(os.path.join(VAULT, "daily", "*.md")), reverse=True):
        day = os.path.basename(path)[:-3]
        if day > TODAY.isoformat():
            continue
        text = open(path).read()
        m = re.search(r"^## Brief\n(.*?)(?=^## |\Z)", text, re.S | re.M)
        if not m or "Slack not reachable" in m.group(1):
            continue
        items, section = [], None
        for line in m.group(1).splitlines():
            s = re.match(r"> \[!(\w+)\]", line)
            if s:
                section = SECTIONS.get(s.group(1))
                continue
            it = re.match(r"> - (?:\[( |x|X)\] )?(.*)", line)
            if not it or not section or it.group(2).strip() == "nothing" or (it.group(1) or " ") != " ":
                continue
            body = it.group(2).strip()
            link = re.search(r"\[open\]\((https?://[^)\s]+)\)", body)
            items.append({"section": section, "text": body, "link": link.group(1) if link else ""})
        made = re.search(r"Generated (\d\d:\d\d)", m.group(1))
        return items, day, made.group(1) if made else ""
    return [], "", ""


def read_issues():
    """The user's open Linear issues as cached by the last successful sync, and how old that is."""
    try:
        data = json.load(open(ISSUES))
        synced = datetime.datetime.fromisoformat(data["synced"])
        return data.get("issues", []), synced, data.get("blocked_states", [])
    except Exception:
        return [], None, []


def read_tasks():
    out = []
    for path in glob.glob(os.path.join(VAULT, "tasks", "*.md")):
        m = re.match(r"---\n(.*?)\n---", open(path).read(), re.S)
        fm = {}
        for line in (m.group(1).splitlines() if m else []):
            k, _, v = line.partition(": ")
            fm[k.strip()] = v.strip().strip('"')
        if fm.get("type") == "task":
            fm["slug"] = os.path.basename(path)[:-3]
            out.append(fm)
    return out


def issue_keys(text):
    return set(k.upper() for k in re.findall(r"\b([A-Za-z]{2,6}-\d{1,6})\b", text or ""))


def due_x(day):
    """Urgency (0 to 1) of a deadline. 0.5 and above counts as urgent."""
    n = working_days_until(day)
    if n < 0:
        return 0.97
    if n <= 2:
        return (0.93, 0.86, 0.76)[n]
    if day.isocalendar()[:2] == TODAY.isocalendar()[:2]:
        return 0.62
    return max(0.12, 0.46 - 0.015 * n)


def label_of(text, keys):
    """A few words to print beside a pin: who or where, plus the issue when there is one."""
    m = re.match(r"\*\*([^*]+)\*\*(?:, ([A-Z][\w-]+))?", text)
    who = (m.group(2) or m.group(1)) if m else text[:18]
    inc = re.match(r"#incident-\d{4}-(\d\d)-(\d\d)", who)
    if inc:
        who = "incident %d %s" % (int(inc.group(2)), MONTHS[int(inc.group(1)) - 1].capitalize())
    key = sorted(keys)[0] if keys else ""
    out = who + (" · " + key if key else "")
    return out if len(out) <= 26 else out[:25].rstrip() + "…"


def read_overrides():
    try:
        data = json.load(open(OVERRIDES))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build():
    """Every item with a position: x is urgency, y is importance, both 0 to 1, 0.5 and above meaning yes."""
    brief, brief_day, brief_time = read_brief()
    issues, synced, blocked_states = read_issues()
    tasks = read_tasks()
    linear_fresh = bool(synced) and (NOW - synced).total_seconds() < 26 * 3600
    items, counts = [], {}

    def count(label, n=1):
        counts[label] = counts.get(label, 0) + n

    def add(id_, kind, label, text, x, y, why, link="", wiki=""):
        items.append({"id": id_, "kind": kind, "label": label, "text": text, "link": link, "wiki": wiki,
                      "why": why, "x": round(x, 3), "y": round(y, 3)})

    # ---- Linear: importance lives here ----
    weight, by_key = {}, {}   # issue key -> (x, y, why) or None for "not worth a pin"
    pri_y = {1: 0.95, 2: 0.80, 3: 0.60, 4: 0.35, 0: 0.45}
    for i in issues if linear_fresh else []:
        key, pri, state = i["identifier"], i.get("priority") or 0, i.get("state", {})
        by_key[key] = i
        y = pri_y.get(pri, 0.45)
        due = None
        try:
            due = datetime.date.fromisoformat(i["dueDate"]) if i.get("dueDate") else None
        except ValueError:
            pass
        cyc = i.get("cycle") or {}
        in_cycle = bool(cyc.get("startsAt")) and cyc["startsAt"][:10] <= TODAY.isoformat() <= (cyc.get("endsAt") or "")[:10]
        if state.get("name") in blocked_states:
            weight[key] = None
            count("on-hold issues")
        elif due and due < TODAY:
            weight[key] = (0.97, max(y, 0.6), "was due %s" % nice(due))
        elif pri == 1:
            weight[key] = (0.86, 0.95, "Urgent in Linear")
        elif due and working_days_until(due) <= 2:
            weight[key] = (due_x(due), max(y, 0.6), "due %s" % nice(due))
        elif state.get("type") == "started":
            weight[key] = (0.40, max(y, 0.58), state.get("name", "In progress").lower() + (", High" if pri == 2 else ""))
        elif pri == 2:
            weight[key] = (0.32, 0.80, "High priority" + (", due %s" % nice(due) if due else ""))
        elif in_cycle and state.get("type") == "unstarted":
            weight[key] = (0.28, max(y, 0.55), "this cycle")
        else:
            weight[key] = None
            count("backlog issues")

    used = set()   # issue keys already shown through a brief line

    # ---- The brief: urgency lives here ----
    for it in brief:
        text, sec = it["text"], it["section"]
        keys = issue_keys(text)
        if sec == "Parked":
            count("parked promises")
            continue
        if sec == "ToRead":
            continue
        id_ = it["link"].split("?")[0] if it["link"] else re.sub(r"\W+", "-", text.lower())[:60]
        tied = sorted(((weight[k], k) for k in keys if weight.get(k)), key=lambda w: -(w[0][0] + w[0][1]))
        day, overdue = deadline_in(text) if sec == "Promised" else (None, False)
        if sec == "ToRush":
            kind, x, y = "rush", 0.92, 0.85
            why = "flagged in today's brief" if brief_day == TODAY.isoformat() else "flagged in the last brief"
        elif sec == "ToReply":
            kind, x, y, why = "reply", 0.70, 0.28, "waiting on your reply"
        elif overdue:
            kind, x, y, why = "promise", 0.97, 0.70, "promise, overdue" + (" since %s" % nice(day) if day else "")
        elif day:
            kind, x, y, why = "promise", due_x(day), max([0.68] + [w[0][1] for w in tied]), "promise, due %s" % nice(day)
        elif tied:
            (x, y, iwhy), k = tied[0]
            kind, why = "promise", "promise, %s %s" % (k, iwhy)
        elif any(k in weight for k in keys):
            count("promises on held issues")
            used |= keys
            continue
        else:
            kind, x, y, why = "promise", 0.60, 0.30, "promise, no deadline"
        used |= set(k for k in keys if k in weight)
        add(id_, kind, label_of(text, keys), re.sub(r"\s*\[open\]\([^)]*\)\s*$", "", text), x, y, why, link=it["link"])

    # ---- Issues no brief line covered ----
    for key, w in weight.items():
        if key in used or not w:
            continue
        i = by_key[key]
        add(key, "issue", key, "**%s** %s" % (key, i["title"]), w[0], w[1], w[2], link=i.get("url", ""))

    # ---- Branches in flight that Linear does not know about (or cannot tell us about) ----
    for t in tasks:
        if t.get("kind") != "branch" or t.get("status") == "done" or t.get("done") == "true":
            continue
        try:
            age = (TODAY - datetime.date.fromisoformat(t.get("updated", ""))).days
        except ValueError:
            continue
        linked = t.get("tracked") == "linear"
        if linked and linear_fresh:
            continue                      # its issue has already been placed
        if age <= ACTIVE_DAYS:
            branch, nxt = t.get("branch", t["slug"]), t.get("next", "")
            text = "**%s / %s**" % (t.get("repo", ""), branch)
            if nxt and nxt not in ("none", "not yet known"):
                text += ": " + nxt
            keys = issue_keys(branch)
            short = sorted(keys)[0] if keys else branch.split("/")[-1][:24]
            add(t["slug"], "branch", short, text, 0.38 - 0.06 * age, 0.60, "worked on %s" % (
                "today" if age == 0 else "yesterday" if age == 1 else "%d days ago" % age), wiki=t["slug"])
            items[-1]["touched"] = t.get("updated", "")   # a branch marked Done returns if worked on after that
        elif age > STALE_DAYS and not linked:
            count("stale tasks")
        else:
            count("quiet branches")

    # ---- Pull requests waiting on the user's review (updater.py keeps the list from GitHub) ----
    try:
        reviews = json.load(open(REVIEWS))
    except Exception:
        reviews = {}
    for pr in reviews.get("open", []) + [p for p in reviews.get("recent", []) if p.get("done") == TODAY.isoformat()]:
        asked = datetime.date.fromisoformat(pr["asked"]) if pr.get("asked") else TODAY
        age = 0
        d = asked
        while d < TODAY:
            d += datetime.timedelta(days=1)
            age += d.weekday() < 5
        name = "%s#%s" % (pr["repo"].split("/")[-1], pr["number"])
        add(pr["url"], "review", name if len(name) <= 26 else name[:25] + "…",
            "**Review %s**: %s (from %s)" % (name, pr["title"], pr.get("author", "?")),
            min(0.9, 0.58 + 0.04 * age), 0.42,
            "review requested" + (" %d working days ago" % age if age > 1 else " yesterday" if age == 1 else " today"),
            link=pr["url"])

    # ---- What the updater has seen finished: replied to, reviewed, issue closed ----
    try:
        auto = json.load(open(AUTO))
    except Exception:
        auto = {}
    for it in items:
        a = auto.get(it["id"])
        if isinstance(a, dict) and a.get("done"):
            it["auto"] = {"date": a["done"], "why": a.get("why", "")}

    notes = []
    try:
        modules = json.load(open(os.path.join(VAULT, "system", "modules.json")))
    except Exception:
        modules = {}
    if not modules.get("slack_brief"):
        pass
    elif not brief_day:
        notes.append("no brief found")
    elif brief_day != TODAY.isoformat():
        notes.append("brief is from %s" % nice(datetime.date.fromisoformat(brief_day)))
    if modules.get("linear") and not linear_fresh:
        notes.append("Linear not synced%s, so Plan is incomplete" % (
            " since %s" % synced.strftime("%-d %b") if synced else ""))
    return items, counts, notes


def box_of(x, y):
    return (DO if y >= 0.5 else QUICK) if x >= 0.5 else (PLAN if y >= 0.5 else IGNORE)


def render(items, counts, notes, overrides):
    """The plain-callout version: what Home shows when the aios-focus plugin is off."""
    titles = {DO: ("danger", "Do now", "urgent and important"),
              PLAN: ("info", "Plan", "important, not urgent"),
              QUICK: ("warning", "Quick or hand off", "urgent, not important"),
              IGNORE: ("quote", "Ignore for now", "neither")}
    boxes = {DO: [], PLAN: [], QUICK: [], IGNORE: []}
    for it in items:
        o = overrides.get(it["id"])
        o = o if isinstance(o, dict) else {}
        if o.get("done") and not (it.get("touched") and it["touched"] > o["done"]):
            continue                      # the user marked it Done on the board
        if it.get("auto") and not o.get("undone", "") >= it["auto"]["date"]:
            continue                      # the updater saw it finished, and the user has not brought it back
        moved = "x" in o and "y" in o
        x, y = (o["x"], o["y"]) if moved else (it["x"], it["y"])
        boxes[box_of(x, y)].append(dict(it, x=x, y=y, moved=moved))
    out = ["> [!eisenhower]"]
    for n, box in enumerate((DO, PLAN, QUICK, IGNORE)):
        kind, title, sub = titles[box]
        if n:
            out.append(">")
        out.append("> > [!%s] %s · %s" % (kind, title, sub))
        rows = sorted(boxes[box], key=lambda r: -(r["x"] + r["y"]))
        for r in rows[:PER_BOX]:
            link = " [open](%s)" % r["link"] if r.get("link") else (" [[%s|open]]" % r["wiki"] if r.get("wiki") else "")
            out.append("> > - %s%s _%s%s_" % (shorten(r["text"]), link, r["why"], ", moved by you" if r["moved"] else ""))
        if len(rows) > PER_BOX:
            out.append("> > - _and %d more_" % (len(rows) - PER_BOX))
        if box == IGNORE:
            parts = ["%d %s" % (v, k) for k, v in sorted(counts.items(), key=lambda kv: -kv[1]) if v]
            if parts:
                out.append("> > - " + " · ".join(parts))
        if not rows and not (box == IGNORE and counts):
            out.append("> > - nothing")
    head = "_%s%s._" % (nice(TODAY), "".join(" · " + n for n in notes))
    return head + "\n\n" + "\n".join(out)


def settle(day, entries, overrides):
    """Lay the user's moves and dones, as they stand now, over one day's record."""
    out = []
    for it in entries:
        o = overrides.get(it["id"])
        o = o if isinstance(o, dict) else {}
        it = dict(it)
        if it.get("done") != "closed":
            it.pop("done", None)
            it.pop("done_why", None)
            done_on = o.get("done", "")
            reopened = bool(it.get("touched")) and it["touched"] > done_on
            if done_on and not reopened:
                if done_on < day:
                    continue              # finished on an earlier day: not part of this one
                if done_on == day:
                    it["done"] = "manual"
            a = it.get("auto")
            if "done" not in it and a and not o.get("undone", "") >= a["date"]:
                if a["date"] < day:
                    continue              # the updater closed it on an earlier day
                if a["date"] == day:
                    it["done"], it["done_why"] = "auto", a.get("why", "")
        if "x" in o and "y" in o:
            it["ox"], it["oy"] = o["x"], o["y"]
        elif it.get("done") != "closed":
            it.pop("ox", None), it.pop("oy", None)
        out.append(it)
    return out


def stamp_daily(day, entries):
    """Put the day's grid into its daily note, under the template's empty Focus heading."""
    path = os.path.join(VAULT, "daily", day + ".md")
    try:
        text = open(path).read()
    except OSError:
        return
    if "```aios-focus" in text:
        return
    done = sum(1 for i in entries if i.get("done"))
    block = "## Focus\n```aios-focus\n%s\n```\n_End of day: %d done, %d open._\n" % (day, done, len(entries) - done)
    new = re.sub(r"^## Focus\n-[ \t]*\n", lambda m: block, text, count=1, flags=re.M)
    if new != text:
        open(path, "w").write(new)


def keep_days(items, counts, notes, overrides):
    """One record per day in system/focus/. Today's grows through the day: everything that was on
    the board, including what has since been closed. Once the day is over it is frozen, with the
    done and open items as they stood, and the plugin can show it again."""
    os.makedirs(DAYS, exist_ok=True)
    today = TODAY.isoformat()

    def save(path, data):
        try:
            if json.load(open(path)) == data:
                return
        except Exception:
            pass
        json.dump(data, open(path + ".tmp", "w"), indent=1)
        os.replace(path + ".tmp", path)

    for path in sorted(glob.glob(os.path.join(DAYS, "*.json"))):
        day = os.path.basename(path)[:-5]
        if day >= today:
            continue
        try:
            rec = json.load(open(path))
        except Exception:
            continue
        if rec.get("final"):
            continue
        rec["items"] = settle(day, rec.get("items", []), overrides)
        rec["final"] = True
        save(path, rec)
        stamp_daily(day, rec["items"])

    path = os.path.join(DAYS, today + ".json")
    try:
        before = {i["id"]: i for i in json.load(open(path)).get("items", [])}
    except Exception:
        before = {}
    now = {i["id"]: dict(i) for i in items}
    # Something on the board earlier today and gone now was finished elsewhere, but only count it
    # when that can be checked; an item that merely dropped out of the data is left out.
    tasks = {t["slug"]: t for t in read_tasks()}
    issues, synced, _ = read_issues()
    fresh = bool(synced) and (NOW - synced).total_seconds() < 26 * 3600
    open_keys = set(i["identifier"] for i in issues)
    for id_, it in before.items():
        if id_ in now:
            continue
        if it.get("done") == "closed":
            now[id_] = it
        elif it.get("kind") == "branch":
            t = tasks.get(id_, {})
            if t.get("status") == "done" or t.get("done") == "true":
                now[id_] = dict(it, done="closed")
        elif it.get("kind") == "issue":
            if fresh and id_ not in open_keys:
                now[id_] = dict(it, done="closed")
    save(path, {"date": today, "final": False, "notes": notes, "counts": counts,
                "items": settle(today, list(now.values()), overrides)})


def main(argv):
    items, counts, notes = build()
    overrides = read_overrides()
    body = render(items, counts, notes, overrides)
    if "--print" in argv:
        print(body)
        return 0
    keep_days(items, counts, notes, overrides)
    # The data behind the pins, for the aios-focus plugin. Positions here are the calculated ones;
    # the plugin lays the user's moves (system/focus-overrides.json) on top.
    data = {"date": TODAY.isoformat(), "notes": notes, "counts": counts, "items": items}
    try:
        old_data = json.load(open(DATA))
        old_data.pop("generated", None)
    except Exception:
        old_data = None
    if old_data != data:
        json.dump(dict(data, generated=NOW.strftime("%F %H:%M")), open(DATA + ".tmp", "w"), indent=1)
        os.replace(DATA + ".tmp", DATA)
    try:
        old = open(NOTE).read()
    except OSError:
        old = ""
    old_body = old.split("## Focus\n", 1)[1].strip() if "## Focus\n" in old else None
    if old_body != body:
        created = (re.search(r"^created: (.*)$", old, re.M) or [None, TODAY.isoformat()])[1]
        open(NOTE, "w").write(
            "---\ntitle: Focus\ncreated: %s\nupdated: %s\ntype: system\ntags: [system]\n---\n\n# Focus\n\n"
            "Written by `system/bin/focus.py`; the rules are at the top of that file. Home embeds the section below. "
            "With the aios-focus plugin on, it is drawn as a grid of pins you can hover and drag; "
            "your moves are kept in `system/focus-overrides.json`. Don't edit this note: change the brief, "
            "Linear or the task notes it reads, or drag a pin.\n\n## Focus\n%s\n"
            % (created, TODAY.isoformat(), body))
    if "--quiet" not in argv:
        print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
