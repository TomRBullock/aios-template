#!/usr/bin/env python3
"""Close and list task notes (tasks/<repo>--<branch>.md).

Who owns a task's status depends on whether it is tracked in Linear:
  linear  the branch, a commit or the note resolves to an issue key. Linear owns status;
          there is no local close. Finish the issue in Linear and sync marks the note done.
  local   personal repos, workspace folders, opted-out (`linear: none`) and unlinked work
          branches. The note carries a `done` checkbox: tick it in Obsidian or run `close`.
          A closed note reopens by itself when a later session does more work there.

  tasks.py list [query] [--stale]   open tasks, oldest activity last; --stale only the local ones gone quiet
  tasks.py close <slug|query>       tick a local task done
  tasks.py reopen <slug|query>      untick it
  tasks.py tidy [--quiet]           stamp `tracked` and `kind`, add or drop `done`, close local tasks whose
                                    branch is gone, and line `status` up with the tick

Every note has a `kind`: branch (real work), trunk (main, master, dev, detached: a session log,
never "in progress") or workspace (a folder of repos). Only branch notes appear on Home.
Nobody has to tick anything: a local branch task closes itself (`closed: branch-gone`) once its
branch no longer exists locally or on origin, and reopens when a later session works there.
Local tasks untouched for STALE_DAYS drop from Home's "In progress" table into "Stale" until
closed or touched again. Run `tidy` by both session hooks in the background; safe by hand any time.
"""
import glob, os, subprocess, sys
sys.dont_write_bytecode = True  # importing linear.py must not leave __pycache__ in the vault
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import linear  # noqa: E402  (frontmatter helpers and detect(); no network until a command needs it)

STALE_DAYS = 14  # keep in step with system/bases/tasks.base


def notes():
    for path in sorted(glob.glob(os.path.join(linear.VAULT, "tasks", "*.md"))):
        fm, _ = linear.read_fm(path)
        if fm.get("type") == "task":
            yield os.path.basename(path)[:-3], path, fm


def tracking(slug):
    key = linear.detect(slug)
    return ("linear", key) if key not in ("personal", "none", "unlinked") else ("local", key)


def is_open(fm):
    return fm.get("status") != "done" and fm.get("done") != "true"


def branch_gone(fm):
    """True only when the repo is there and the branch is on neither this machine nor origin."""
    path, branch = fm.get("path", ""), fm.get("branch", "")
    if not branch or not os.path.isdir(path):
        return False
    try:
        out = subprocess.run(["git", "-C", path, "for-each-ref", "--format=%(refname)",
                              f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"],
                             capture_output=True, text=True, timeout=5)
    except Exception:
        return False
    return out.returncode == 0 and not out.stdout.strip()


def is_stale(fm, tracked):
    try:
        last = date.fromisoformat(fm.get("updated", ""))
    except ValueError:
        return False
    return tracked == "local" and last < date.today() - timedelta(days=STALE_DAYS)


def tidy_one(slug, path, fm):
    tracked, key = tracking(slug)
    kind = linear.kind_of(slug, fm)
    if tracked == "linear":
        updates = {"tracked": "linear", "kind": kind, "done": None}  # status comes from Linear, nothing to tick
    else:
        done = fm.get("done") == "true" or fm.get("status") == "done"
        updates = {"tracked": "local", "kind": kind, "done": "true" if done else "false"}
        if kind != "branch":
            # Left over from when sync pinned a commit's issue onto a default branch.
            updates.update({k: None for k in fm if k.startswith("linear")})
        elif not done and branch_gone(fm):
            done = True
            updates.update({"done": "true", "closed": "branch-gone"})
        if done:
            updates["status"] = "done"
        elif fm.get("closed"):
            updates["closed"] = None   # reopened by a later session
    if any(fm.get(k) != (v if v is None else str(v)) for k, v in updates.items()):
        linear.set_fm(path, updates)
        return True
    return False


def tidy(quiet=False):
    changed = sum(tidy_one(slug, path, fm) for slug, path, fm in notes())
    if not quiet:
        print(f"{changed} task notes tidied")


def find(query):
    found = list(notes())
    exact = [n for n in found if n[0] == query]
    if exact:
        return exact
    words = query.lower().split()
    return [n for n in found if all(w in (n[0] + " " + n[2].get("title", "")).lower() for w in words)]


def set_done(query, value):
    hits = find(query)
    if value:
        hits = [h for h in hits if is_open(h[2])] or hits
    if len(hits) != 1:
        print(f"{len(hits)} tasks match '{query}'; give more of the slug")
        for slug, _, fm in hits[:15]:
            print(f"  {slug}  [{fm.get('status')}]")
        return 1
    slug, path, fm = hits[0]
    tracked, key = tracking(slug)
    if tracked == "linear":
        print(f"{slug} is tracked in Linear ({key}); its status comes from there. "
              f"Finish or cancel {key} in Linear and the next sync closes the note.")
        return 1
    linear.set_fm(path, {"tracked": "local", "done": "true" if value else "false",
                         "status": "done" if value else "inprogress", "closed": None})
    print(f"{'closed' if value else 'reopened'}: {slug}")
    return 0


def list_(query, stale_only):
    rows = []
    for slug, _, fm in (find(query) if query else notes()):
        if not is_open(fm) or linear.kind_of(slug, fm) != "branch":
            continue
        tracked, key = tracking(slug)
        stale = is_stale(fm, tracked)
        if stale_only and not stale:
            continue
        rows.append((fm.get("updated", ""), slug, key if tracked == "linear" else "local", stale))
    for updated, slug, owner, stale in sorted(rows, reverse=True):
        print(f"{updated}  {owner:<9} {'stale ' if stale else '      '}{slug}")
    print(f"{len(rows)} open" + (f", {sum(r[3] for r in rows)} stale" if not stale_only else ""))


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    cmd, args = argv[0], [a for a in argv[1:] if not a.startswith("--")]
    flags = [a for a in argv[1:] if a.startswith("--")]
    if cmd == "list":
        return list_(" ".join(args), "--stale" in flags)
    if cmd in ("close", "reopen") and args:
        return set_done(" ".join(args), cmd == "close")
    if cmd == "tidy":
        return tidy("--quiet" in flags)
    print(__doc__.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
