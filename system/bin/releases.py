#!/usr/bin/env python3
"""Which of the user's services have changes sitting in dev that have not been released to prod.

Writes system/releases.md, which Home embeds, and system/releases.json, which the aios-releases
Obsidian plugin (.obsidian/plugins/aios-releases) draws as cards with buttons to each repo's
Actions, its release workflow and the compare page. With the plugin off, Home shows the plain
list from the note. The services this was built for all release the
same way: `dev` deploys to staging, and prod only moves when `master` is fast-forwarded to
`dev` by the Trigger Prod Release workflow. So a service is unreleased exactly when its `dev`
branch is ahead of `master`, and GitHub can say by how much without anything being cloned or
fetched here.

The services are the repos checked out under the folder named in system/releases/config.json
(worktree copies are skipped), plus any listed under "extra", minus any under "exclude". A new
service appears by itself once it is checked out there.

The data for the plugin also carries every open pull request on each service, with what
GitHub's own list shows (review state, checks, comments, draft, conflicts) and whether the user
opened it. That is one extra GitHub call for all the services together. The same call also finds
the user's open pull requests, and the ones waiting on their review, in any other repo; the plugin
lists those under the services.

For each unreleased service the note says how many changes are waiting, since when, and what
the latest ones are. A service whose waiting changes touch only docs or pipeline files has
nothing to release and is named in one line at the end. The longest-waiting come first, and anything waiting more than
STALE_DAYS working days is flagged.

  releases.py [--print]
  releases.py --prs          only refresh the pull requests (one GitHub call, a few seconds)

Run by the updater every 30 minutes and by the morning job; read only; safe by hand.
"""
import base64, concurrent.futures, datetime, json, os, re, subprocess, sys

HOME = os.path.expanduser("~")
VAULT = os.path.join(HOME, "aios")
CONFIG = os.path.join(VAULT, "system", "releases", "config.json")
NOTE = os.path.join(VAULT, "system", "releases.md")
DATA = os.path.join(VAULT, "system", "releases.json")     # the same facts, for the aios-releases plugin
LOG = os.path.join(VAULT, "system", "logs", "releases.log")
DEFAULTS = {"dir": "~/code/your-team/services",
            "staging_branch": "dev", "prod_branches": ["master", "main"], "extra": [], "exclude": [], "strip_prefix": ""}
STALE_DAYS = 5
# Files that change nothing about the running service. A service whose waiting changes touch only
# these has nothing to release, and is listed in one quiet line instead of as something to act on.
PAPERWORK = re.compile(r"(\.md$|^docs/|^\.github/|^LICENSE|^\.gitignore$|^\.editorconfig$|^CODEOWNERS$)", re.I)
NOW = datetime.datetime.now()
ENV = dict(os.environ, PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", GH_PROMPT_DISABLED="1",
           GIT_TERMINAL_PROMPT="0")


def log(msg):
    try:
        open(LOG, "a").write("%s  %s\n" % (NOW.strftime("%F %H:%M"), msg))
    except OSError:
        pass


def config():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.load(open(CONFIG)))
    except Exception:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        json.dump(DEFAULTS, open(CONFIG, "w"), indent=1)
    return cfg


CFG_PREFIX = ""  # set from config in main
LOCAL = {}   # owner/name -> where it is checked out


def version_key(tag):
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?$", tag)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)) if m.group(4) else 10 ** 6) if m else None


def versions(repo):
    """(what prod runs, what staging runs) from the release tags: X.Y.Z is prod, X.Y.Z-rc.N is staging."""
    data, _ = gh("repos/%s/tags?per_page=40" % repo)
    tags = [t["name"] for t in data or [] if version_key(t.get("name", ""))]
    prod = sorted((t for t in tags if "-rc." not in t), key=version_key)
    rc = sorted((t for t in tags if "-rc." in t), key=version_key)
    prod, rc = (prod[-1] if prod else ""), (rc[-1] if rc else "")
    if prod and rc and version_key(rc) < version_key(prod):
        rc = ""                      # the last release candidate has already been released
    return prod, rc


def services(cfg):
    """owner/name for every service repo: real checkouts under the folder, not worktrees of one."""
    found = set(cfg.get("extra", []))
    root = os.path.expanduser(cfg["dir"])
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        path = os.path.join(root, name)
        if not os.path.isdir(os.path.join(path, ".git")):      # a worktree has a .git file, not a folder
            continue
        try:
            url = subprocess.run(["git", "-C", path, "config", "--get", "remote.origin.url"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            continue
        m = re.search(r"github\.com[:/]+([^/]+)/([^/]+?)(?:\.git)?/?$", url)
        if m:
            found.add("%s/%s" % (m.group(1), m.group(2)))
            LOCAL["%s/%s" % (m.group(1), m.group(2))] = path
    return sorted(r for r in found if r not in cfg.get("exclude", []) and r.split("/")[-1] not in cfg.get("exclude", []))


def gh(path):
    try:
        out = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=40, env=ENV,
                             stdin=subprocess.DEVNULL)
        return (json.loads(out.stdout) if out.returncode == 0 else None), out.stderr
    except Exception as e:
        return None, str(e)


PR_FIELDS = """
  number title url isDraft createdAt updatedAt reviewDecision mergeable
  author { login }
  comments { totalCount }
  reviewThreads(first: 30) { totalCount nodes { isResolved } }
  latestReviews(first: 10) { nodes { state author { login } } }
  reviewRequests(first: 8) { nodes { requestedReviewer { ... on User { login } ... on Team { slug organization { login } } } } }
  commits(last: 1) { nodes { commit { statusCheckRollup { state contexts(first: 1) {
    checkRunCountsByState { state count } statusContextCountsByState { state count } } } } } }
"""


TEAMS = []   # the teams the user is in, as "org/slug": a review asked of one of them is asked of them


def my_teams():
    """The user's teams in every organisation they belong to. Asked once per full run and kept in the data file."""
    try:
        login = subprocess.run(["gh", "api", "user", "-q", ".login"], capture_output=True, text=True, timeout=30,
                               env=ENV, stdin=subprocess.DEVNULL).stdout.strip()
        out = subprocess.run(["gh", "api", "graphql", "-f", "query=query { viewer { organizations(first: 20) { nodes { "
                              "login teams(first: 50, userLogins: [\"%s\"]) { nodes { slug } } } } } }" % login],
                             capture_output=True, text=True, timeout=40, env=ENV, stdin=subprocess.DEVNULL)
        orgs = json.loads(out.stdout)["data"]["viewer"]["organizations"]["nodes"]
        return sorted("%s/%s" % (o["login"], t["slug"]) for o in orgs for t in (o.get("teams") or {}).get("nodes", []))
    except Exception as e:
        log("teams: %s" % e)
        return None


def shape(p, me):
    """One pull request as GitHub returned it, boiled down to what a line on the board shows."""
    author = (p.get("author") or {}).get("login", "ghost")
    reviews = [(r.get("state"), (r.get("author") or {}).get("login", "")) for r in (p.get("latestReviews") or {}).get("nodes", [])]
    threads = (p.get("reviewThreads") or {}).get("nodes", [])
    roll = (((p.get("commits") or {}).get("nodes") or [{}])[0].get("commit") or {}).get("statusCheckRollup") or {}
    counts = {}
    for group in ("checkRunCountsByState", "statusContextCountsByState"):
        for c in (roll.get("contexts") or {}).get(group) or []:
            counts[c["state"]] = counts.get(c["state"], 0) + c["count"]
    passed = counts.get("SUCCESS", 0)
    # A cancelled check is not a failure (a newer push, or a skipped job, cancels the old run), though
    # GitHub's own roll-up counts it as one. So the verdict is worked out from the counts here.
    failed = sum(counts.get(k, 0) for k in ("FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"))
    running = sum(counts.get(k, 0) for k in ("IN_PROGRESS", "PENDING", "QUEUED", "WAITING", "EXPECTED"))
    if counts:
        state = "failing" if failed else "pending" if running else "passing" if passed else "none"
    else:
        state = {"SUCCESS": "passing", "FAILURE": "failing", "ERROR": "failing", "PENDING": "pending",
                 "EXPECTED": "pending"}.get(roll.get("state", ""), "none")
    decision = p.get("reviewDecision") or ""
    review = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes", "REVIEW_REQUIRED": "required"}.get(decision, "")
    if not review:      # no branch protection to decide it: go by the reviews themselves
        review = "changes" if any(st == "CHANGES_REQUESTED" for st, _ in reviews) else \
            "approved" if any(st == "APPROVED" for st, _ in reviews) else "none"
    mine_review = next((st for st, who in reviews if who == me), "")
    asked, asked_team = [], ""
    for r in (p.get("reviewRequests") or {}).get("nodes", []):
        who = r.get("requestedReviewer") or {}
        if who.get("login"):
            asked.append(who["login"])
        elif who.get("slug"):
            team = "%s/%s" % ((who.get("organization") or {}).get("login", ""), who["slug"])
            if team in TEAMS:
                asked_team = asked_team or who["slug"]
    return {
        "number": p["number"], "title": " ".join((p.get("title") or "").split())[:140], "url": p["url"],
        "author": author, "mine": author == me, "draft": bool(p.get("isDraft")),
        "created": (p.get("createdAt") or "")[:10], "updated": (p.get("updatedAt") or "")[:16],
        "review": review, "approvals": sum(1 for st, _ in reviews if st == "APPROVED"),
        "checks": state, "passed": passed, "failed": failed, "running": running,
        "comments": (p.get("comments") or {}).get("totalCount", 0)
        + ((p.get("reviewThreads") or {}).get("totalCount") or len(threads)),
        "unresolved": sum(1 for t in threads if not t.get("isResolved")),
        "conflicts": p.get("mergeable") == "CONFLICTING",
        # A review asked of the user themselves, or of a team they are in. Never on their own pull requests:
        # those are their to chase, not to review.
        "asked_me": author != me and (me in asked or bool(asked_team)),
        "asked_team": asked_team if author != me and me not in asked else "",
        "my_review": {"APPROVED": "approved", "CHANGES_REQUESTED": "changes", "COMMENTED": "commented"}.get(mine_review, ""),
    }


RATE = {}   # what the last pull request query cost, and what is left of the hour's allowance
ELSEWHERE = []   # the user's open pull requests, and ones waiting on their review, in repos that are not their services
SEARCHES = {"mine": "is:pr is:open archived:false author:@me sort:updated-desc",
            "asked": "is:pr is:open archived:false review-requested:@me sort:updated-desc"}
MINE_PAGE = 9   # pull requests per call when asking for the user's own: about five seconds each


def pull_requests(repos):
    """Open pull requests for every service, in a few small GitHub calls: {owner/name: [pr, ...]}, and the user's login.
    Each PR carries what GitHub's own list shows: review state, checks, comments, draft, conflicts."""
    repo_parts = []
    for i, repo in enumerate(repos):
        owner, name = repo.split("/")
        repo_parts.append('r%d: repository(owner: "%s", name: "%s") { pullRequests(states: OPEN, first: 15, '
                          'orderBy: {field: UPDATED_AT, direction: DESC}) { nodes { %s } } }' % (i, owner, name, PR_FIELDS))
    # Beyond the services: everything the user has open anywhere, and everything waiting on their review.
    searches = dict(SEARCHES)
    # GitHub's "review-requested:@me" leaves out requests made to a team, so each of the user's teams is asked for.
    for n, team in enumerate(TEAMS):
        searches["team%d" % n] = "is:pr is:open archived:false team-review-requested:%s -author:@me" % team
    def part(alias, first, skip=0):
        # A search cursor is only a position, so later pages can be asked for alongside the first.
        after = ', after: "%s"' % base64.b64encode(("cursor:%d" % skip).encode()).decode() if skip else ""
        return '%s: search(query: "%s", type: ISSUE, first: %d%s) { nodes { ... on PullRequest { ' \
               'repository { nameWithOwner } %s } } }' % (alias, searches[alias], first, after, PR_FIELDS)

    # Several small calls side by side, not one large one: GitHub gives a query ten seconds, and the
    # services with every search in a single query ran past that (HTTP 504) once the teams were added.
    # A search costs about three seconds plus a quarter of a second for each pull request it returns,
    # so the user's own pull requests, which can be many, are asked for a page at a time.
    # The plugin asks every 30 seconds while the section is on screen; together the calls cost about
    # 10 of GitHub's 5,000 points an hour each time.
    jobs = [("", repo_parts[i:i + 8]) for i in range(0, len(repo_parts), 8)]
    jobs += [("mine", [part("mine", min(MINE_PAGE, 25 - skip), skip)]) for skip in range(0, 25, MINE_PAGE)]
    jobs.append(("asked", [part("asked", 25)]))
    team_aliases = [a for a in searches if a not in SEARCHES]
    for i in range(0, len(team_aliases), 4):
        jobs.append((",".join(team_aliases[i:i + 4]), [part(a, 10) for a in team_aliases[i:i + 4]]))

    def ask(job):
        query = "query { viewer { login } rateLimit { cost remaining } %s }" % " ".join(job[1])
        why = ""
        for _ in range(2):              # once more on a timeout or a bad gateway
            try:
                out = subprocess.run(["gh", "api", "graphql", "-f", "query=" + query], capture_output=True, text=True,
                                     timeout=60, env=ENV, stdin=subprocess.DEVNULL)
                got = json.loads(out.stdout).get("data") if out.stdout.lstrip().startswith("{") else None
                if got:
                    return got, ""
                why = " ".join((out.stderr or out.stdout).split())[:160]
            except Exception as e:
                why = str(e)
        return None, why

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(ask, jobs))
    data, nodes, failed, cost, left = {}, {}, {}, 0, None
    for (aliases, _), (got, why) in zip(jobs, answers):
        if got is None and not aliases:
            log("pull requests: %s" % why)          # without the services there is nothing to show
            return None, ""
        if got is None:
            for alias in aliases.split(","):
                failed[alias] = why
            continue
        rate = got.pop("rateLimit", None) or {}
        cost += rate.get("cost", 0)
        if rate.get("remaining") is not None:
            left = rate["remaining"] if left is None else min(left, rate["remaining"])
        if aliases:
            for alias in aliases.split(","):
                nodes.setdefault(alias, []).extend((got.get(alias) or {}).get("nodes") or [])
            data.setdefault("viewer", got.get("viewer"))
        else:
            data.update(got)
    data["rateLimit"] = {"cost": cost, "remaining": left}
    via = lambda alias: alias if alias in SEARCHES else "team:" + TEAMS[int(alias[4:])]
    me = (data.get("viewer") or {}).get("login", "")
    RATE.update(data.get("rateLimit") or {})
    found = {}
    for i, repo in enumerate(repos):
        prs = []
        for p in ((data.get("r%d" % i) or {}).get("pullRequests") or {}).get("nodes") or []:
            prs.append(shape(p, me))
        found[repo] = prs
    try:
        before = json.load(open(DATA)).get("elsewhere") or []
    except Exception:
        before = []
    del ELSEWHERE[:]
    seen = set()
    for alias in searches:
        for p in nodes.get(alias, []):
            repo = (p.get("repository") or {}).get("nameWithOwner", "")
            if not p.get("url") or not repo or repo in found or p["url"] in seen:
                continue
            pr = shape(p, me)
            pr["repo"] = repo
            pr["via"] = via(alias)
            if alias == "asked":
                pr["asked_me"] = True
            elif alias != "mine":
                # Found through one of their teams. Skip it once they have reviewed it themselves.
                if pr["mine"] or pr["my_review"] in ("approved", "changes"):
                    continue
                pr["asked_me"] = True
                pr["asked_team"] = pr["asked_team"] or TEAMS[int(alias[4:])].split("/")[-1]
            seen.add(p["url"])
            ELSEWHERE.append(pr)
    if failed:
        # A search GitHub did not answer keeps the pull requests it found last time, so the list
        # does not empty and refill with every bad answer.
        lost = set(via(alias) for alias in failed)
        for pr in before:
            if pr.get("via", "mine") in lost and pr.get("url") not in seen and pr.get("repo") not in found:
                seen.add(pr["url"])
                ELSEWHERE.append(pr)
        log("pull requests: no answer for %s, kept what was known: %s" % (", ".join(sorted(lost)), list(failed.values())[0]))
    ELSEWHERE.sort(key=lambda pr: pr["updated"], reverse=True)
    return found, me


def working_days(a, b):
    n = 0
    while a < b:
        a += datetime.timedelta(days=1)
        n += a.weekday() < 5
    return n


def look(repo, cfg):
    """One service: how far dev is ahead of the prod branch."""
    for prod in cfg["prod_branches"]:
        data, err = gh("repos/%s/compare/%s...%s" % (repo, prod, cfg["staging_branch"]))
        if data is not None:
            break
        if "404" not in err and "Not Found" not in err:
            return {"repo": repo, "error": " ".join(err.split())[:120]}
    else:
        return {"repo": repo, "skip": "no %s and %s branches" % (cfg["staging_branch"], "/".join(cfg["prod_branches"]))}
    web = "https://github.com/%s" % repo
    base = {"repo": repo, "actions": web + "/actions", "release": ""}
    # The workflow that moves prod, when this service has one: the page with its "Run workflow" button.
    # Asked of GitHub, not read from the local checkout, which can be months behind.
    flows, _ = gh("repos/%s/actions/workflows?per_page=100" % repo)
    for w in (flows or {}).get("workflows", []):
        path = w.get("path", "")
        if w.get("state") == "active" and ("trigger-prod" in path or w.get("name", "").lower() == "trigger prod release"):
            base["release"] = "%s/actions/workflows/%s" % (web, path.split("/")[-1])
    ahead = data.get("ahead_by", 0)
    if not ahead:
        return dict(base, ahead=0)
    base["prod"], base["staging"] = versions(repo)
    commits = data.get("commits", [])
    titles, since = [], None
    for c in commits:
        info = c.get("commit", {})
        when = (info.get("committer") or {}).get("date") or (info.get("author") or {}).get("date")
        if when and (since is None or when < since):
            since = when
        title = (info.get("message") or "").split("\n")[0].strip()
        if title and not title.startswith(("Merge ", "Bump version", "chore(release)")):
            titles.append(re.sub(r"\s*\(#\d+\)$", "", title))
    files = [f.get("filename", "") for f in data.get("files", [])]
    paperwork = bool(files) and all(PAPERWORK.search(f) for f in files)
    # What changes the service comes first; docs and pipeline housekeeping after.
    titles = [t for t in titles[::-1] if not re.match(r"(docs|ci|test|style)[(:!]", t)] + \
             [t for t in titles[::-1] if re.match(r"(docs|ci|test|style)[(:!]", t)]
    since_day = None
    if since:
        since_day = datetime.datetime.fromisoformat(since.replace("Z", "+00:00")).astimezone().date()
    return dict(base, ahead=ahead, changes=len(titles) or ahead, titles=titles[:4], paperwork=paperwork,
                since=since_day, url="%s/compare/%s...%s" % (web, prod, cfg["staging_branch"]))


def render(results):
    waiting = sorted((r for r in results if r.get("ahead") and not r.get("paperwork")), key=lambda r: r["since"] or NOW.date())
    paper = [r for r in results if r.get("ahead") and r.get("paperwork")]
    released = [r for r in results if r.get("ahead") == 0]
    skipped = [r for r in results if r.get("skip")]
    failed = [r for r in results if r.get("error")]
    out = []
    if not waiting:
        out.append("[!unreleased] Nothing is waiting: no service has a change in dev that prod is missing")
    else:
        out.append("[!unreleased] %d of %d services have changes in dev that are not in prod" % (
            len(waiting), len(waiting) + len(paper) + len(released)))
        for r in waiting:
            name = r["repo"].split("/")[-1]
            days = working_days(r["since"], NOW.date()) if r["since"] else 0
            wait = "today" if r["since"] == NOW.date() else "since %s" % r["since"].strftime("%a %-d %b") if r["since"] else ""
            flag = " ⚠ %d working days" % days if days > STALE_DAYS else ""
            n = r["changes"]
            line = "- **%s**: %d change%s waiting %s%s. [compare](%s) · [actions](%s)" % (
                name, n, "" if n == 1 else "s", wait, flag, r["url"], r["actions"])
            out.append(line)
            for t in r["titles"][:3]:
                out.append("    - %s" % (t if len(t) <= 100 else t[:99] + "…"))
            if n > 3 and r["titles"]:
                out.append("    - _and %d more_" % (n - 3))
    short = lambda r: r["repo"].split("/")[-1].replace(CFG_PREFIX, "", 1) if CFG_PREFIX else r["repo"].split("/")[-1]
    if paper:
        out += ["", "_Docs or pipeline files only in dev, nothing to release (%d): %s._" % (
            len(paper), ", ".join(short(r) for r in paper))]
    if released:
        out += ["", "_Fully released: %s._" % ", ".join(short(r) for r in released)]
    if skipped:
        out += ["", "_Not checked (%s): %s._" % (skipped[0]["skip"], ", ".join(r["repo"].split("/")[-1] for r in skipped))]
    if failed:
        out += ["", "> [!failure] Could not ask GitHub about %s: %s" % (
            ", ".join(r["repo"].split("/")[-1] for r in failed), failed[0]["error"])]
    # Everything sits in one callout: that is what the aios-releases plugin replaces with cards.
    return "\n".join("> " + l if l else ">" for l in out)


def facts(results, prs=None, me=""):
    """The same results as data for the plugin."""
    rows = []
    for r in results:
        name = r["repo"].split("/")[-1]
        state = "error" if r.get("error") else "skipped" if r.get("skip") else "released" if not r.get("ahead") \
            else "paperwork" if r.get("paperwork") else "waiting"
        row = {"repo": r["repo"], "name": name, "state": state, "actions": r.get("actions", "https://github.com/%s/actions" % r["repo"]),
               "release": r.get("release", ""), "web": "https://github.com/%s" % r["repo"]}
        if r.get("ahead"):
            row.update(changes=r["changes"], titles=r["titles"], compare=r["url"], prod=r.get("prod", ""),
                       staging=r.get("staging", ""), since=r["since"].isoformat() if r["since"] else "",
                       days=working_days(r["since"], NOW.date()) if r["since"] else 0)
        if r.get("error"):
            row["error"] = r["error"]
        row["prs"] = (prs or {}).get(r["repo"], [])
        row["pulls"] = "https://github.com/%s/pulls" % r["repo"]
        rows.append(row)
    return {"stale_days": STALE_DAYS, "me": me, "prs_known": prs is not None, "services": rows, "strip_prefix": CFG_PREFIX, "teams": list(TEAMS),
            "elsewhere": list(ELSEWHERE),
            "prs_checked": NOW.strftime("%FT%H:%M:%S") if prs is not None else "", "rate_left": RATE.get("remaining")}


def only_pull_requests():
    """The quick refresh the plugin runs every 30 seconds: one GitHub call, pull requests only.
    Which services are unreleased is left as the last full run found it."""
    try:
        data = json.load(open(DATA))
    except Exception:
        return 1
    TEAMS[:] = data.get("teams") or []
    prs, me = pull_requests([s["repo"] for s in data.get("services", [])])
    if prs is None:
        return 1
    for s in data["services"]:
        s["prs"] = prs.get(s["repo"], [])
    data.update(me=me, prs_known=True, prs_checked=NOW.strftime("%FT%H:%M:%S"), rate_left=RATE.get("remaining"),
                elsewhere=list(ELSEWHERE))
    json.dump(data, open(DATA + ".tmp", "w"), indent=1)
    os.replace(DATA + ".tmp", DATA)
    return 0


def main(argv):
    if "--prs" in argv:
        return only_pull_requests()
    global CFG_PREFIX
    cfg = config()
    CFG_PREFIX = cfg.get("strip_prefix") or ""
    repos = services(cfg)
    if not repos:
        log("no service repos found under %s" % cfg["dir"])
        return 1
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda r: look(r, cfg), repos))
    body = render(results)
    if "--print" in argv:
        print(body)
        return 0
    teams = my_teams()
    if teams is None:               # GitHub did not say: keep the teams known from the last run
        try:
            teams = json.load(open(DATA)).get("teams") or []
        except Exception:
            teams = []
    TEAMS[:] = teams
    prs, me = pull_requests(repos)
    data = facts(results, prs, me)
    try:
        old_data = json.load(open(DATA))
        old_data.pop("checked", None)
    except Exception:
        old_data = None
    if prs is None and old_data and old_data.get("prs_known"):
        # GitHub did not answer for the pull requests: keep the ones last seen (prs_checked says when).
        kept = {s["repo"]: s.get("prs", []) for s in old_data.get("services", [])}
        for row in data["services"]:
            row["prs"] = kept.get(row["repo"], [])
        data.update({k: old_data.get(k) for k in ("me", "prs_known", "elsewhere", "prs_checked")})
    json.dump(dict(data, checked=NOW.strftime("%FT%H:%M")), open(DATA + ".tmp", "w"), indent=1)
    os.replace(DATA + ".tmp", DATA)
    try:
        old = open(NOTE).read()
    except OSError:
        old = ""
    old_body = old.split("## Unreleased\n", 1)[1].strip() if "## Unreleased\n" in old else None
    if old_body != body:
        created = (re.search(r"^created: (.*)$", old, re.M) or [None, NOW.strftime("%F")])[1]
        open(NOTE, "w").write(
            "---\ntitle: Releases\ncreated: %s\nupdated: %s\ntype: system\ntags: [system]\n---\n\n# Releases\n\n"
            "Written by `system/bin/releases.py` every 30 minutes from GitHub: a service is unreleased when its "
            "`dev` branch is ahead of `master`. Home embeds the section below. Don't edit it by hand.\n\n"
            "## Unreleased\n%s\n" % (created, NOW.strftime("%F"), body))
    if any(r.get("error") for r in results):
        log("errors: %s" % "; ".join("%s %s" % (r["repo"], r["error"]) for r in results if r.get("error")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
