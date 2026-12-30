import { h, clear, api, postJSON, trackLine, fmtDate, stat, emptyState } from "./ui.js";
import { controllerReady, onBlend } from "./live.js";
import { toast } from "./app.js";

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function mountPractice(root) {
  let view = null;
  let active = null; // the drill on screen
  let deck = null; // the deck this drill's first counted blend came from: the way back isn't a try
  let last = null; // the latest try, so it can be taken back
  let busy = false;
  let offBlend = null;

  const listEl = h("section", { class: "card" }, h("div", { class: "skeleton" }));
  const drillEl = h("section", { class: "card" }, h("div", { class: "skeleton" }));
  const summaryEl = h("section", { class: "card" });
  const said = h("p", { class: "sr-only", "aria-live": "polite" });

  root.append(
    h("div", { class: "page-head" },
      h("div", {}, h("h1", {}, "Practice"),
        h("p", {}, "A few blends worth drilling, picked from your recent sets. Get each one clean three times in a row."))),
    said,
    h("div", { class: "grid live-grid" }, h("div", { class: "stack" }, drillEl, summaryEl), h("div", { class: "stack" }, listEl)));

  async function load() {
    try {
      view = await api("/api/practice");
    } catch (e) {
      clear(drillEl, emptyState("Couldn't load your practice", e.message));
      clear(listEl);
      return;
    }
    choose(view.drills.find((d) => !d.progress.nailed) || view.drills[0]);
    renderSummary();
  }

  function choose(d) {
    active = d || null;
    deck = null;
    last = null;
    renderList();
    renderDrill();
  }

  function renderList() {
    listEl.hidden = !view.drills.length;
    clear(listEl,
      h("div", { class: "card-head" }, h("h2", {}, "Your drills")),
      h("div", { class: "drill-list" }, view.drills.map((d) => h("button", {
        class: "session-item", type: "button", "aria-current": String(d === active), onclick: () => choose(d),
      },
        h("div", { class: "row" }, h("span", { class: "track-title" }, d.from.title),
          d.progress.nailed ? h("span", { class: "chip chip-good" }, "Nailed")
            : d.progress.tries > 0 && h("span", { class: "chip" }, `${d.progress.streak} of ${view.nailed_at}`)),
        h("div", { class: "meta track-meta" }, `→ ${d.to.title}`)))));
  }

  function renderDrill() {
    if (!active) {
      clear(drillEl, emptyState("Nothing to drill yet", "Play a couple of sets in rekordbox. Blendbook picks blends from what happened in them."));
      return;
    }
    const d = active;
    const p = d.progress;
    const { min_sec: min, max_bass_sec: bass } = view.clean;
    clear(drillEl,
      h("div", { class: "drill-tracks" },
        h("div", {}, h("h3", {}, "From"), trackLine(d.from)),
        h("div", {}, h("h3", {}, "Into"), trackLine(d.to))),
      h("p", { class: "drill-why" }, d.why, " ", d.date && h("a", { class: "text-link small", href: `#sessions/${d.session_id}` }, `See the ${fmtDate(d.date + "T12:00:00", { month: "short", day: "numeric" })} set`)),
      d.mix ? h("div", { class: "banner" }, h("div", {}, h("b", {}, "How to mix it. "), d.mix.text))
        : h("p", { class: "muted small" }, "No mix points for this pair: analyse both tracks in rekordbox with Phrase ticked to get them."),
      h("div", { class: "drill-score" },
        h("div", { class: "tries", role: "img", "aria-label": p.tries ? `${p.clean} clean of ${p.tries}, ${p.streak} in a row` : "No tries yet" },
          Array.from({ length: Math.max(view.nailed_at, p.last.length) }, (_, i) =>
            h("i", { class: p.last[i] == null ? "" : p.last[i] ? "ok" : "miss" }))),
        h("b", {}, p.nailed ? "Nailed it" : p.tries ? `${p.streak} clean in a row` : "No tries yet")),
      h("div", { class: "drill-actions" },
        h("button", { class: "btn btn-primary", type: "button", onclick: () => attempt({ ok: true }) }, "Clean"),
        h("button", { class: "btn", type: "button", onclick: () => attempt({ ok: false }) }, "Not yet"),
        last && h("button", { class: "btn btn-quiet", type: "button", onclick: undo }, "Undo last try")),
      last?.note && h("p", { class: "small", style: { marginTop: "12px" } }, last.note),
      h("p", { class: "muted small", style: { marginTop: "12px" } }, controllerReady()
        ? `Your controller is counting: every blend this way round is a try. Clean means ${min} seconds or longer, with both basses up for ${bass} seconds at most.`
        : ["Mark each try yourself, or ", h("a", { class: "text-link", href: "#live" }, "connect your controller on Live"), " and come back: Blendbook then judges every try."]));
  }

  function renderSummary() {
    const { this_week: now, last_week: before, total } = view.summary;
    summaryEl.hidden = !total;
    if (!total) return;
    const was = (v, unit) => (v == null ? "nothing last week" : `${v}${unit} last week`);
    clear(summaryEl,
      h("div", { class: "card-head" }, h("div", {}, h("h2", {}, "Are you getting better?"), h("p", {}, "The last 7 days against the 7 before."))),
      h("div", { class: "stats" },
        stat("Tries", now.tries, before.tries ? `${before.tries} last week` : "none last week"),
        stat("Clean", now.clean_pct == null ? "—" : `${now.clean_pct}%`, was(before.clean_pct, "%")),
        stat("Days practised", now.days, before.days ? `${before.days} last week` : "none last week"),
        (now.bass_sec != null || before.bass_sec != null)
          && stat("Both basses up", now.bass_sec == null ? "—" : `${now.bass_sec}s`, was(before.bass_sec, "s"))));
  }

  async function attempt(body, note = null) {
    if (!active || busy) return;
    busy = true;
    const d = active;
    try {
      const r = await postJSON("/api/practice/attempt", { from_id: d.from_id, to_id: d.to_id, ...body });
      const justNailed = r.progress.nailed && !d.progress.nailed;
      d.progress = r.progress;
      view.summary = r.summary;
      if (d === active) last = { id: r.id, note };
      said.textContent = `${r.ok ? "Clean" : "Not yet"}. ${r.progress.streak} in a row.`;
      if (justNailed) toast(`Nailed: ${d.from.title} → ${d.to.title}`);
    } catch (e) {
      toast(e.message);
    } finally {
      busy = false;
    }
    redraw();
  }

  async function undo() {
    if (!last) return; // a double click: the first one took it back
    const { id } = last;
    last = null;
    deck = null; // it may have been the wrong way round
    try {
      await postJSON(`/api/practice/attempt/${id}/undo`, {});
      const fresh = await api("/api/practice");
      for (const d of view.drills) {
        const same = fresh.drills.find((f) => f.from_id === d.from_id && f.to_id === d.to_id);
        if (same) d.progress = same.progress;
      }
      view.summary = fresh.summary;
    } catch (e) { toast(e.message); }
    redraw();
  }

  function redraw() {
    const label = drillEl.contains(document.activeElement) ? document.activeElement.textContent : null;
    renderList();
    renderDrill();
    renderSummary();
    // the buttons were rebuilt: keep the keyboard where it was
    if (label) [...drillEl.querySelectorAll("button")].find((b) => b.textContent === label)?.focus();
  }

  offBlend = onBlend((e) => {
    if (!active) return;
    deck ??= e.from;
    if (e.from !== deck) return;
    const secs = Math.round(e.durationSec || 0);
    const both = Math.round(e.bassOverlapSec || 0);
    attempt({ source: "controller", duration_sec: e.durationSec || 0, bass_overlap_sec: e.bassOverlapSec || 0, eq_moves: e.eqMoves || 0 },
      `Your controller saw a ${secs}-second blend with both basses up for ${plural(both, "second")}.`);
  });

  load();
  return { destroy() { offBlend?.(); } };
}
