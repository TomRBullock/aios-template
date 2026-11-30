#!/usr/bin/env python3
"""What earlier morning briefs already said, so today's can age items out by itself.

The user does not tick the brief, so nothing may depend on ticks. This reads the `## Brief`
section of the last 30 daily notes and prints, for the morning-brief skill:

  DONE     permalinks the user ticked, or marked Done on the focus grid. Never surface these again.
  CARRIED  action items (ToRush, ToReply, Promised, Parked) still open in the latest
           earlier brief, with the day each first appeared and its age in working days.
           The skill's step 4 turns the age into carry, park or drop.

Items are matched by Slack permalink with the query string removed, so the same message
reached through a thread link or a channel link counts once.

  brief-history.py [YYYY-MM-DD]     history as seen from that day (default today)
"""
import datetime, glob, json, os, re, sys

VAULT = os.path.join(os.path.expanduser("~"), "aios")
SECTIONS = {"danger": "ToRush", "warning": "ToReply", "todo": "Promised", "abstract": "ToRead", "quote": "Parked"}
ACTION = ("ToRush", "ToReply", "Promised", "Parked")


def key_of(text):
    m = re.search(r"\((https://[^)\s]+)\)", text)
    if m:
        return m.group(1).split("?")[0]
    return re.sub(r"\W+", " ", text).strip().lower()[:60]


def items(path):
    text = open(path).read()
    m = re.search(r"^## Brief\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    section = None
    for line in (m.group(1).splitlines() if m else []):
        s = re.match(r"> \[!(\w+)\]", line)
        if s:
            section = SECTIONS.get(s.group(1))
            continue
        it = re.match(r"> - (?:\[( |x|X)\] )?(.*)", line)
        if it and section and it.group(2).strip() != "nothing":
            yield section, (it.group(1) or " ") != " ", it.group(2).strip()


def working_days(a, b):
    n = 0
    while a < b:
        a += datetime.timedelta(days=1)
        n += a.weekday() < 5
    return n


def main(argv):
    today = datetime.date.fromisoformat(argv[0]) if argv else datetime.date.today()
    notes = sorted(p for p in glob.glob(os.path.join(VAULT, "daily", "*.md"))
                   if os.path.basename(p)[:-3] < today.isoformat())[-30:]
    first, done, latest = {}, {}, []
    for path in notes:
        day = os.path.basename(path)[:-3]
        todays = []
        for section, ticked, text in items(path):
            k = key_of(text)
            if section in ACTION:
                first.setdefault(k, day)
            if ticked:
                done[k] = day
            todays.append((section, ticked, text, k))
        if todays:
            latest = todays
    # Items the user marked Done on the focus grid count as ticked: their ids are the same permalinks.
    try:
        for k, o in json.load(open(os.path.join(VAULT, "system", "focus-overrides.json"))).items():
            if isinstance(o, dict) and o.get("done") and k.startswith("https://"):
                done.setdefault(k, o["done"])
    except Exception:
        pass
    # So do items the updater saw finished (replied to, issue closed), unless the user brought them back.
    try:
        vetoes = json.load(open(os.path.join(VAULT, "system", "focus-overrides.json")))
    except Exception:
        vetoes = {}
    try:
        for k, a in json.load(open(os.path.join(VAULT, "system", "focus-auto.json"))).items():
            v = vetoes.get(k) if isinstance(vetoes.get(k), dict) else {}
            if isinstance(a, dict) and a.get("done") and k.startswith("https://") and not v.get("undone", "") >= a["done"]:
                done.setdefault(k, a["done"])
    except Exception:
        pass
    print("# Brief history as of %s" % today.isoformat())
    print("\n## DONE (ticked, or marked Done on the focus grid; never surface again)")
    for k, day in sorted(done.items(), key=lambda kv: kv[1], reverse=True):
        if k.startswith("https://"):
            print("- %s  (ticked %s)" % (k, day))
    print("\n## CARRIED (open in the last brief; age is working days since first seen)")
    rows = 0
    for section, ticked, text, k in latest:
        if section not in ACTION or ticked or k in done:
            continue
        seen = first.get(k, today.isoformat())
        age = working_days(datetime.date.fromisoformat(seen), today)
        print("- age %d | first seen %s | was in %s | %s" % (age, seen, section, text))
        rows += 1
    if not rows:
        print("- none")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
