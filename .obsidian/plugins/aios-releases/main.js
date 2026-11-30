/* aios releases: the Unreleased section on Home, one full-width row per service.

   system/bin/releases.py asks GitHub which services have changes in dev that prod does not
   have and which pull requests are open on each, and writes system/releases.json plus a plain
   list inside an [!unreleased] callout in system/releases.md. This plugin finds that callout
   wherever it is rendered and replaces it with every service in alphabetical order:

     a service with changes waiting   a card: what is waiting and since when, the version in
                                      prod and the one on staging
     a service with nothing to release a slim row
     every row                        its open pull request count, and icon buttons for the
                                      release workflow, the compare page and the repo's Actions
     under the services               the user's pull requests, and the ones waiting on their review,
                                      in any other repo

   A row with open pull requests opens to list them, split into the ones the user opened and the
   ones others opened, each with its review state, checks and comments as GitHub shows them.

   Which services are unreleased is refreshed every 30 minutes by the updater, and at once by
   the refresh icon. The pull request statuses are refreshed every 30 seconds, but only while
   this section is actually on screen in a visible Obsidian window: one small GitHub call
   (releases.py --prs), slowed to every five minutes if GitHub's hourly allowance runs low.
   The list is only redrawn when something changed. Read only: every button just opens a
   GitHub page.
   Plain JavaScript, no build step. */
const { Plugin, Notice, setIcon } = require("obsidian");

const DATA = "system/releases.json";
const TYPE = /^(feat|fix|perf|refactor|chore|build|docs|ci|test|style|revert)(\([^)]*\))?!?:\s*/;
const POLL_SECONDS = 30;          /* pull request statuses, while the section is on screen */
const SLOW_POLL_SECONDS = 300;    /* the same, when GitHub's hourly allowance is running low */
const LOW_ALLOWANCE = 800;

let PREFIX = "";
const short = (name) => (PREFIX && name.startsWith(PREFIX) ? name.slice(PREFIX.length) : name);

function since(s) {
  if (!s.since) return "";
  const d = new Date(s.since + "T12:00:00");
  if (d.toDateString() === new Date().toDateString()) return "since today";
  return "since " + d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

function ago(stamp) {
  if (!stamp) return "";
  const then = new Date(stamp.length <= 10 ? stamp + "T12:00:00" : stamp + (stamp.endsWith("Z") ? "" : "Z"));
  const mins = Math.max(0, (Date.now() - then.getTime()) / 60000);
  if (mins < 60) return `${Math.max(1, Math.round(mins))}m`;
  if (mins < 60 * 24) return `${Math.round(mins / 60)}h`;
  return `${Math.round(mins / (60 * 24))}d`;
}

function icon(parent, name, cls) {
  const el = parent.createSpan({ cls: "aios-rel-ico" + (cls ? " " + cls : "") });
  try { setIcon(el, name); } catch (e) { /* leave it empty */ }
  return el;
}

/* An icon button. The label is what a pointer resting on it, or a screen reader, is told. */
function iconButton(parent, name, label, url, cls) {
  const a = parent.createEl("a", { cls: "aios-rel-btn" + (cls ? " " + cls : ""), attr: { href: url, "aria-label": label } });
  try { setIcon(a, name); } catch (e) { /* fall through to the letter below */ }
  if (!a.firstChild) a.setText(label.slice(0, 1));
  a.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); window.open(url); });
  return a;
}

/* One status pill on a pull request line: an icon, a word, a colour. */
function pill(parent, kind, name, text, label) {
  const p = parent.createSpan({ cls: "aios-rel-pill is-" + kind, attr: { "aria-label": label || text } });
  icon(p, name);
  if (text) p.createSpan({ text });
  return p;
}

function pullRequest(parent, pr) {
  const row = parent.createEl("a", { cls: "aios-rel-pr" + (pr.draft ? " is-draft" : ""), attr: { href: pr.url } });
  row.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); window.open(pr.url); });
  icon(row, "git-pull-request", "aios-rel-pr-ico");
  const title = row.createSpan({ cls: "aios-rel-pr-title", attr: { "aria-label": pr.title } });
  title.createSpan({ cls: "aios-rel-pr-num", text: "#" + pr.number });
  title.appendText(" " + pr.title);
  const tags = row.createSpan({ cls: "aios-rel-pr-tags" });
  /* Outside the services a pull request has no row to say where it lives, so it says so itself. */
  if (pr.repo) tags.createSpan({ cls: "aios-rel-pr-repo", text: short(pr.repo.split("/").pop()), attr: { "aria-label": pr.repo } });
  if (!pr.mine) tags.createSpan({ cls: "aios-rel-pr-by", text: pr.author });
  if (pr.draft) tags.createSpan({ cls: "aios-rel-tag", text: "Draft" });
  if (pr.asked_me) {
    tags.createSpan({
      /* Asked of the user themselves is their to do; asked of a team they are in may be picked up by anyone on it. */
      cls: "aios-rel-tag " + (pr.asked_team ? "is-team" : "is-ask"),
      text: pr.asked_team ? `Team review: ${pr.asked_team}` : "Review requested",
      attr: { "aria-label": pr.asked_team ? `Review requested from your team ${pr.asked_team}` : "Your review is requested" },
    });
  }
  else if (!pr.mine && pr.my_review) {
    tags.createSpan({ cls: "aios-rel-tag", text: { approved: "You approved", changes: "You asked for changes", commented: "You commented" }[pr.my_review] });
  }
  if (pr.conflicts) tags.createSpan({ cls: "aios-rel-tag is-bad", text: "Conflicts" });

  const status = row.createSpan({ cls: "aios-rel-pr-status" });
  if (pr.review === "approved") pill(status, "good", "check", "Approved", `Approved${pr.approvals > 1 ? " by " + pr.approvals : ""}`);
  else if (pr.review === "changes") pill(status, "bad", "x", "Changes requested");
  else if (pr.review === "required") pill(status, "wait", "eye", "Review required");
  else pill(status, "none", "eye", "No review");

  const total = pr.passed + pr.failed + pr.running;
  if (pr.checks === "passing") pill(status, "good", "check", `${pr.passed}`, `All ${pr.passed} checks passed`);
  else if (pr.checks === "failing") pill(status, "bad", "x", `${pr.failed || ""}`.trim(), `${pr.failed || "Some"} of ${total} checks failed`);
  else if (pr.checks === "pending") pill(status, "wait", "clock", `${pr.running || ""}`.trim(), `${pr.running || "Some"} of ${total} checks still running`);
  else pill(status, "none", "minus", "", "No checks");

  pill(status, pr.unresolved ? "wait" : "none", "message-square", `${pr.comments}`,
    `${pr.comments} comment${pr.comments === 1 ? "" : "s"}${pr.unresolved ? `, ${pr.unresolved} unresolved` : ""}`);
  status.createSpan({ cls: "aios-rel-pr-age", text: ago(pr.updated), attr: { "aria-label": `Opened ${pr.created}, last updated ${pr.updated.replace("T", " ")}` } });
}

function renderReleases(host, data, api, state) {
  api = api || {};
  state = state || { open: new Set(), busy: false };
  host.empty();
  host.addClass("aios-rel");
  const stale = (data && data.stale_days) || 5;
  /* Every service, always in the same alphabetical order, so each one is where the user expects it. */
  const all = ((data && data.services) || []).slice().sort((a, b) => short(a.name).localeCompare(short(b.name)));
  const waiting = all.filter((s) => s.state === "waiting");
  const prs = all.reduce((n, s) => n + (s.prs || []).length, 0);
  const mine = all.reduce((n, s) => n + (s.prs || []).filter((p) => p.mine).length, 0)
    + ((data && data.elsewhere) || []).filter((p) => p.mine).length;

  const head = host.createDiv({ cls: "aios-rel-head" });
  head.createSpan({
    cls: "aios-rel-count" + (waiting.length ? "" : " is-clear"),
    text: waiting.length ? `${waiting.length} of ${all.length} services waiting to go to prod` : `All ${all.length} services are released`,
  });
  if (data && data.prs_known) head.createSpan({ cls: "aios-rel-total", text: `${prs} open PR${prs === 1 ? "" : "s"} · ${mine} yours` });
  if (data && (data.prs_checked || data.checked)) {
    const prsAt = String(data.prs_checked || "").slice(11), allAt = String(data.checked || "").slice(11);
    head.createSpan({
      cls: "aios-rel-checked",
      text: prsAt ? `PRs ${prsAt}` : `checked ${allAt}`,
      attr: { "aria-label": `Pull requests checked ${prsAt || allAt}, every ${POLL_SECONDS} seconds while this is on screen. Releases checked ${allAt}, every 30 minutes.` },
    });
  }
  if (api.update) {
    const again = head.createEl("a", { cls: "aios-rel-btn aios-rel-again" + (state.busy ? " is-busy" : ""), attr: { "aria-label": state.busy ? "Asking GitHub…" : "Ask GitHub again now" } });
    try { setIcon(again, "refresh-cw"); } catch (e) { again.setText("↻"); }
    if (!state.busy) again.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); api.update(); });
  }

  const list = host.createDiv({ cls: "aios-rel-list" });
  all.forEach((s) => {
    const pulls = s.prs || [];
    const isOpen = state.open.has(s.name) && pulls.length > 0;
    const isWaiting = s.state === "waiting";
    const late = isWaiting && (s.days || 0) > stale;
    const card = list.createDiv({
      cls: "aios-rel-row " + (isWaiting ? "aios-rel-card" : "aios-rel-slim is-" + s.state) + (late ? " is-late" : "") + (isOpen ? " is-open" : ""),
    });
    const line = card.createDiv({ cls: "aios-rel-line" });
    const toggle = (e) => {
      if (!pulls.length) return;
      e.preventDefault(); e.stopPropagation();
      if (state.open.has(s.name)) state.open.delete(s.name); else state.open.add(s.name);
      if (api.toggled) api.toggled(state.open.has(s.name)); else renderReleases(host, data, api, state);
    };
    if (pulls.length) {
      line.addClass("can-open");
      line.addEventListener("click", toggle);
    }
    const chev = line.createSpan({ cls: "aios-rel-chev" + (pulls.length ? "" : " is-none") });
    try { setIcon(chev, isOpen ? "chevron-down" : "chevron-right"); } catch (e) { chev.setText(isOpen ? "▾" : "▸"); }

    const openRepo = (el) => el.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); window.open(s.web); });
    if (isWaiting) {
      const id = line.createDiv({ cls: "aios-rel-id" });
      const top = id.createDiv({ cls: "aios-rel-top" });
      openRepo(top.createEl("a", { cls: "aios-rel-name", text: short(s.name), attr: { href: s.web, "aria-label": s.repo } }));
      top.createSpan({ cls: "aios-rel-badge", text: `${s.changes} change${s.changes === 1 ? "" : "s"}` });
      const meta = id.createDiv({ cls: "aios-rel-meta" });
      meta.createSpan({ cls: "aios-rel-since", text: since(s) + (s.days > 1 ? ` · ${s.days} working days` : "") });
      if (s.prod || s.staging) {
        const v = meta.createSpan({ cls: "aios-rel-versions", attr: { "aria-label": "The version in prod, and the one on staging waiting to follow it" } });
        v.createSpan({ cls: "aios-rel-ver", text: s.prod || "none" });
        v.createSpan({ cls: "aios-rel-arrow", text: "→" });
        v.createSpan({ cls: "aios-rel-ver is-next", text: s.staging || "dev" });
      }
      const changes = line.createEl("ul", { cls: "aios-rel-changes" });
      const shown = (s.titles || []).slice(0, s.changes > 4 ? 3 : 4);
      shown.forEach((t) => {
        const li = changes.createEl("li", { attr: { "aria-label": t } });
        const m = t.match(TYPE);
        if (m) {
          li.createSpan({ cls: "aios-rel-type aios-rel-type-" + m[1], text: m[1] });
          li.appendText(t.slice(m[0].length));
        } else li.appendText(t);
      });
      if (s.changes > shown.length) changes.createEl("li", { cls: "aios-rel-more", text: `and ${s.changes - shown.length} more` });
    } else {
      openRepo(line.createEl("a", { cls: "aios-rel-name", text: short(s.name), attr: { href: s.web, "aria-label": s.repo } }));
      const why = { paperwork: "docs or pipeline only", released: "released", skipped: "not checked", error: "GitHub did not answer" }[s.state] || s.state;
      line.createSpan({ cls: "aios-rel-state", text: why, attr: { "aria-label": s.state === "paperwork" ? "dev differs from prod only in docs or .github files: nothing to release" : s.error || "" } });
    }

    const tools = line.createDiv({ cls: "aios-rel-actions" });
    if (data && data.prs_known) {
      const yours = pulls.filter((p) => p.mine).length;
      const asked = pulls.filter((p) => p.asked_me && !p.asked_team).length;
      const team = pulls.filter((p) => p.asked_team).length;
      const chip = tools.createSpan({
        cls: "aios-rel-prs" + (pulls.length ? "" : " is-none") + (asked ? " is-ask" : ""),
        attr: { "aria-label": pulls.length ? `${pulls.length} open: ${yours} opened by you, ${pulls.length - yours} by others${asked ? `, ${asked} waiting on your review` : ""}${team ? `, ${team} waiting on a team review` : ""}` : "No open pull requests" },
      });
      icon(chip, "git-pull-request");
      chip.createSpan({ text: `${pulls.length}` });
    }
    if (s.release && isWaiting) iconButton(tools, "rocket", "Release: open the Trigger Prod Release workflow", s.release, "is-primary");
    if (s.compare) iconButton(tools, "git-compare", "Compare dev with prod", s.compare);
    iconButton(tools, "play", "Open GitHub Actions", s.actions);

    if (isOpen) {
      const panel = card.createDiv({ cls: "aios-rel-panel" });
      [["Opened by me", pulls.filter((p) => p.mine)], ["Opened by others", pulls.filter((p) => !p.mine)]].forEach(([label, group]) => {
        if (!group.length) return;
        panel.createDiv({ cls: "aios-rel-group", text: `${label} (${group.length})` });
        group.forEach((pr) => pullRequest(panel, pr));
      });
    }
  });

  /* Under the services: The user's pull requests, and the ones waiting on their review, in any other repo. */
  const other = (data && data.elsewhere) || [];
  if (data && data.prs_known) {
    const box = host.createDiv({ cls: "aios-rel-else" });
    const asked = other.filter((p) => !p.mine && !p.asked_team);
    const team = other.filter((p) => !p.mine && p.asked_team);
    box.createDiv({ cls: "aios-rel-else-head", text: other.length ? `In other repos: ${other.length} pull request${other.length === 1 ? "" : "s"}` : "In other repos: nothing open of yours, nothing waiting on your review" });
    if (other.length) {
      const panel = box.createDiv({ cls: "aios-rel-row aios-rel-panel aios-rel-else-panel" });
      [["Opened by me", other.filter((p) => p.mine)], ["Waiting on my review", asked], ["Waiting on a team review", team]].forEach(([label, group]) => {
        if (!group.length) return;
        panel.createDiv({ cls: "aios-rel-group", text: `${label} (${group.length})` });
        group.forEach((pr) => pullRequest(panel, pr));
      });
    }
  }
}

class AiosReleasesPlugin extends Plugin {
  async onload() {
    this.hosts = new Set();
    this.state = { open: new Set(), busy: false };
    try {
      JSON.parse(window.localStorage.getItem("aios-releases-open") || "[]").forEach((n) => this.state.open.add(n));
    } catch (e) { /* start with everything closed */ }
    this.registerMarkdownPostProcessor((el) => {
      const found = el.matches && el.matches('.callout[data-callout="unreleased"]')
        ? [el] : Array.from(el.querySelectorAll('.callout[data-callout="unreleased"]'));
      found.forEach((callout) => {
        if (callout.closest(".aios-rel")) return;
        const host = createDiv();
        /* Keep the plain list until the data has been read, so nothing flashes empty. */
        callout.after(host);
        this.hosts.add(host);
        this.draw(host, callout);
      });
    });
    const changed = (file) => { if (file && file.path === DATA) this.refresh(); };
    this.registerEvent(this.app.vault.on("modify", changed));
    this.registerEvent(this.app.vault.on("create", changed));
    /* Pull request statuses: every half minute, and straight away when the user comes back to the window. */
    this.registerInterval(window.setInterval(() => this.poll(), 5000));
    this.registerDomEvent(document, "visibilitychange", () => this.poll());
  }

  async draw(host, fallback) {
    let data = null;
    try {
      if (await this.app.vault.adapter.exists(DATA)) data = JSON.parse(await this.app.vault.adapter.read(DATA));
    } catch (e) {
      data = null;
    }
    if (!data) return;            /* no data: the plain list from the note stays */
    PREFIX = data.strip_prefix || "";
    if (fallback) fallback.remove();
    this.rateLeft = typeof data.rate_left === "number" ? data.rate_left : null;
    /* Redraw only when something the user can see changed, so a row they are reading does not flicker
       every 30 seconds. Otherwise just move the "checked" time on. */
    const picture = JSON.stringify([data.services, data.elsewhere, data.checked, [...this.state.open], this.state.busy]);
    if (host.dataset.picture === picture && host.firstChild) {
      const at = host.querySelector(".aios-rel-checked");
      if (at && data.prs_checked) at.setText("PRs " + String(data.prs_checked).slice(11));
      return;
    }
    host.dataset.picture = picture;
    renderReleases(host, data, {
      update: () => this.runReleases([]),
      toggled: () => {
        try { window.localStorage.setItem("aios-releases-open", JSON.stringify([...this.state.open])); } catch (e) { /* not kept */ }
        this.refresh();
      },
    }, this.state);
  }

  /* Is the section in front of the user right now? Only then is it worth asking GitHub. */
  onScreen() {
    if (document.visibilityState !== "visible") return false;
    for (const host of this.hosts) {
      if (!host.isConnected || host.offsetParent === null) continue;
      const r = host.getBoundingClientRect();
      if (r.bottom > 0 && r.top < window.innerHeight) return true;
    }
    return false;
  }

  poll() {
    if (!this.onScreen()) return;
    const every = this.rateLeft !== null && this.rateLeft < LOW_ALLOWANCE ? SLOW_POLL_SECONDS : POLL_SECONDS;
    if (Date.now() - (this.lastPoll || 0) < (every - 1) * 1000) return;
    this.lastPoll = Date.now();
    this.runReleases(["--prs"]);
  }

  /* Run system/bin/releases.py now. With ["--prs"] it is the quiet half-minute poll: pull requests
     only, no spinner, no notices. With [] it is the full check behind the refresh icon. */
  runReleases(args) {
    const quiet = args.length > 0;
    if (this.state.busy || this.polling) return;
    let cp = null, base = null;
    try {
      cp = require("child_process");
      base = this.app.vault.adapter.getBasePath();
    } catch (e) {
      cp = null;
    }
    if (!cp || !base) {
      if (!quiet) new Notice("aios releases: refreshing only works in the desktop app");
      return;
    }
    if (quiet) this.polling = true;
    else { this.state.busy = true; this.refresh(); }
    cp.execFile("/usr/bin/python3", [base + "/system/bin/releases.py"].concat(args), { timeout: quiet ? 60 * 1000 : 3 * 60 * 1000 }, (err) => {
      if (quiet) this.polling = false;
      else {
        this.state.busy = false;
        if (err) new Notice("aios releases: could not ask GitHub. See system/logs/releases.log");
      }
      this.refresh();
    });
  }

  refresh() {
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => {
      this.hosts.forEach((host) => {
        if (!host.isConnected) this.hosts.delete(host);
        else this.draw(host, null);
      });
    }, 80);
  }

  onunload() {
    window.clearTimeout(this.timer);
  }
}

module.exports = AiosReleasesPlugin;
module.exports.renderReleases = renderReleases;
