#!/usr/bin/env python3
"""aios Linear connector. Linear is the source of truth for tracked work.

Usage (run from anywhere):
  linear.py auth                        sign in to Linear in the browser (once)
  linear.py check                       verify the sign-in and print who you are
  linear.py detect <slug>               print the Linear key a task note resolves to (KEY | none | unlinked | personal)
  linear.py link <slug> <KEY|none>      pin a task note to an issue, or opt it out
  linear.py new <slug> <TEAM> <title> [description]
                                        create an issue assigned to me (Todo) and link the task note to it
  linear.py pull <slug>                 refresh one task note from its issue
  linear.py sync [--quiet] [--force]    refresh every linked task note, auto-link new ones, rebuild the queue note
  linear.py session <slug> <sid> <summary> <next> <status>
                                        post or update this session's standup comment on the issue
                                        (moves the issue to In Progress when it has not started), then pull

Linear is reached through its MCP server (system/linear/config.json, "mcp") with an
OAuth sign-in of this script's own; no personal API key is needed. Sign in once with
  linear.py auth
which opens the browser for approval. The tokens live in the macOS keychain item named
in config.json (keychain_service) and renew themselves; if the sign-in is ever revoked,
run `linear.py auth` again. Nothing in this file or in the vault ever contains a token.
"""
import base64
import fcntl
import getpass
import hashlib
import http.server
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

VAULT = os.environ.get("AIOS_VAULT") or os.path.expanduser("~/aios")
CFG_PATH = os.path.join(VAULT, "system", "linear", "config.json")
TEAMS_PATH = os.path.join(VAULT, "system", "linear", "teams.json")
COMMENTS_PATH = os.path.join(VAULT, "system", "linear", "comments.tsv")
LAST_SYNC = os.path.join(VAULT, "system", "linear", ".last-sync")
LOG_DIR = os.path.join(VAULT, "system", "logs", "linear")

CFG = json.load(open(CFG_PATH))
NOW = datetime.now()

MCP_URL = CFG.get("mcp", "https://mcp.linear.app/mcp")
SERVICE = CFG["keychain_service"]
LOCK = os.path.expanduser("~/Library/Caches/aios-linear.lock")   # outside the vault
UA = "aios-linear/2"
NO_SIGNIN = "not signed in to Linear. Run `system/bin/linear.py auth` and approve in the browser."
ISSUE_FIELDS = ["id", "uuid", "title", "url", "priority", "gitBranchName", "updatedAt", "dueDate",
                "status", "statusType", "team", "teamId", "project", "cycleId", "assigneeId"]
DONE_TYPES = ("completed", "canceled", "duplicate")

STATE_ORDER = ["started", "unstarted", "triage", "backlog"]


# ---------- small helpers ----------

def log(msg):
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(os.path.join(LOG_DIR, NOW.strftime("%Y-%m-%d") + ".log"), "a") as f:
        f.write(f"{NOW:%F %H:%M}  {msg}\n")


def die(msg, code=1):
    log("ERROR " + msg)
    print(msg, file=sys.stderr)
    sys.exit(code)


class LinearError(Exception):
    """Linear answered, but with an error (unknown issue, refused write, bad token request)."""
    code = 0


# ---------- sign-in: OAuth tokens in the keychain ----------

def creds_load():
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-w"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return json.loads(out.stdout.strip())
    except Exception:
        pass
    return None


def creds_save(c):
    r = subprocess.run(["security", "add-generic-password", "-a", os.environ.get("USER") or getpass.getuser(),
                        "-s", SERVICE, "-w", json.dumps(c, separators=(",", ":")), "-U"],
                       capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        die("could not store the Linear sign-in in the keychain: " + r.stderr.strip()[:200])


def _post(url, body, form=False):
    data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded" if form else "application/json",
        "Accept": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        err = LinearError(f"HTTP {e.code} from {url}: {e.read()[:200]!r}")
        err.code = e.code
        raise err


def _stamp(c, tok):
    c["access_token"] = tok["access_token"]
    if tok.get("refresh_token"):
        c["refresh_token"] = tok["refresh_token"]
    c["expires_at"] = int(time.time()) + int(tok.get("expires_in") or 3600)
    return c


def access_token(stale=None):
    """The current access token, renewed when it is about to expire or Linear refused it (`stale`).
    Renewal is serialised across processes: the hooks can run several of these at once and a
    refresh token may only be used once."""
    def good(c):
        return c["access_token"] != stale and c.get("expires_at", 0) - 120 > time.time()
    c = creds_load()
    if not c or not c.get("access_token"):
        die(NO_SIGNIN, 3)
    if good(c):
        return c["access_token"]
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        c = creds_load() or c            # another run may have renewed it while we waited
        if good(c):
            return c["access_token"]
        if not c.get("refresh_token"):
            die(NO_SIGNIN, 3)
        try:
            tok = _post(c["token_endpoint"], {"grant_type": "refresh_token", "refresh_token": c["refresh_token"],
                                              "client_id": c["client_id"], "resource": MCP_URL}, form=True)
        except LinearError as e:
            if e.code in (400, 401, 403):
                die("the Linear sign-in has ended and could not be renewed. Run `system/bin/linear.py auth`.", 3)
            die(f"Linear sign-in renewal failed: {e}")
        except Exception as e:
            die(f"Linear request failed: {e}")
        creds_save(_stamp(c, tok))
        return c["access_token"]


def cmd_auth():
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(MCP_URL))
    with urllib.request.urlopen(urllib.request.Request(
            origin + "/.well-known/oauth-authorization-server", headers={"User-Agent": UA}), timeout=20) as r:
        meta = json.load(r)
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            got.update({k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"aios is signed in to Linear. You can close this tab.\n" if "code" in got
                             else b"Linear did not approve the sign-in. See the terminal.\n")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{srv.server_address[1]}/callback"
    reg = _post(meta["registration_endpoint"], {
        "client_name": "aios Linear sync", "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none"})
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = meta["authorization_endpoint"] + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": reg["client_id"], "redirect_uri": redirect, "scope": "read write",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP_URL})
    print("Approve the sign-in in the browser (5 minutes). If it did not open, visit:\n" + url, flush=True)
    subprocess.run(["open", url], capture_output=True)
    deadline = time.time() + 300
    srv.timeout = 5
    while not got and time.time() < deadline:
        srv.handle_request()
    srv.server_close()
    if not got:
        die("no approval within 5 minutes; run `system/bin/linear.py auth` again")
    if got.get("state") != state or "code" not in got:
        die("Linear did not approve the sign-in: " + str(got.get("error_description") or got.get("error") or "bad reply"))
    tok = _post(meta["token_endpoint"], {"grant_type": "authorization_code", "code": got["code"],
                                         "redirect_uri": redirect, "client_id": reg["client_id"],
                                         "code_verifier": verifier, "resource": MCP_URL}, form=True)
    creds_save(_stamp({"client_id": reg["client_id"], "token_endpoint": meta["token_endpoint"]}, tok))
    log("auth: signed in")
    cmd_check()


# ---------- the MCP server ----------

_session = {}


def _rpc(token, method, params=None, notify=False):
    msg = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if not notify:
        _session["n"] = _session.get("n", 0) + 1
        msg["id"] = _session["n"]
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": "Bearer " + token, "User-Agent": UA}
    if _session.get("sid"):
        headers["Mcp-Session-Id"] = _session["sid"]
    if _session.get("proto"):
        headers["MCP-Protocol-Version"] = _session["proto"]
    req = urllib.request.Request(MCP_URL, data=json.dumps(msg).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        if r.headers.get("Mcp-Session-Id"):
            _session["sid"] = r.headers["Mcp-Session-Id"]
        if notify:
            return None
        raw = r.read().decode("utf-8", "replace")
        stream = "text/event-stream" in (r.headers.get("Content-Type") or "")
    replies = []
    if stream:
        for block in re.split(r"\r?\n\r?\n", raw):
            data = "\n".join(l[5:].lstrip() for l in block.splitlines() if l.startswith("data:"))
            try:
                replies.append(json.loads(data))
            except ValueError:
                pass
    else:
        one = json.loads(raw)
        replies = one if isinstance(one, list) else [one]
    for m in replies:
        if isinstance(m, dict) and m.get("id") == msg["id"]:
            if m.get("error"):
                raise LinearError(str(m["error"].get("message", m["error"]))[:300])
            return m.get("result") or {}
    raise LinearError(f"no reply to {method}")


def mcp(tool, args=None):
    """Call one tool on Linear's MCP server and return its result, parsed from JSON when it is JSON."""
    res = None
    for attempt in (0, 1):
        token = access_token(stale=_session.get("refused"))
        try:
            if not _session.get("ready"):
                init = _rpc(token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                  "clientInfo": {"name": "aios-linear", "version": "2"}})
                _session["proto"] = init.get("protocolVersion")
                _rpc(token, "notifications/initialized", notify=True)
                _session["ready"] = True
            res = _rpc(token, "tools/call", {"name": tool, "arguments": args or {}})
            break
        except urllib.error.HTTPError as e:
            if e.code in (401, 404) and attempt == 0:      # token refused, or the server forgot the session
                _session.clear()
                if e.code == 401:
                    _session["refused"] = token
                continue
            die(f"Linear HTTP {e.code}: {e.read()[:300]!r}")
        except LinearError:
            raise
        except Exception as e:
            die(f"Linear request failed: {e}")
    text = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    if res.get("isError"):
        raise LinearError(f"{tool}: {text[:300] or 'error'}")
    try:
        return json.loads(text)
    except ValueError:
        return text


def rows(d, key):
    return d if isinstance(d, list) else (d or {}).get(key, []) if isinstance(d, dict) else []


def teams():
    try:
        return json.load(open(TEAMS_PATH))
    except Exception:
        return {}


def team_keys():
    return set(teams().keys()) or {CFG["default_team"]}


# ---------- task notes ----------

def note_path(slug):
    slug = re.sub(r"\.md$", "", os.path.basename(slug))
    return os.path.join(VAULT, "tasks", slug + ".md")


def read_fm(path):
    """Return (frontmatter dict, raw text). Values are unquoted strings."""
    s = open(path).read()
    fm = {}
    m = re.match(r"---\n(.*?)\n---\n", s, re.S)
    if m:
        for line in m.group(1).split("\n"):
            mm = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
            if mm:
                v = mm.group(2).strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                fm[mm.group(1)] = v
    return fm, s


def yaml_str(v):
    return json.dumps(str(v))


def set_fm(path, updates):
    """Set or add frontmatter keys. updates: {key: value|None}. None removes the key."""
    s = open(path).read()
    m = re.match(r"---\n(.*?)\n---\n", s, re.S)
    if not m:
        return
    lines = m.group(1).split("\n")
    # New keys go together: after the last existing linear* key, else after `next:`,
    # else before `tags:`, else at the end, in the order given.
    insert_at = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("linear")), None)
    if insert_at is None:
        insert_at = next((i for i, l in enumerate(lines) if l.startswith("next:")), None)
    insert_at = insert_at + 1 if insert_at is not None else next(
        (i for i, l in enumerate(lines) if l.startswith("tags:")), len(lines))
    for k, v in updates.items():
        idx = next((i for i, l in enumerate(lines) if re.match(rf"^{re.escape(k)}:", l)), None)
        if v is None:
            if idx is not None:
                lines.pop(idx)
                if idx < insert_at:
                    insert_at -= 1
            continue
        new = f"{k}: {v}"
        if idx is None:
            lines.insert(insert_at, new)
            insert_at += 1
        else:
            lines[idx] = new
    s = s[: m.start(1)] + "\n".join(lines) + s[m.end(1):]
    open(path, "w").write(s)


def repo_remote(path):
    try:
        out = subprocess.run(["git", "-C", path, "config", "--get", "remote.origin.url"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip()
    except Exception:
        return ""


def is_work_repo(fm):
    """A repo whose origin lives in one of the work orgs. No remote means not work."""
    path = fm.get("path", "")
    if not path or fm.get("branch", "-") == "-":
        return False
    url = repo_remote(path).lower()
    if not url and not os.path.isdir(path):
        # A removed worktree: borrow the remote from another note on the same repo.
        for _, other in task_notes():
            if other.get("repo") == fm.get("repo") and os.path.isdir(other.get("path", "")):
                url = repo_remote(other["path"]).lower()
                if url:
                    break
    return any(org.lower() in url for org in CFG["work_orgs"])


def key_in(text):
    keys = team_keys()
    for m in re.finditer(r"(?<![A-Za-z0-9])([A-Za-z]{1,6})-(\d{1,6})(?![0-9])", text or ""):
        k = m.group(1).upper()
        if k in keys:
            return f"{k}-{m.group(2)}"
    return ""


TRUNK = re.compile(r"^(main|master|dev|develop|trunk|detached|HEAD)(-\d+)?$")


def kind_of(slug, fm):
    """branch: a piece of work with a finish line. trunk: a default branch, where sessions are
    logged but nothing is ever "in progress". workspace: a plain folder of repos."""
    branch = fm.get("branch", "")
    if os.path.basename(slug).startswith("ws--") or branch in ("", "-"):
        return "workspace"
    return "trunk" if TRUNK.match(branch) else "branch"


def branch_commits_key(fm):
    """Issue key mentioned in commit subjects on this branch that are not on the default branch."""
    path, branch = fm.get("path", ""), fm.get("branch", "")
    if not path or branch in ("", "-") or TRUNK.match(branch):
        return ""
    try:
        base = subprocess.run(["git", "-C", path, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"],
                              capture_output=True, text=True, timeout=5).stdout.strip() or "origin/main"
        out = subprocess.run(["git", "-C", path, "log", "--format=%s", "-30", f"{base}..{branch}"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode != 0:
            return ""
        for line in out.stdout.splitlines():
            k = key_in(line)
            if k:
                return k
    except Exception:
        pass
    return ""


def detect(slug):
    """Resolve what a task note should do about Linear.
    Returns one of: 'ENG-123' (track there), 'none' (opted out), 'unlinked' (work repo, no issue yet),
    'personal' (never Linear)."""
    path = note_path(slug)
    if not os.path.exists(path):
        return "personal"
    fm, _ = read_fm(path)
    if kind_of(slug, fm) != "branch":
        # A default branch or workspace folder is never one issue: commits for many pass through it.
        return "none" if is_work_repo(fm) else "personal"
    pinned = fm.get("linear", "").strip()
    if pinned.lower() == "none":
        return "none"
    if pinned:
        return pinned.upper()
    k = key_in(fm.get("branch", ""))
    if k:
        return k
    if not is_work_repo(fm):
        return "personal"
    k = branch_commits_key(fm)
    return k or "unlinked"


# ---------- Linear reads ----------

_cycles = {}


def cycle_of(team_id, cycle_id):
    if not cycle_id or not team_id:
        return None
    if team_id not in _cycles:
        try:
            got = rows(mcp("list_cycles", {"teamId": team_id}), "cycles")
        except LinearError:
            got = []
        _cycles[team_id] = {c["id"]: {"number": c.get("number"), "startsAt": c.get("startsAt"), "endsAt": c.get("endsAt")}
                            for c in got if isinstance(c, dict) and c.get("id")}
    return _cycles[team_id].get(cycle_id)


def norm(i):
    """An MCP issue in the shape the rest of this script, the queue note and focus.py read."""
    pri = i.get("priority")
    pri = pri if isinstance(pri, dict) else {"value": pri or 0, "name": ""}
    proj = i.get("project")
    proj = proj.get("name") if isinstance(proj, dict) else proj
    team = i.get("team")
    return {
        "id": i.get("uuid"), "identifier": i["id"], "title": i.get("title") or "", "url": i.get("url") or "",
        "priority": pri.get("value") or 0, "priorityLabel": pri.get("name") or "",
        "branchName": i.get("gitBranchName") or "", "updatedAt": i.get("updatedAt"), "dueDate": i.get("dueDate"),
        "cycle": cycle_of(i.get("teamId"), i.get("cycleId")),
        "state": {"id": None, "name": i.get("status") or "?", "type": i.get("statusType") or ""},
        "team": {"id": i.get("teamId"), "key": i["id"].split("-")[0],
                 "name": team.get("name") if isinstance(team, dict) else team},
        "project": {"name": proj} if proj else None,
        "assignee": {"id": i["assigneeId"]} if i.get("assigneeId") else None,
    }


def fetch_issue(key, missing_ok=False):
    try:
        return norm(mcp("get_issue", {"id": key, "fields": ISSUE_FIELDS}))
    except LinearError as e:
        if missing_ok and re.search(r"not found|could not find|no issue", str(e), re.I):
            return None
        raise


def fetch_my_issues():
    out = {}
    for kind in STATE_ORDER:                 # one query per open state type; done work is never fetched
        cursor = None
        while True:
            args = {"assignee": "me", "state": kind, "limit": 250, "fields": ISSUE_FIELDS}
            if cursor:
                args["cursor"] = cursor
            d = mcp("list_issues", args)
            for i in rows(d, "issues"):
                if i.get("statusType") not in DONE_TYPES:
                    out[i["id"]] = norm(i)
            if not (isinstance(d, dict) and d.get("hasNextPage") and d.get("cursor")):
                break
            cursor = d["cursor"]
    return list(out.values())


def refresh_teams():
    t, cursor = {}, None
    while True:
        d = mcp("list_teams", dict({"limit": 250}, **({"cursor": cursor} if cursor else {})))
        for n in rows(d, "teams"):
            t[n["key"]] = {"id": n["id"], "name": n["name"]}
        if not (isinstance(d, dict) and d.get("hasNextPage") and d.get("cursor")):
            break
        cursor = d["cursor"]
    json.dump(t, open(TEAMS_PATH, "w"), indent=0, sort_keys=True)
    return t


def vault_status(issue):
    st = issue["state"]
    if st["type"] in ("completed", "canceled", "duplicate"):
        return "done"
    if st["name"] in CFG.get("blocked_states", []):
        return "blocked"
    return "inprogress"


def apply_issue(slug, issue):
    """Write the issue's truth into the task note. `next` stays local; status, title and state come from Linear."""
    path = note_path(slug)
    set_fm(path, {
        "linear": issue["identifier"],
        "linear_title": yaml_str(issue["title"]),
        "linear_state": yaml_str(issue["state"]["name"]),
        "linear_url": issue["url"],
        "linear_hint": None,
        "status": vault_status(issue),
        "tracked": "linear",
        "done": None,  # Linear owns status: no local tick
    })
    return vault_status(issue)


STOPWORDS = {"feat", "feature", "fix", "chore", "refactor", "hotfix", "bug", "the", "a", "an", "to", "of", "for",
             "in", "on", "and", "or", "with", "via", "from", "new", "service", "service", "api", "main", "dev"}


def _tokens(text):
    out = set()
    for w in re.split(r"[^a-z0-9]+", (text or "").lower()):
        if len(w) < 3 or w in STOPWORDS or w.isdigit():
            continue
        out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)  # pipelines ~ pipeline
    return out


def suggest(fm, issues, limit=3):
    """Rank my open issues against an unlinked task by word overlap. A hint needs at least two
    distinct shared words and one of them must come from the branch name: a lone repo word such as
    "games" matches too much. Repo-name words count double. Returns [(score, issue)] best first."""
    repo_t, branch_t = _tokens(fm.get("repo", "")), _tokens(fm.get("branch", ""))
    scored = []
    for i in issues:
        it = _tokens(i["title"]) | _tokens(i.get("branchName", ""))
        repo_hits, branch_hits = repo_t & it, branch_t & it
        if not branch_hits or len(repo_hits | branch_hits) < 2:
            continue
        scored.append((2 * len(repo_hits) + len(branch_hits), i))
    scored.sort(key=lambda s: (-s[0], s[1]["identifier"]))
    return scored[:limit]


# ---------- commands ----------

def cmd_check():
    v = mcp("whoami")
    if not isinstance(v, dict):
        print("ok: " + str(v)[:200])
        return
    u = v.get("user") if isinstance(v.get("user"), dict) else v
    print(f"ok: {u.get('name') or u.get('displayName') or '?'} ({u.get('email', '?')})")
    if u.get("id") and CFG.get("me") and u["id"] != CFG["me"]:
        print(f"warning: config.json me={CFG['me']} but the sign-in belongs to {u['id']}")


def cmd_detect(slug):
    print(detect(slug))


def cmd_link(slug, key):
    path = note_path(slug)
    if not os.path.exists(path):
        die(f"no task note tasks/{slug}.md")
    if key.lower() == "none":
        set_fm(path, {"linear": "none", "linear_title": None, "linear_state": None, "linear_url": None, "linear_hint": None})
        log(f"link {slug} -> none")
        print(f"tasks/{slug}.md will not be tracked in Linear")
        return
    key = key.upper()
    if not key_in(key):
        die(f"{key} is not a known team key (see system/linear/teams.json)")
    set_fm(path, {"linear": key})
    issue = fetch_issue(key)
    st = apply_issue(slug, issue)
    log(f"link {slug} -> {key} ({issue['state']['name']})")
    print(f"tasks/{slug}.md -> {key} {issue['title']} [{issue['state']['name']}] status={st}")


def cmd_new(slug, team, title, description=""):
    path = note_path(slug)
    if not os.path.exists(path):
        die(f"no task note tasks/{slug}.md")
    team = team.upper()
    t = teams().get(team) or refresh_teams().get(team)
    if not t:
        die(f"unknown team {team}")
    fm, _ = read_fm(path)
    desc = description or f"Branch `{fm.get('branch','?')}` in `{fm.get('repo','?')}`. Created from aios."
    d = mcp("save_issue", {"team": t["id"], "title": title, "description": desc, "assignee": "me"})
    made = d.get("issue", d) if isinstance(d, dict) else {}
    if not re.match(r"^[A-Z]+-\d+$", str(made.get("id") or made.get("identifier") or "")):
        die("Linear did not return the new issue: " + str(d)[:200])
    issue = fetch_issue(made.get("id") or made.get("identifier"))
    set_fm(path, {"linear": issue["identifier"]})
    apply_issue(slug, issue)
    log(f"new {issue['identifier']} for {slug}")
    print(f"created {issue['identifier']} {issue['url']} and linked tasks/{slug}.md")


def cmd_pull(slug):
    key = detect(slug)
    if not re.match(r"^[A-Z]+-\d+$", key):
        print(f"tasks/{slug}.md: {key}")
        return
    issue = fetch_issue(key)
    st = apply_issue(slug, issue)
    print(f"{key} [{issue['state']['name']}] status={st}")


def started_state_for(team_id):
    states = rows(mcp("list_issue_statuses", {"team": team_id}), "statuses")
    started = [s for s in states if s.get("type") == "started"]
    for s in started:
        if s["name"] == CFG.get("started_state"):
            return s
    blocked = CFG.get("blocked_states", [])
    started = [s for s in started if s["name"] not in blocked]
    return started[0] if started else None


def comment_lookup(sid):
    if not os.path.exists(COMMENTS_PATH):
        return None
    for line in open(COMMENTS_PATH):
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= 3 and parts[0] == sid:
            return parts[2]
    return None


def comment_remember(sid, key, cid):
    with open(COMMENTS_PATH, "a") as f:
        f.write(f"{sid}\t{key}\t{cid}\n")


def cmd_session(slug, sid, summary, nxt, status):
    key = detect(slug)
    if not re.match(r"^[A-Z]+-\d+$", key):
        log(f"session {slug}: {key}, nothing sent")
        print(key)
        return
    fm, _ = read_fm(note_path(slug))
    issue = fetch_issue(key)
    body = (f"**aios session** {NOW:%Y-%m-%d} · `{fm.get('repo','?')} / {fm.get('branch','?')}`\n\n"
            f"{summary}\n\n**Next:** {nxt}")
    cid = comment_lookup(sid)
    if cid:
        mcp("save_comment", {"id": cid, "body": body})
        log(f"session {slug}: updated comment on {key}")
    else:
        d = mcp("save_comment", {"issueId": key, "body": body})
        made = d.get("comment", d) if isinstance(d, dict) else {}
        if made.get("id"):
            comment_remember(sid, key, made["id"])
            log(f"session {slug}: commented on {key}")
        else:
            log(f"session {slug}: commented on {key}, but Linear returned no comment id; a re-summary will add a second comment")
    # Work has started: move the issue out of Todo/Backlog/Triage.
    if CFG.get("auto_start") and issue["state"]["type"] in ("unstarted", "backlog", "triage"):
        st = started_state_for(issue["team"]["id"])
        if st:
            mcp("save_issue", {"id": key, "state": st["id"]})
            log(f"session {slug}: {key} {issue['state']['name']} -> {st['name']}")
            issue = fetch_issue(key)
    print(f"{key} [{issue['state']['name']}] status={apply_issue(slug, issue)}")


def task_notes():
    d = os.path.join(VAULT, "tasks")
    for name in sorted(os.listdir(d)):
        if not name.endswith(".md"):
            continue
        fm, _ = read_fm(os.path.join(d, name))
        if fm.get("type") == "task":
            yield name[:-3], fm


def write_queue(issues, links):
    rel = CFG.get("queue_note", "tasks/linear.md")
    path = os.path.join(VAULT, rel)
    groups = {}
    for i in issues:
        groups.setdefault(i["state"]["name"], []).append(i)
    # started states first, then by the order Linear reports them
    def rank(name):
        t = next(i["state"]["type"] for i in issues if i["state"]["name"] == name)
        return STATE_ORDER.index(t) if t in STATE_ORDER else 99
    names = sorted(groups, key=lambda n: (rank(n), n))
    created = NOW.strftime("%F")
    if os.path.exists(path):
        created = read_fm(path)[0].get("created", created)
    out = [
        "---", "title: Linear", f"created: {created}", f"updated: {NOW:%F}", "type: system", "tags: [linear]", "---", "",
        "# Linear", "",
        f"_Issues assigned to me in the {CFG['workspace']} workspace, excluding done and cancelled. Synced {NOW:%F %H:%M}. "
        "Linear is the source of truth: change status or priority there, not here. "
        "A linked task note appears after the title._", "",
        "## Queue", "",
    ]
    if not issues:
        out.append("- nothing assigned")
    for name in names:
        rows = sorted(groups[name], key=lambda i: (i["priority"] or 5, i["identifier"]))
        out.append(f"### {name} ({len(rows)})")
        for i in rows:
            pri = f" **{i['priorityLabel']}**" if (i["priority"] or 0) in (1, 2) else ""
            proj = f" _{i['project']['name']}_" if i.get("project") else ""
            link = links.get(i["identifier"])
            tail = f" · [[{link}]]" if link else ""
            out.append(f"- [{i['identifier']}]({i['url']}){pri} {i['title']}{proj}{tail}")
        out.append("")
    open(path, "w").write("\n".join(out).rstrip("\n") + "\n")


def cmd_sync(quiet=False, force=False):
    if not force and os.path.exists(LAST_SYNC):
        age = (NOW.timestamp() - os.path.getmtime(LAST_SYNC)) / 60
        if age < CFG.get("sync_ttl_minutes", 15):
            if not quiet:
                print(f"synced {age:.0f} min ago, skipping (use --force)")
            return
    refresh_teams()
    mine = {i["identifier"]: i for i in fetch_my_issues()}
    links, lines = {}, []
    for slug, fm in task_notes():
        key = detect(slug)
        if key == "unlinked":
            # Leave a hint so the session start hook can ask "is this ENG-866?"
            hints = suggest(fm, mine.values())
            hint = "; ".join(f"{i['identifier']} {i['title']}" for _, i in hints)
            set_fm(note_path(slug), {"linear_hint": yaml_str(hint) if hint else None})
            lines.append(f"{slug}: unlinked" + (f", possibly {hints[0][1]['identifier']}" if hints else ""))
            continue
        if key == "personal":
            continue
        if key == "none":
            set_fm(note_path(slug), {"linear_hint": None})
            continue
        if fm.get("status") == "done" and key not in mine and fm.get("linear"):
            links.setdefault(key, slug)
            continue  # finished and gone from my active list: nothing to refresh
        issue = mine.get(key) or fetch_issue(key, missing_ok=True)
        if not issue:
            lines.append(f"{slug}: {key} not found in Linear")
            continue
        st = apply_issue(slug, issue)
        links[key] = slug
        lines.append(f"{slug}: {key} [{issue['state']['name']}] status={st}")
    write_queue(list(mine.values()), links)
    # The same issues as data, for system/bin/focus.py (priority, state, due date, cycle).
    cache = os.path.join(VAULT, "system", "linear", "issues.json")
    json.dump({"synced": NOW.isoformat(), "blocked_states": CFG.get("blocked_states", []),
               "issues": list(mine.values())}, open(cache + ".tmp", "w"))
    os.replace(cache + ".tmp", cache)
    open(LAST_SYNC, "w").write(NOW.isoformat())
    log(f"sync: {len(mine)} assigned, {len(links)} linked task notes")
    if not quiet:
        print("\n".join(lines) if lines else "no linked task notes")
        print(f"queue: {len(mine)} issues -> {CFG.get('queue_note')}")


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "auth":
            cmd_auth()
        elif cmd == "check":
            cmd_check()
        elif cmd == "detect":
            cmd_detect(args[0])
        elif cmd == "link":
            cmd_link(args[0], args[1])
        elif cmd == "new":
            cmd_new(args[0], args[1], args[2], args[3] if len(args) > 3 else "")
        elif cmd == "pull":
            cmd_pull(args[0])
        elif cmd == "sync":
            cmd_sync(quiet="--quiet" in args, force="--force" in args)
        elif cmd == "session":
            cmd_session(*args[:5])
        else:
            die(f"unknown command {cmd}\n\n{__doc__}")
    except IndexError:
        die(f"missing argument for {cmd}\n\n{__doc__}")
    except LinearError as e:
        die(f"Linear: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
