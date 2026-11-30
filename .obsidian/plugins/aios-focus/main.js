/* aios focus: the Eisenhower grid on Home, drawn as pins.

   system/bin/focus.py works out where each item belongs and writes system/focus.json
   (x = urgency, y = importance, both 0 to 1) and a plain-callout version into
   system/focus.md. This plugin finds that callout wherever it is rendered and replaces it
   with a grid: hover a pin to read it, click to open it, drag to move it, double-click to
   put it back, "Refresh" to run the updater now, "Done" on its card to take it off the board ("N done" in the header lists
   those, each with "Bring back"). Moves and dones are kept in
   system/focus-overrides.json and win over the rules until the item goes away. Plain JavaScript, no build step, no network. */
const { Plugin, Notice } = require("obsidian");

const DATA = "system/focus.json";
const OVERRIDES = "system/focus-overrides.json";
/* One file per day, written by focus.py and frozen when the day ends. The arrows beside the
   date step back through them: the same grid, read-only, with a green ring on what was done
   that day. A code block of type aios-focus holding a date draws that day's grid anywhere,
   which is how each daily note shows its own. */
const DAYS = "system/focus";
const localDay = (d) => {
  d = d || new Date();
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
};
const QUADRANTS = [
  { cls: "do", title: "Do now", sub: "urgent and important" },
  { cls: "plan", title: "Plan", sub: "important, not urgent" },
  { cls: "quick", title: "Quick or hand off", sub: "urgent, not important" },
  { cls: "ignore", title: "Ignore for now", sub: "neither" },
];
const KINDS = { rush: "Brief: rush", reply: "Brief: reply", promise: "Promise", issue: "Linear", branch: "Branch", review: "Review" };
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/* Pins that share a spot are fanned out so every one can be seen, without leaving their
   quadrant. This is worked out from the calculated positions only, as if the user had moved
   nothing: dragging or closing one pin therefore never shifts another. A pin the user placed
   sits exactly where they put it, overlapping whatever is there. */
function spread(pins, width, height) {
  const gapX = 150 / Math.max(width, 300), gapY = 26 / Math.max(height, 200);
  const side = (v) => (v >= 0.5 ? [0.53, 0.97] : [0.03, 0.47]);
  for (let pass = 0; pass < 60; pass++) {
    let moved = false;
    for (let i = 0; i < pins.length; i++) {
      for (let j = i + 1; j < pins.length; j++) {
        const a = pins[i], b = pins[j];
        if (Math.abs(a.px - b.px) >= gapX || Math.abs(a.py - b.py) >= gapY) continue;
        const push = (gapY - Math.abs(a.py - b.py)) / 2 + 0.002;
        const dir = a.py === b.py ? (i % 2 ? 1 : -1) : Math.sign(a.py - b.py);
        a.py = clamp(a.py + dir * push, ...side(a.y));
        b.py = clamp(b.py - dir * push, ...side(b.y));
        moved = true;
      }
    }
    if (!moved) break;
  }
  /* Out of room top to bottom: start a second column, away from the centre line where the space is. */
  for (let i = 0; i < pins.length; i++) {
    for (let j = i + 1; j < pins.length; j++) {
      const a = pins[i], b = pins[j];
      if (Math.abs(a.px - b.px) < gapX / 3 && Math.abs(a.py - b.py) < gapY * 0.8) {
        b.px = clamp(b.px + (b.x >= 0.5 ? 1 : -1) * gapX * 0.95, ...side(b.x));
      }
    }
  }
}

function markdownish(parent, text) {
  /* Bold and code only; everything else is shown as written. No HTML is ever parsed. */
  String(text).split(/(\*\*[^*]+\*\*|`[^`]+`)/).forEach((part) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) parent.createEl("strong", { text: part.slice(2, -2) });
    else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) parent.createEl("code", { text: part.slice(1, -1) });
    else if (part) parent.appendText(part);
  });
}

function renderGrid(host, data, overrides, api, view) {
  host.empty();
  host.addClass("aios-focus");
  view = view || {};
  const frozen = !!view.snapshot;   /* a past day: nothing can be changed, done pins stay visible */
  host.toggleClass("is-snapshot", frozen);
  const items = (data && data.items) || [];
  if (frozen) {
    /* A snapshot carries the user's moves inside each item. */
    overrides = {};
    items.forEach((it) => { if (typeof it.ox === "number" && typeof it.oy === "number") overrides[it.id] = { x: it.ox, y: it.oy }; });
  }
  const live = new Set(items.map((i) => i.id));
  const today = localDay();
  /* On the live board Done hides an item. A branch comes back by itself if it is worked on after that day. */
  const isDone = (it) => {
    if (frozen) return false;
    const o = overrides[it.id];
    if (o && o.done && !(it.touched && it.touched > o.done)) return true;
    /* The updater saw it finished (replied to, reviewed, issue closed), unless the user brought it back since. */
    return !!it.auto && !(o && o.undone && o.undone >= it.auto.date);
  };
  const byUpdater = (it) => { const o = overrides[it.id]; return !!it.auto && !(o && o.done); };
  const all = items.map((it) => {
    const x = clamp(it.x, 0.03, 0.97), y = clamp(it.y, 0.03, 0.97);
    return { it, moved: false, x, y, px: x, py: y };
  });
  const nDone = all.filter((p) => isDone(p.it)).length;

  const head = host.createDiv({ cls: "aios-focus-head" });
  const date = data && data.date ? new Date(data.date + "T12:00:00") : null;
  const days = view.days || [];
  const shown = (data && data.date) || today;
  const earlier = days.filter((d) => d < shown), later = days.filter((d) => d > shown && d < today);
  const step = (label, to, title) => {
    const a = head.createEl("a", { cls: "aios-focus-step" + (to ? "" : " is-off"), text: label, attr: { title } });
    if (to) a.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); api.day(to); });
  };
  if (view.nav) step("‹", earlier[earlier.length - 1], "The day before");
  head.createSpan({
    cls: "aios-focus-date",
    text: date ? date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) : "Focus",
  });
  if (view.nav) step("›", frozen ? (later[0] || "today") : "", "The day after");
  if (frozen) {
    const nd = items.filter((i) => i.done).length;
    head.createSpan({ cls: "aios-focus-note is-plain", text: `end of day · ${nd} done · ${items.length - nd} open` });
    if (view.nav) {
      const back = head.createEl("a", { cls: "aios-focus-reset", text: "back to today" });
      back.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); api.day("today"); });
    }
  } else {
    ((data && data.notes) || []).forEach((n) => head.createSpan({ cls: "aios-focus-note", text: n }));
  }
  const nMoved = all.filter((p) => !isDone(p.it) && overrides[p.it.id] && typeof overrides[p.it.id].x === "number").length;
  /* Drop entries for items that have gone, but remember a Done for 30 days so the brief does not bring it back. */
  const keep = () => {
    const next = {};
    const cutoff = new Date(Date.now() - 30 * 86400000).toISOString().slice(0, 10);
    Object.keys(overrides).forEach((k) => {
      if (live.has(k) || (overrides[k] && overrides[k].done && overrides[k].done >= cutoff)) next[k] = overrides[k];
    });
    return next;
  };
  if (!nDone) delete host.dataset.showDone;
  if (!frozen && view.canRefresh) {
    /* Runs the updater now instead of waiting for its next half-hourly turn. */
    const at = data && data.generated ? String(data.generated).slice(11) : "";
    const go = head.createEl("a", {
      cls: "aios-focus-refresh" + (view.busy ? " is-busy" : ""),
      text: view.busy ? "Refreshing…" : "↻ Refresh",
      attr: { title: (at ? `Board last rebuilt ${at}. ` : "") + "Check Slack, GitHub and Linear now and tick off what is done. Takes a minute or two." },
    });
    if (!view.busy) go.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); api.update(); });
  }
  if (!frozen && (nMoved || nDone)) {
    const tools = head.createSpan({ cls: "aios-focus-reset" });
    if (nDone) {
      const open = host.dataset.showDone === "1";
      const toggle = tools.createEl("a", { text: `${nDone} done ${open ? "▴" : "▾"}`, attr: { title: "Show what you marked done, to bring one back" } });
      toggle.addEventListener("click", (e) => {
        e.preventDefault(); e.stopPropagation();
        if (open) delete host.dataset.showDone; else host.dataset.showDone = "1";
        api.refresh();
      });
    }
    if (nMoved) tools.createSpan({ text: `${nMoved} moved` });
    const reset = tools.createEl("a", { text: "undo all", attr: { title: "Put every pin back and bring back everything marked done" } });
    reset.addEventListener("click", (e) => {
      e.preventDefault(); e.stopPropagation();
      delete host.dataset.showDone;
      /* Everything back, including what the updater closed: those need an explicit overrule to return. */
      const next = {};
      all.forEach((p) => { if (p.it.auto) next[p.it.id] = { undone: today, label: p.it.label }; });
      api.save(next);
    });
  }
  if (nDone && host.dataset.showDone === "1") {
    const list = host.createDiv({ cls: "aios-focus-done-list" });
    all.filter((p) => isDone(p.it)).forEach((p) => {
      const row = list.createDiv({ cls: "aios-focus-done-row aios-focus-kind-" + p.it.kind });
      row.createSpan({ cls: "aios-focus-dot" });
      const auto = byUpdater(p.it);
      const text = row.createSpan({ cls: "aios-focus-done-text" });
      if (auto) text.createSpan({ cls: "aios-focus-done-why", text: `auto · ${p.it.auto.why || "done"} · ` });
      markdownish(text, p.it.text);
      const back = row.createEl("a", { text: "Bring back", attr: { title: auto ? "The updater got this wrong: put it back and leave it alone" : "Put it back on the board" } });
      back.addEventListener("click", (e) => {
        e.preventDefault(); e.stopPropagation();
        const next = keep();
        const o = Object.assign({}, next[p.it.id]);
        delete o.done;
        /* Overrule the updater: it will not close this item again. */
        if (p.it.auto) o.undone = today;
        /* A pin that was also moved goes back to where the user had put it. */
        if (o.undone || (typeof o.x === "number" && typeof o.y === "number")) next[p.it.id] = o; else delete next[p.it.id];
        api.save(next);
      });
    });
  }

  const board = host.createDiv({ cls: "aios-focus-board" });
  QUADRANTS.forEach((q) => {
    const cell = board.createDiv({ cls: "aios-focus-quad aios-focus-" + q.cls });
    cell.createDiv({ cls: "aios-focus-quad-title", text: q.title });
    cell.createDiv({ cls: "aios-focus-quad-sub", text: q.sub });
  });
  board.createDiv({ cls: "aios-focus-axis aios-focus-axis-x", text: "← more urgent" });
  board.createDiv({ cls: "aios-focus-axis aios-focus-axis-y", text: "more important →" });

  /* Pins live on a layer inset from the edges, which keeps them clear of the quadrant titles. */
  const layer = board.createDiv({ cls: "aios-focus-pins" });
  const rect = layer.getBoundingClientRect();
  spread(all, rect.width || 900, rect.height || 380);
  const pins = all.filter((p) => !isDone(p.it));
  pins.forEach((p) => {
    const o = overrides[p.it.id];
    if (o && typeof o.x === "number" && typeof o.y === "number") {
      p.moved = true;
      p.px = p.x = clamp(o.x, 0.03, 0.97);
      p.py = p.y = clamp(o.y, 0.03, 0.97);
    }
  });

  /* Urgent sits on the left, as in the usual drawing of the matrix. */
  const place = (el, p) => {
    el.style.left = (1 - p.px) * 100 + "%";
    el.style.top = (1 - p.py) * 100 + "%";
    el.toggleClass("aios-focus-flip-x", p.px < 0.4);
    el.toggleClass("aios-focus-flip-y", p.py < 0.45);
    /* Labels run to the right; turn them round where that would cross the centre line or the edge. */
    el.toggleClass("aios-focus-label-left", p.px < 0.16 || (p.px >= 0.5 && p.px < 0.66));
  };

  pins.forEach((p) => {
    const it = p.it;
    const wasDone = frozen && !!it.done;
    const pin = layer.createDiv({ cls: "aios-focus-pin aios-focus-kind-" + it.kind + (p.moved ? " is-moved" : "") + (wasDone ? " is-done" : "") });
    pin.createDiv({ cls: "aios-focus-dot" });
    pin.createDiv({ cls: "aios-focus-label", text: it.label });
    const tip = pin.createDiv({ cls: "aios-focus-tip" });
    tip.createDiv({ cls: "aios-focus-tip-kind", text: KINDS[it.kind] || it.kind });
    markdownish(tip.createDiv({ cls: "aios-focus-tip-text" }), it.text);
    tip.createDiv({ cls: "aios-focus-tip-why", text: it.why + (p.moved ? " · moved by you" : "") });
    if (wasDone) tip.createDiv({ cls: "aios-focus-tip-done", text: it.done === "closed" ? "✓ Closed during the day" : it.done === "auto" ? `✓ ${it.done_why || "Done"} (seen by the updater)` : "✓ Marked done" });
    const actions = tip.createDiv({ cls: "aios-focus-tip-actions" });
    if (it.link || it.wiki) {
      const open = actions.createEl("a", { text: it.wiki ? "Open task note" : it.kind === "issue" ? "Open in Linear" : it.kind === "review" ? "Open on GitHub" : "Open in Slack" });
      open.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); api.open(it); });
    }
    place(pin, p);
    pin.addEventListener("click", (e) => e.stopPropagation());
    if (frozen) {
      /* A past day is a record: it can be read and opened, not changed. */
      pin.querySelector(".aios-focus-dot").addEventListener("click", () => api.open(it));
      return;
    }
    const done = actions.createEl("a", { text: "Done", attr: { title: "Take this off the board" } });
    done.addEventListener("click", (e) => {
      e.preventDefault(); e.stopPropagation();
      const next = keep();
      next[it.id] = Object.assign({}, next[it.id], { done: today, label: it.label });
      api.save(next);
    });
    if (p.moved) {
      const back = actions.createEl("a", { text: "Put back" });
      back.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); putBack(); });
    }
    actions.createSpan({ cls: "aios-focus-hint", text: "drag to move" });

    const putBack = () => { const next = keep(); delete next[it.id]; api.save(next); };
    const stopDown = (el) => el.addEventListener("pointerdown", (e) => e.stopPropagation());
    stopDown(tip);

    let drag = null, clickTimer = 0;
    const handle = pin.querySelector(".aios-focus-dot");
    const start = (e) => {
      if (e.button !== undefined && e.button !== 0) return;
      e.preventDefault(); e.stopPropagation();
      drag = { x: e.clientX, y: e.clientY, far: false, box: layer.getBoundingClientRect() };
      try { pin.setPointerCapture(e.pointerId); } catch (_) {}
    };
    handle.addEventListener("pointerdown", start);
    pin.querySelector(".aios-focus-label").addEventListener("pointerdown", start);
    pin.addEventListener("pointermove", (e) => {
      if (!drag) return;
      if (!drag.far && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 5) return;
      drag.far = true;
      pin.addClass("is-dragging");
      p.px = clamp(1 - (e.clientX - drag.box.left) / drag.box.width, 0.03, 0.97);
      p.py = clamp(1 - (e.clientY - drag.box.top) / drag.box.height, 0.03, 0.97);
      place(pin, p);
    });
    const end = (e) => {
      if (!drag) return;
      const was = drag; drag = null;
      pin.removeClass("is-dragging");
      try { pin.releasePointerCapture(e.pointerId); } catch (_) {}
      if (e.type === "pointercancel") { api.refresh(); return; }
      if (!was.far) {
        /* A click opens the item, unless it turns out to be the first half of a double-click. */
        window.clearTimeout(clickTimer);
        clickTimer = window.setTimeout(() => api.open(it), 280);
        return;
      }
      const next = keep();
      next[it.id] = { x: Math.round(p.px * 1000) / 1000, y: Math.round(p.py * 1000) / 1000, moved: today, label: it.label };
      api.save(next);
    };
    pin.addEventListener("pointerup", end);
    pin.addEventListener("pointercancel", end);
    pin.addEventListener("dblclick", (e) => {
      e.preventDefault(); e.stopPropagation();
      window.clearTimeout(clickTimer);
      if (p.moved) putBack();
    });
  });

  if (!pins.length) board.createDiv({ cls: "aios-focus-empty", text: frozen ? "Nothing was on the board." : "Nothing needs you right now." });

  const foot = host.createDiv({ cls: "aios-focus-foot" });
  const counts = Object.entries((data && data.counts) || {}).filter(([, v]) => v).sort((a, b) => b[1] - a[1]);
  if (counts.length) foot.createSpan({ text: "Not shown: " + counts.map(([k, v]) => `${v} ${k}`).join(" · ") });
  const legend = foot.createSpan({ cls: "aios-focus-legend" });
  [...new Set(items.map((i) => i.kind))].forEach((k) => {
    const item = legend.createSpan({ cls: "aios-focus-legend-item aios-focus-kind-" + k });
    item.createSpan({ cls: "aios-focus-dot" });
    item.appendText(KINDS[k] || k);
  });
  if (frozen && items.some((i) => i.done)) {
    const item = legend.createSpan({ cls: "aios-focus-legend-item is-done" });
    item.createSpan({ cls: "aios-focus-dot" });
    item.appendText("Done");
  }
}

class AiosFocusPlugin extends Plugin {
  async onload() {
    this.hosts = new Set();
    this.registerMarkdownPostProcessor((el) => {
      const callouts = el.matches && el.matches('.callout[data-callout="eisenhower"]')
        ? [el] : Array.from(el.querySelectorAll('.callout[data-callout="eisenhower"]'));
      callouts.forEach((callout) => {
        if (callout.closest(".aios-focus")) return;
        const host = createDiv();
        callout.replaceWith(host);
        this.hosts.add(host);
        this.draw(host);
      });
    });
    /* ```aios-focus  +  a date: that day's grid, read-only. Daily notes carry one. */
    this.registerMarkdownCodeBlockProcessor("aios-focus", (source, el) => {
      const day = (String(source).match(/\d{4}-\d\d-\d\d/) || [""])[0];
      const host = el.createDiv();
      host.dataset.day = day || "today";
      host.dataset.fixed = "1";
      this.hosts.add(host);
      this.draw(host);
    });
    const changed = (file) => {
      if (file && (file.path === DATA || file.path === OVERRIDES || file.path.startsWith(DAYS + "/"))) this.refresh();
    };
    this.registerEvent(this.app.vault.on("modify", changed));
    this.registerEvent(this.app.vault.on("create", changed));
    this.registerEvent(this.app.workspace.on("resize", () => this.refresh()));
  }

  async readJson(path) {
    try {
      if (!(await this.app.vault.adapter.exists(path))) return null;
      return JSON.parse(await this.app.vault.adapter.read(path));
    } catch (e) {
      return null;
    }
  }

  async listDays() {
    try {
      const found = await this.app.vault.adapter.list(DAYS);
      return found.files.map((f) => (f.match(/(\d{4}-\d\d-\d\d)\.json$/) || [])[1]).filter(Boolean).sort();
    } catch (e) {
      return [];
    }
  }

  async draw(host) {
    const today = localDay();
    const fixed = host.dataset.fixed === "1";
    let day = host.dataset.day || "today";
    if (day >= today) day = "today";
    const past = day !== "today";
    const data = await this.readJson(past ? `${DAYS}/${day}.json` : DATA);
    const overrides = past ? {} : (await this.readJson(OVERRIDES)) || {};
    if (!data) {
      host.empty();
      host.addClass("aios-focus");
      host.createDiv({ cls: "aios-focus-empty", text: past ? `No focus snapshot was kept for ${day}.` : "No focus data yet. Run system/bin/focus.py." });
      return;
    }
    const view = { snapshot: past, nav: !fixed, days: fixed ? [] : await this.listDays(),
                   canRefresh: !fixed && !past, busy: !!this.updating };
    /* Wait until the pane has a size, so pins that share a spot are fanned out correctly. */
    const go = () => renderGrid(host, data, overrides, {
      day: (to) => { host.dataset.day = to; delete host.dataset.showDone; this.draw(host); },
      update: () => this.runUpdater(),
      open: (it) => {
        if (it.wiki) this.app.workspace.openLinkText(it.wiki, "", false);
        else if (it.link) window.open(it.link);
      },
      save: async (next) => {
        try {
          await this.app.vault.adapter.write(OVERRIDES, JSON.stringify(next, null, 1) + "\n");
        } catch (e) {
          new Notice("aios focus: could not save the move");
        }
        this.refresh();
      },
      refresh: () => this.refresh(),
    }, view);
    if (host.isConnected) go(); else window.setTimeout(go, 50);
  }

  /* The Refresh button: run system/bin/updater.py --force, the same job launchd runs every 30 minutes. */
  runUpdater() {
    if (this.updating) return;
    let cp = null, base = null;
    try {
      cp = require("child_process");
      base = this.app.vault.adapter.getBasePath();
    } catch (e) {
      cp = null;
    }
    if (!cp || !base) {
      new Notice("aios focus: Refresh only works in the desktop app");
      return;
    }
    this.updating = true;
    this.refresh();
    cp.execFile("/usr/bin/python3", [base + "/system/bin/updater.py", "--force"], { timeout: 15 * 60 * 1000 }, (err) => {
      this.updating = false;
      if (err && err.code === 3) new Notice("aios: an update was already running; the board will change when it finishes");
      else if (err) new Notice("aios: the update failed. See system/logs/updater.log");
      else new Notice("aios: board updated");
      this.refresh();
    });
  }

  refresh() {
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => {
      this.hosts.forEach((host) => {
        if (!host.isConnected) this.hosts.delete(host);
        else if (!host.querySelector(".is-dragging")) this.draw(host);
      });
    }, 80);
  }

  onunload() {
    window.clearTimeout(this.timer);
  }
}

module.exports = AiosFocusPlugin;
module.exports.renderGrid = renderGrid;
