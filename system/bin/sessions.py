#!/usr/bin/env python3
"""Index of Claude Code sessions, so any of them can be found and resumed.

Reads the transcripts under ~/.claude/projects directly, so it catches every
session, including ones whose SessionEnd hook never fired (terminal closed,
machine slept). Headless runs (claude -p, the summariser, the morning brief),
subagents and temp sandboxes are left out.

  sessions.py index [--days N] [--quiet]   refresh one note per session in tasks/sessions/
  sessions.py list [query] [--days N]      print matching sessions with resume commands
  sessions.py resume <id-prefix|query>     cd into the session's folder and resume it
  sessions.py done <id-prefix|query>       tick a session off (or tick `done` in Obsidian)
  sessions.py reopen <id-prefix|query>     untick it

Each note has a `done` checkbox, but nobody has to tick it: a session idle for
AUTO_CLOSE_DAYS is closed here (`closed: auto`) and reopens by itself when it is
resumed. system/bases/sessions.base lists the open ones, newest activity first.

Run by both session hooks in the background; safe to run by hand any time.
"""
import json, os, re, sys, time, glob, datetime

HOME = os.path.expanduser("~")
VAULT = os.path.join(HOME, "aios")
PROJECTS = os.path.join(HOME, ".claude", "projects")
SESSION_DIR = os.path.join(VAULT, "tasks", "sessions")
CACHE = os.path.join(VAULT, "system", "logs", ".sessions-cache.json")
DEFAULT_DAYS = 14
AUTO_CLOSE_DAYS = 3
# Session titles come straight from the transcript. HR, AML and responsible-gambling
# topics are never summarised in the vault, so a title that names one is replaced.
SENSITIVE = re.compile(
    r"performance review|stop[ ,/-]+start[ ,/-]+continue|appraisal|probation|disciplinar|grievance"
    r"|salary|pay (rise|review|band)|\bPIP\b|hibob|sick(ness)? (leave|note)|\bvisa\b|redundan"
    r"|\bAML\b|money laundering|self[- ]exclu|responsible gambling|safer gambling|\bSAR\b", re.I)
PRIVATE_TITLE = "Private session"

NOISE = ("<command-name>", "<command-message>", "<local-command", "<system-reminder>",
         "Caveat:", "[Request interrupted", "<bash-input>", "<bash-stdout>", "<task-notification>")
# Headless runs from before transcripts recorded an entrypoint.
HEADLESS = ("Summarise this transcript as JSON", "Run the morning-brief skill now, unattended")
CACHE_VERSION = 2


def clean(text, limit=90):
    text = " ".join(str(text).split())
    text = re.sub(r"\S+@\S+\.\w+", "<email>", text)            # no addresses in the vault
    text = re.sub(r"[A-Za-z0-9_\-]{32,}", "<redacted>", text)   # tokens, keys, long hashes
    text = text.replace("|", "/").replace("`", "'")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def prompt_text(msg):
    c = (msg or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    return ""


def parse(path):
    """One record per interactive session, or None to skip it."""
    rec = {"id": os.path.basename(path)[:-6], "path": path, "cwd": None, "branch": None,
           "entry": None, "custom": None, "ai": None, "first": None, "last": None,
           "prompts": 0, "start": None, "end": None}
    with open(path, errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            t = e.get("type")
            if t in ("user", "assistant") and e.get("timestamp"):
                rec["end"] = e["timestamp"]
            if e.get("isSidechain"):
                return None
            if t == "custom-title":
                rec["custom"] = e.get("customTitle") or rec["custom"]
            elif t == "ai-title":
                rec["ai"] = e.get("aiTitle") or rec["ai"]
            elif t == "user":
                rec["cwd"] = rec["cwd"] or e.get("cwd")
                rec["entry"] = rec["entry"] or e.get("entrypoint")
                rec["start"] = rec["start"] or e.get("timestamp")
                if e.get("gitBranch") and e.get("gitBranch") != "HEAD":
                    rec["branch"] = e["gitBranch"]
                if e.get("isMeta"):
                    continue
                txt = prompt_text(e.get("message")).strip()
                if not txt or txt.startswith(NOISE):
                    continue
                rec["prompts"] += 1
                rec["first"] = rec["first"] or txt
                rec["last"] = txt
    if rec["entry"] == "sdk-cli" or not rec["cwd"] or rec["prompts"] == 0:
        return None
    if rec["first"].startswith(HEADLESS):
        return None
    if rec["cwd"].startswith(("/private/", "/var/", "/tmp/")):
        return None
    rec.pop("last")
    return rec


def last_active(rec):
    return iso_ts(rec.get("end"))


def load_cache():
    try:
        return json.load(open(CACHE))
    except Exception:
        return {}


def scan(days):
    cutoff = time.time() - days * 86400
    cache, fresh = load_cache(), {}
    out = []
    for path in glob.glob(os.path.join(PROJECTS, "*", "*.jsonl")):
        if os.path.basename(path).startswith("agent-"):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        if st.st_mtime < cutoff:
            continue
        key = "%d:%d:%d" % (CACHE_VERSION, st.st_mtime, st.st_size)
        hit = cache.get(path)
        if hit and hit.get("key") == key:
            rec = hit.get("rec")
        else:
            try:
                rec = parse(path)
            except OSError:
                continue
        fresh[path] = {"key": key, "rec": rec}
        if rec:
            # The file's mtime moves when the app rewrites metadata; the last message is when work happened.
            rec["mtime"] = last_active(rec) or st.st_mtime
            if rec["mtime"] >= cutoff:
                out.append(rec)
    try:
        tmp = CACHE + ".tmp"
        json.dump(fresh, open(tmp, "w"))
        os.replace(tmp, CACHE)
    except OSError:
        pass
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out


def task_links():
    """Map 8-char session prefix -> task slug, from the summariser's log lines."""
    links = {}
    for note in glob.glob(os.path.join(VAULT, "tasks", "*.md")):
        slug = os.path.basename(note)[:-3]
        try:
            for m in re.finditer(r"\(([0-9a-f]{8})(?:-[0-9a-f-]+)?\)\s*$", open(note).read(), re.M):
                links[m.group(1)] = slug
        except OSError:
            pass
    return links


def title_of(r):
    raw = r.get("custom") or r.get("ai") or r.get("first") or "untitled"
    return PRIVATE_TITLE if SENSITIVE.search(str(raw)) else clean(raw)


def where_of(r):
    cwd = r["cwd"]
    short = cwd.replace(HOME, "~", 1)
    name = os.path.basename(cwd.rstrip("/")) or short
    return name + (" / " + r["branch"] if r.get("branch") else ""), short


def resume_cmd(r):
    short = r["cwd"].replace(HOME, "~", 1)
    return "cd %s && claude -r %s" % (short if " " not in short else '"%s"' % r["cwd"], r["id"])


def when(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M")


def iso_ts(stamp):
    try:
        return datetime.datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def local(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%dT%H:%M")


def read_props(path):
    try:
        text = open(path).read()
    except OSError:
        return {}
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    props = {}
    for line in (m.group(1).splitlines() if m else []):
        k, _, v = line.partition(": ")
        props[k.strip()] = v.strip()
    return props


def existing_notes():
    """session id -> note path, for every session note already in the vault."""
    out = {}
    for path in glob.glob(os.path.join(SESSION_DIR, "*.md")):
        sid = read_props(path).get("session_id")
        if sid:
            out[sid] = path
    return out


def write_note(r, path, links):
    """Create or refresh one session note. Keeps the user's tick; a finished session that sees new work reopens."""
    old = read_props(path) if os.path.exists(path) else {}
    done = old.get("done") == "true"
    done_at = old.get("done_at", "").strip('"')
    last = local(r["mtime"])
    if done and not done_at:
        done_at = local(time.time())      # first time we see the tick
    if done and done_at and last > done_at:
        done, done_at = False, ""         # resumed after it was closed
    auto = done and old.get("closed") == "auto"
    if not done and r["mtime"] < time.time() - AUTO_CLOSE_DAYS * 86400:
        done, done_at, auto = True, local(time.time()), True   # idle: close it, nobody has to tick
    started = local(iso_ts(r.get("start")) or r["mtime"])
    where, folder = where_of(r)
    slug = links.get(r["id"][:8])
    title = title_of(r)
    props = [
        ("title", json.dumps(title)),
        ("type", "session"),
        ("done", "true" if done else "false"),
    ] + ([("done_at", done_at)] if done else []) + ([("closed", "auto")] if auto else []) + [
        ("started", started),
        ("last_active", last),
        ("where", json.dumps(clean(where, 80))),
        ("folder", json.dumps(folder)),
        ("session_id", r["id"]),
        ("resume", json.dumps(resume_cmd(r))),
    ] + ([("task", json.dumps("[[%s]]" % slug))] if slug else []) + [("tags", "[session]")]
    body = "---\n%s\n---\n\n# %s\n\nCloses by itself after %d idle days and reopens if you resume it. Tick `done` to close it sooner.\n\n```sh\n%s\n```\n" % (
        "\n".join("%s: %s" % kv for kv in props), title, AUTO_CLOSE_DAYS, resume_cmd(r))
    try:
        if open(path).read() == body:
            return False
    except OSError:
        pass
    tmp = path + ".tmp"
    open(tmp, "w").write(body)
    os.replace(tmp, path)
    return True


def close_idle(skip):
    """Close open notes whose transcript is too old to be scanned any more (or is gone)."""
    cutoff = local(time.time() - AUTO_CLOSE_DAYS * 86400)
    n = 0
    for path in glob.glob(os.path.join(SESSION_DIR, "*.md")):
        if path in skip:
            continue
        p = read_props(path)
        if p.get("done") != "false" or not p.get("last_active") or p["last_active"] >= cutoff:
            continue
        text = open(path).read()
        text = re.sub(r"^done: .*$", "done: true\ndone_at: %s\nclosed: auto" % local(time.time()),
                      text, count=1, flags=re.M)
        if SENSITIVE.search(p.get("title", "")):
            text = re.sub(r"^title: .*$", "title: %s" % json.dumps(PRIVATE_TITLE), text, count=1, flags=re.M)
            text = re.sub(r"^# .*$", "# " + PRIVATE_TITLE, text, count=1, flags=re.M)
        open(path, "w").write(text)
        n += 1
    return n


def index(days, quiet):
    """One note per session under tasks/sessions/. Idle ones close themselves after AUTO_CLOSE_DAYS."""
    os.makedirs(SESSION_DIR, exist_ok=True)
    notes, links, changed, seen = existing_notes(), task_links(), 0, set()
    for r in scan(days):
        path = notes.get(r["id"]) or os.path.join(
            SESSION_DIR, "%s-%s.md" % (local(iso_ts(r.get("start")) or r["mtime"])[:10], r["id"][:8]))
        seen.add(path)
        changed += write_note(r, path, links)
    changed += close_idle(seen)
    if not quiet:
        print("%d session notes updated in %s" % (changed, SESSION_DIR.replace(HOME, "~", 1)))


def set_done(query, value):
    recs = matches(scan(90), query)
    notes = existing_notes()
    recs = [r for r in recs if r["id"] in notes]
    if len(recs) != 1:
        print("%d sessions match '%s'; give more of the id" % (len(recs), query))
        for r in recs[:15]:
            print("  %s  %s  %s" % (r["id"][:8], when(r["mtime"]), title_of(r)))
        return 1
    path = notes[recs[0]["id"]]
    text = open(path).read()
    text = re.sub(r"^done: .*$", "done: %s" % ("true" if value else "false"), text, count=1, flags=re.M)
    text = re.sub(r"^(done_at|closed): .*\n", "", text, flags=re.M)
    if value:
        text = text.replace("\nstarted: ", "\ndone_at: %s\nstarted: " % local(time.time()), 1)
    open(path, "w").write(text)
    print("%s %s" % ("done:" if value else "reopened:", title_of(recs[0])))
    return 0


def matches(recs, query):
    if not query:
        return recs
    q = query.lower()
    by_id = [r for r in recs if r["id"].startswith(q)]
    if by_id:
        return by_id
    words = q.split()
    def hay(r):
        return " ".join(filter(None, [r["id"], r["cwd"], r.get("branch"), r.get("custom"), r.get("ai"), r.get("first")])).lower()
    return [r for r in recs if all(w in hay(r) for w in words)]


def list_(query, days):
    recs = matches(scan(days), query)
    if not recs:
        print("no sessions match" + (" '%s'" % query if query else ""))
        return 1
    for r in recs[:40]:
        where, _ = where_of(r)
        print("%s  %s  %s\n    %s" % (when(r["mtime"]), clean(where, 50), title_of(r), resume_cmd(r)))
    return 0


def resume(query, days):
    recs = matches(scan(max(days, 90)), query)
    if not recs:
        print("no session matches '%s'" % query)
        return 1
    if len(recs) > 1 and not recs[0]["id"].startswith(query.lower()):
        print("%d sessions match, newest first. Resume one by id:" % len(recs))
        for r in recs[:15]:
            print("  %s  %s  %s" % (r["id"][:8], when(r["mtime"]), title_of(r)))
        return 1
    r = recs[0]
    if not os.path.isdir(r["cwd"]):
        print("folder is gone: %s" % r["cwd"])
        return 1
    os.chdir(r["cwd"])
    os.execvp("claude", ["claude", "--resume", r["id"]])


def main(argv):
    days, quiet, rest = DEFAULT_DAYS, False, []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--days":
            days = int(argv[i + 1]); i += 2; continue
        if a == "--quiet":
            quiet = True
        else:
            rest.append(a)
        i += 1
    cmd = rest[0] if rest else "list"
    query = " ".join(rest[1:])
    if cmd == "index":
        index(days, quiet)
        return 0
    if cmd == "list":
        return list_(query, days)
    if cmd in ("done", "reopen") and query:
        return set_done(query, cmd == "done")
    if cmd == "resume" and query:
        return resume(query, days)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
