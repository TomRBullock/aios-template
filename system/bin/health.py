#!/usr/bin/env python3
"""Say out loud when a background part of aios has stopped working.

Everything in the vault runs unattended, so a failure is silent unless something
reports it. This checks the three jobs that can die quietly and writes the result to
system/health.md, which Home embeds at the top. When something is wrong it also
raises one macOS notification per day.

  Linear   system/linear/.last-sync is written only by a successful sync
  Brief    today's daily note has a real ## Brief (weekdays, after 10:00)
  Standup  the stand-up dates were read from the calendar in the last two working days
  Updater  the 30-minute updater completed a run in the last two hours (working hours)
  Agents   finished sessions are being read into the agent suite (system/decisions)
  Sign-in  Claude's own warning, in the brief's log, that the sign-in is about to lapse
  Backup   the last commit is recent and has been pushed

  health.py [--quiet] [--no-notify]

Run by both session hooks in the background and by the morning brief; safe by hand.
"""
import datetime, os, re, subprocess, sys

VAULT = os.path.join(os.path.expanduser("~"), "aios")
NOTE = os.path.join(VAULT, "system", "health.md")
NOTIFIED = os.path.join(VAULT, "system", "logs", ".health-notified")
LINEAR_MAX_HOURS = 26     # sync runs at every session start and before the brief
BACKUP_MAX_DAYS = 3       # the snapshot job commits every working morning
NOW = datetime.datetime.now()


def module_on(name):
    """Modules are switched on in system/modules.json once they are set up; an off one is never checked."""
    try:
        import json
        return bool(json.load(open(os.path.join(VAULT, "system", "modules.json"))).get(name))
    except Exception:
        return False


def working_days_since(then):
    d, n = then.date(), 0
    while d < NOW.date():
        d += datetime.timedelta(days=1)
        n += d.weekday() < 5
    return n


def git(*args):
    try:
        out = subprocess.run(["git", "-C", VAULT] + list(args), capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def linear():
    stamp = os.path.join(VAULT, "system", "linear", ".last-sync")
    if not os.path.exists(stamp):
        return None, "Linear has never synced."
    last = datetime.datetime.fromtimestamp(os.path.getmtime(stamp))
    if (NOW - last).total_seconds() < LINEAR_MAX_HOURS * 3600 or working_days_since(last) == 0:
        return "Linear synced %s" % last.strftime("%a %H:%M"), None
    why = ""
    logs = sorted(f for f in os.listdir(os.path.join(VAULT, "system", "logs", "linear")) if f.endswith(".log")) \
        if os.path.isdir(os.path.join(VAULT, "system", "logs", "linear")) else []
    if logs:
        errors = [l for l in open(os.path.join(VAULT, "system", "logs", "linear", logs[-1]), errors="replace")
                  if "ERROR" in l]
        if errors and ("401" in errors[-1] or "linear.py auth" in errors[-1]):
            why = " The Linear sign-in is missing or has ended. Run `system/bin/linear.py auth` and approve " \
                  "it in the browser."
        elif errors:
            why = " Last error: " + re.sub(r"\s+", " ", errors[-1].split("ERROR", 1)[1])[:140].strip() + "."
    return None, "**Linear sync has not worked since %s.** Task states and the queue below are stale.%s" % (
        last.strftime("%-d %b"), why)


def brief():
    if NOW.weekday() >= 5 or NOW.hour < 10:
        return None, None
    try:
        text = open(os.path.join(VAULT, "daily", NOW.strftime("%F") + ".md")).read()
    except OSError:
        text = ""
    if "## Brief" in text and "Slack not reachable" not in text:
        m = re.search(r"Generated (\d\d:\d\d)", text)
        return "brief written" + (" " + m.group(1) if m else ""), None
    return None, "**No morning brief today.** Slack was not reachable or the job did not run. " \
                 "Run `system/bin/morning-brief.sh --force`; the log is in `system/logs/morning-brief/`."


def signin():
    """The unattended jobs run as the user's Claude sign-in. Claude warns in their output before it lapses."""
    logs = os.path.join(VAULT, "system", "logs", "morning-brief")
    try:
        names = sorted(f for f in os.listdir(logs) if re.match(r"\d{4}-\d\d-\d\d\.log$", f))
        text = open(os.path.join(logs, names[-1]), errors="replace").read() if names else ""
    except OSError:
        return None, None
    m = re.search(r"this sign-in ends between (\d{4}-\d\d-\d\d) and (\d{4}-\d\d-\d\d)", text)
    if not m:
        return None, None
    first = datetime.date.fromisoformat(m.group(1))
    return None, "**The Claude sign-in the morning brief runs on ends %s at the earliest.** After that the brief, " \
                 "the calendar and the session summaries stop. Run `claude auth login`, or `claude setup-token` " \
                 "for a sign-in meant for unattended jobs." % first.strftime("%a %-d %b")


def standup():
    """The stand-up note follows the stand-up dates on the calendar; say so when they stop being read."""
    try:
        import json
        checked = datetime.datetime.fromisoformat(
            json.load(open(os.path.join(VAULT, "system", "standup", "days.json")))["checked"])
    except Exception:
        return None, None
    if working_days_since(checked) >= 2:
        return None, "**Stand-up dates have not been read from Google Calendar since %s**, so the Standup note is " \
                     "guessing the days. Check the calendar connector in claude.ai; the log is " \
                     "`system/logs/standup.log`." % checked.strftime("%-d %b")
    return None, None


def updater():
    """The 30-minute updater ticks things off by itself; say so when it has stopped succeeding."""
    if NOW.weekday() >= 5 or not 10 <= NOW.hour < 19:
        return None, None
    stamp = os.path.join(VAULT, "system", "logs", ".updater-ok")
    if not os.path.exists(stamp):
        return None, None
    last = datetime.datetime.fromtimestamp(os.path.getmtime(stamp))
    if (NOW - last).total_seconds() > 2 * 3600 and (last.date() == NOW.date() or NOW.hour >= 11):
        return None, "**The automatic updater has not completed a run since %s**, so replies, reviews and closed " \
                     "issues are not being ticked off. See `system/logs/updater.log`; run " \
                     "`system/bin/updater.py --force` to try now." % last.strftime("%a %H:%M")
    return None, None


def decisions():
    """Sessions are read for how the user decides as they end, and each morning for any that were missed."""
    try:
        out = subprocess.run(["/usr/bin/python3", os.path.join(VAULT, "system", "bin", "decisions.py"), "health"],
                             capture_output=True, text=True, timeout=120).stdout.strip()
        m = re.match(r"unread (\d+) (\S+)", out)
        oldest = datetime.datetime.fromisoformat(m.group(2)) if m else None
    except Exception:
        return None, None
    r = re.search(r"regrouped (\d{4}-\d\d-\d\d)", out)
    if r and working_days_since(datetime.datetime.fromisoformat(r.group(1))) >= 3:
        return None, "**The agent suite's beliefs have not been regrouped since %s**, so contested ones are not " \
                     "being narrowed and no new ones form. See `system/logs/decisions.log`; run " \
                     "`system/bin/decisions.py regroup` to try now." % datetime.date.fromisoformat(r.group(1)).strftime("%-d %b")
    if oldest and working_days_since(oldest) >= 2:
        return None, "**%s finished sessions have not been read into the agent suite, the oldest from %s.** The " \
                     "end-of-session reader and the morning catch-up are both failing. See " \
                     "`system/logs/decisions.log`; run `system/bin/decisions.py extract --days 7` to try now." % (
                         m.group(1), oldest.strftime("%a %-d %b"))
    return None, None


def backup():
    last = git("log", "-1", "--format=%ct")
    if not last:
        return None, None
    last = datetime.datetime.fromtimestamp(int(last))
    ahead = git("rev-list", "--count", "@{u}..HEAD")
    if (NOW - last).days >= BACKUP_MAX_DAYS and working_days_since(last) >= 2:
        return None, "**The vault has not been committed since %s.** The daily snapshot is not running: " \
                     "see `system/logs/vault-commit.log`." % last.strftime("%-d %b")
    if ahead.isdigit() and int(ahead) > 3:
        return None, "**%s commits are not pushed.** The daily snapshot commits but cannot push: " \
                     "see `system/logs/vault-commit.log`." % ahead
    return "backed up %s" % last.strftime("%a"), None


def main(argv):
    ok, bad = [], []
    gate = {linear: "linear", brief: "slack_brief", signin: "slack_brief", standup: "standup", updater: "updater",
            decisions: "agent_suite", backup: "backup"}
    for check in (linear, brief, signin, standup, updater, decisions, backup):
        if not module_on(gate[check]):
            continue
        good, problem = check()
        if good:
            ok.append(good)
        if problem:
            bad.append(problem)
    if bad:
        body = "\n\n".join("> [!failure] %s" % b for b in bad)
    else:
        body = "_All background jobs running: %s._" % ", ".join(ok) if ok else "_All background jobs running._"
    # Only the day goes in the note, so it changes when the state does, not on every session.
    created = "2026-11-24"
    try:
        old = open(NOTE).read()
    except OSError:
        old = ""
    old_body = old.split("## Status\n", 1)[1].strip() if "## Status\n" in old else None
    if not bad:
        body = re.sub(r" \d\d:\d\d", "", body)
    if old_body != body:
        open(NOTE, "w").write(
            "---\ntitle: Health\ncreated: %s\nupdated: %s\ntype: system\ntags: [system]\n---\n\n# Health\n\n"
            "Written by `system/bin/health.py`. Home embeds the section below.\n\n## Status\n%s\n"
            % (created, NOW.strftime("%F"), body))
    if bad and "--no-notify" not in argv:
        today = NOW.strftime("%F")
        try:
            seen = open(NOTIFIED).read().strip()
        except OSError:
            seen = ""
        if seen != today:
            msg = re.sub(r"[*`\"\\]", "", bad[0]).split(". ")[0][:120]
            subprocess.run(["osascript", "-e", 'display notification "%s" with title "aios needs attention"' % msg],
                           capture_output=True, timeout=10)
            open(NOTIFIED, "w").write(today)
    if "--quiet" not in argv:
        print(re.sub(r"> \[!failure\] ", "PROBLEM: ", body))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
