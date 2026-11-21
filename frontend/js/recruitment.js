// Recruitment page (chunk 6). Helpers from app.js: $, el, api, toast, money, requireLogin.
// The list opens at once from the local copy; the remote check (which can wake the Databricks
// warehouse) runs after the first paint and never blocks it.
// v6-C8: Recruitment is its own service behind the web app. When it is down, every call answers 503 and the page
// shows "Recruitment is temporarily unavailable" instead of the list, the plot and the saved shortlist (see below).
const rc = { me: null, state: {}, data: null, status: null, syncTimer: null, autoSynced: false, typing: null, lastJob: null,
  down: false, retryTimer: null };
const ROLE_ABBR = { Goalkeeper: "GK", Defender: "DEF", Midfielder: "MID", Attacker: "ATT" };
const STAGES = { connecting: "Connecting to the score source", reading: "Reading the scores", saving: "Checking and saving" };

const eur = (v) => (v == null ? "–" : v >= 1e6 ? `€${(v / 1e6).toFixed(v >= 1e8 ? 0 : 1)}M` : v >= 1e3 ? `€${Math.round(v / 1e3)}K` : `€${Math.round(v)}`);
const tickEur = (v) => (v >= 1e6 ? `€${+(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `€${Math.round(v / 1e3)}K` : `€${Math.round(v)}`);  // axis ticks: €1M, not €1.0M
const pctText = (v) => `${v > 0 ? "+" : ""}${Math.round(v)}%`;
const day = (s) => (s ? new Date(String(s).slice(0, 10) + "T00:00:00Z").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "?");
const stamp = (s) => (s ? new Date(String(s).replace(" ", "T") + (String(s).length === 19 ? "Z" : "")).toLocaleString() : "?");
const sourceName = (src) => (src && src.kind === "databricks" ? "Databricks" : src && src.kind === "file" ? "The score file" : "The score source");

// ---------------------------------------------------------------- state in the URL (refresh keeps it)
function readState() {
  const p = new URLSearchParams(location.search);
  rc.state = {};
  for (const [k, v] of p) rc.state[k] = v;
  if (!Object.keys(rc.state).length) rc.state.preset = "young";     // the default view on first open
}
const query = () => new URLSearchParams(rc.state).toString();
const writeUrl = () => history.replaceState(null, "", "?" + query());

// ---------------------------------------------------------------- the list
// Each loader numbers its requests and keeps only the newest answer: when two filter changes overlap, an older
// answer that arrives last must not overwrite the list, the form or the plot (chunk 6B fix).
const latest = { list: 0, scatter: 0, shortlist: 0 };
async function newest(kind, url) {
  const seq = ++latest[kind];
  let d;
  try { d = await api(url); } catch (err) { if (isDown(err)) showUnavailable(); else if (seq === latest[kind]) toast(err.message, "error"); return null; }
  return seq === latest[kind] ? d : null;
}

async function loadList() {
  const d = await newest("list", `/api/recruitment/players?${query()}`);
  if (!d) return;
  rc.data = d;
  renderFilters(rc.data);
  renderRows(rc.data);
  renderMeta(rc.data.meta);
  loadScatter();                                   // slice 6B: the plot shows the same filtered set
}

function renderFilters(d) {
  const f = d.filters;
  document.querySelectorAll(".rc-preset").forEach((b) => b.setAttribute("aria-pressed", String(rc.state.preset === b.dataset.preset)));
  const form = $("rc-filters");
  const cluster = form.elements.cluster;
  const keep = f.cluster == null ? "" : String(f.cluster);
  cluster.replaceChildren(el("option", "", "Any"));
  cluster.options[0].value = "";
  d.clusters.forEach((c) => { const o = el("option", "", `${c.name} (${c.players.toLocaleString()})`); o.value = c.id; cluster.appendChild(o); });
  const set = (name, v) => { const input = form.elements[name]; if (document.activeElement !== input) input.value = v == null ? "" : v; };
  set("role", f.role || ""); set("max_price", f.max_price); set("min_age", f.min_age); set("max_age", f.max_age);
  set("cluster", keep); set("min_market", f.min_market == null ? "" : Math.round(f.min_market)); set("q", f.q);
  set("sort", f.sort); set("order", f.order);
  form.elements.positive_gap.checked = !!f.positive_gap;
  form.elements.anomaly.checked = !!f.anomaly;
  $("rc-anomaly-wrap").hidden = !d.has_anomalies;
  const note = $("rc-price-note");
  if (f.max_price_note === "budget") note.textContent = `Up to your budget left (${money(d.budget_left)} squad price). Clear the field to see every price.`;
  else if (f.max_price_note === "complete") note.textContent = `Up to your budget left (${money(d.budget_left)} squad price). Your squad is complete, so signing a player means selling one first in My Team. Clear the field to see every price.`;
  else note.textContent = "";
}

function renderRows(d) {
  const body = $("rc-rows");
  body.replaceChildren();
  const te = d.typical_error;
  const summary = $("rc-summary");
  summary.replaceChildren();
  if (d.local) {
    summary.append(el("b", "", `${d.total.toLocaleString()} player${d.total === 1 ? "" : "s"}`));
    if (te.median != null) summary.append(document.createTextNode(` · Typical model error: ±${Math.round(te.median)}% ` +
      `(half of the gaps are smaller; ${te.band_percentile}% are within ±${Math.round(te.band)}%)`));
  }
  d.rows.forEach((r) => {
    const tr = el("tr");
    const name = el("td", "rc-name");
    const nameBtn = el("button", "rc-link rc-name-btn", r.name);
    nameBtn.type = "button";
    nameBtn.addEventListener("click", () => openCard(r.player_id));
    name.append(nameBtn, el("span", "rc-sentence", r.sentence));
    const gap = el("td", "num");
    if (r.no_market_price) gap.appendChild(el("span", "rc-nomarket", "–"));
    else {
      gap.appendChild(el("span", `rc-gap ${r.gap_pct > 0 ? "up" : r.gap_pct < 0 ? "down" : ""}`, pctText(r.gap_pct)));
      if (r.within_error) gap.appendChild(el("span", "rc-within", "within model error"));
    }
    const market = el("td", "num");
    market.appendChild(r.no_market_price ? el("span", "rc-nomarket", "no market price") : document.createTextNode(eur(r.market_value_eur)));
    tr.append(name, el("td", "num", r.age), el("td", "", ROLE_ABBR[r.role] || r.role), el("td", "", r.club),
      el("td", "num", money(r.squad_price)), market, el("td", "num", eur(r.model_value_eur)), gap,
      el("td", "rc-cluster", r.cluster_name));
    body.appendChild(tr);
  });
  const empty = $("rc-empty");
  empty.replaceChildren();
  empty.hidden = !(d.local && d.total === 0);
  if (!empty.hidden) {
    empty.appendChild(el("p", "", "No players match these filters."));
    if (d.filters.max_price != null) {
      const b = el("button", "mg-btn-secondary", "Show every squad price");
      b.type = "button";
      b.addEventListener("click", () => change("max_price", ""));
      empty.appendChild(b);
    }
  }
  $("rc-page").textContent = d.local ? `Page ${d.page} of ${d.pages}` : "";
  $("rc-prev").disabled = !d.local || d.page <= 1;
  $("rc-next").disabled = !d.local || d.page >= d.pages;
}

function renderMeta(m) {
  const line = $("rc-meta");
  line.replaceChildren();
  if (m && m.model_version) {
    line.append(document.createTextNode(`Model version ${m.model_version} · scored ${day(m.scored_at)} · source: ${m.source === "databricks" ? "Databricks" : m.source} · ${m.label}`));
  } else {
    line.append(document.createTextNode(`No scores saved yet · ${m ? m.label : "cross-validated model estimate"}`));
  }
  const check = el("button", "", "Check now");
  check.type = "button";
  check.id = "rc-check";
  check.disabled = !!rc.checkLocked;
  check.addEventListener("click", () => {
    rc.checkLocked = true;
    check.disabled = true;
    setTimeout(() => { rc.checkLocked = false; const b = $("rc-check"); if (b) b.disabled = false; }, 15000);
    checkStatus(true);
  });
  line.appendChild(check);
}

// ---------------------------------------------------------------- filters
function change(name, value) {
  rc.state[name] = value;
  delete rc.state.page;
  writeUrl();
  loadList();
}

function wireFilters() {
  const form = $("rc-filters");
  form.addEventListener("change", (e) => {
    const t = e.target;
    if (!t.name || t.type === "search" || t.type === "number") return;
    change(t.name, t.type === "checkbox" ? (t.checked ? "1" : "0") : t.value);
  });
  form.addEventListener("input", (e) => {
    const t = e.target;
    if (t.type !== "search" && t.type !== "number") return;
    clearTimeout(rc.typing);
    rc.typing = setTimeout(() => change(t.name, t.value.trim()), 350);
  });
  document.querySelectorAll(".rc-preset").forEach((b) => b.addEventListener("click", () => {
    rc.state = { preset: b.dataset.preset };
    writeUrl();
    loadList();
  }));
  $("rc-prev").addEventListener("click", () => { rc.state.page = Math.max(1, (rc.data.page || 1) - 1); writeUrl(); loadList(); });
  $("rc-next").addEventListener("click", () => { rc.state.page = (rc.data.page || 1) + 1; writeUrl(); loadList(); });
}

// ---------------------------------------------------------------- status, update banner and sync
async function checkStatus(force) {
  let st;
  try { st = await api(`/api/recruitment/status${force ? "?force=1" : ""}`); } catch (err) { failed(err); return; }
  rc.status = st;
  if (force && st.remote.retry_after_s) toast(`Checked a moment ago; you can check again in ${st.remote.retry_after_s} s.`, "info");
  if (st.sync && st.sync.status === "running") { pollSync(); return; }
  renderBanner(st);
  if (!st.local && !rc.autoSynced && st.remote.state === "ok" && !st.update_refused) {
    rc.autoSynced = true;                          // first open with no saved copy: fetch the scores now
    startSync();
  }
}

function banner(kind, parts, actions = []) {
  const b = $("rc-banner");
  b.className = `rc-banner is-${kind}`;
  b.replaceChildren(...parts);
  if (actions.length) {
    const row = el("div", "rc-actions");
    actions.forEach(([label, fn, primary]) => {
      const btn = el("button", primary ? "sim-btn" : "mg-btn-secondary", label);
      btn.type = "button";
      btn.addEventListener("click", () => { btn.disabled = true; fn(); });
      row.appendChild(btn);
    });
    b.appendChild(row);
  }
  b.hidden = false;
}

function renderBanner(st) {
  const b = $("rc-banner");
  const local = st.local;
  const remote = st.remote;
  const savedFrom = local ? `the saved copy from ${day(local.scored_at)} (${local.version})` : "";
  if (st.update_refused) {
    const r = st.update_refused;
    banner("warn", [el("b", "", `The newest scores (${r.version}) were refused.`), el("span", "", r.reason),
      el("span", "", local ? `Showing ${savedFrom}.` : "There is no saved copy yet.")], [["Try again", startSync]]);
    return;
  }
  if (!local) {
    if (remote.state === "not_configured") {
      const missing = remote.missing || [];
      let what;
      if (missing.length && missing.every((n) => n.startsWith("DATABRICKS_"))) {   // names only, never values
        what = el("span", "", "Databricks is not configured. Set ");
        missing.forEach((n, i) => { if (i) what.append(i === missing.length - 1 ? " and " : ", "); what.append(el("code", "", n)); });
        what.append(" in the environment and restart the server.");
      } else what = el("span", "", remote.message);
      const alt = el("span", "", "Or load a CSV with the same 13 columns instead: ");
      alt.appendChild(el("code", "", "python -m recruitment.sync_cli --from-file scores.csv"));
      banner("info", [el("b", "", "No scores yet."), what, alt], [["Check again", () => checkStatus(true)]]);
    } else if (remote.state !== "ok") {
      banner("warn", [el("b", "", `No scores yet. ${sourceName(remote.source)} could not be reached.`), el("span", "", remote.message)],
        [["Retry", () => checkStatus(true)]]);
    } else {                                          // reachable, nothing saved, no sync running (e.g. the first one failed)
      const failed = st.sync && st.sync.status === "failed" ? st.sync.error_message : null;
      banner(failed ? "warn" : "info", [el("b", "", `No scores yet. ${remote.version} is available.`),
        el("span", "", failed ? `The last attempt failed: ${failed}` : "Load it to see the list.")], [["Load the scores", startSync, true]]);
    }
    return;
  }
  if (st.update_available) {
    banner("update", [el("b", "", `New scores available: ${remote.version} (scored ${day(remote.scored_at)})`),
      el("span", "", `You are looking at ${local.version}. Updating keeps your shortlist.`)], [["Update", startSync, true]]);
    return;
  }
  if (remote.state !== "ok") {
    const hint = (remote.message || "").replace(/^[^.]*could not be reached\.\s*/, "");   // the headline says it already
    banner("warn", [el("b", "", `${sourceName(remote.source)} could not be reached. Showing ${savedFrom}.`), el("span", "", hint)],
      [["Retry", () => checkStatus(true)]]);
    return;
  }
  b.hidden = true;
}

async function startSync() {
  try {
    const r = await api("/api/recruitment/sync", "POST", {});
    renderSync(r.sync);
    pollSync();
  } catch (err) { if (isDown(err)) { showUnavailable(); return; } toast(err.message, "error"); checkStatus(false); }
}

function renderSync(job) {
  if (!job || job.status !== "running") return;
  const pct = Math.round((job.progress || 0) * 100);
  const bar = el("div", "rc-progress");
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.setAttribute("aria-valuenow", String(pct));
  const fill = el("div");
  fill.style.width = `${pct}%`;
  bar.appendChild(fill);
  const rows = job.stage === "reading" && job.rows_read ? ` (${job.rows_read.toLocaleString()} rows so far)` : "";
  banner("sync", [el("b", "", `Updating the scores${job.version ? ` to ${job.version}` : ""}…`),
    el("span", "", `${STAGES[job.stage] || "Working"}${rows} · ${pct}%`), bar]);
}

async function pollSync() {
  clearTimeout(rc.syncTimer);
  let r;
  try { r = await api("/api/recruitment/sync"); } catch (err) { failed(err); return; }
  const job = r.sync;
  if (job && job.status === "running") {
    renderSync(job);
    rc.syncTimer = setTimeout(pollSync, 600);
    return;
  }
  if (job && job.status === "done") toast(`Scores updated to ${job.version}: ${(job.summary.matched || 0).toLocaleString()} players.`, "ok");
  else if (job && job.status === "refused") toast(`${job.version} was refused: ${job.error_message}`, "error");
  else if (job) toast(`The update failed: ${job.error_message}`, "error");
  await loadList();
  await checkStatus(false);
}

// ---------------------------------------------------------------- v6-C8: when the recruitment service is down
// The web app answers 503 {"unavailable": true} when it cannot reach the recruitment service. The page then shows one
// message, hides the list, the plot, the card and the saved shortlist (nothing stale stays on the screen), and asks
// again every RETRY_MS; when the service answers, everything is loaded again. The rest of the site keeps working.
const RETRY_MS = 15000;                            // GUESS: how often the page asks again while the service is down
const isDown = (err) => !!err && err.status === 503;
function failed(err) { if (isDown(err)) showUnavailable(); else toast(err.message, "error"); }

function setServiceBuild(meta) {                   // the footer: which build of the recruitment service answers
  $("rc-service-build").textContent = meta && meta.build ? `Recruitment service build ${meta.build}` : "Recruitment service: unavailable";
}

async function loadServiceBuild() {
  try { setServiceBuild(await api("/api/recruitment/meta")); } catch (err) { if (isDown(err)) showUnavailable(); }
}

function renderDown() {
  banner("warn", [el("b", "", "Recruitment is temporarily unavailable."),
    el("span", "", "Your team, the league and the rest of the site work as usual. This page tries again by itself.")],
    [["Try again", () => recover(true)]]);
}

function showUnavailable() {
  if (rc.down) return;
  rc.down = true;
  clearTimeout(rc.syncTimer);
  const dlg = $("rc-card");
  if (dlg.open) dlg.close();
  document.querySelector(".rc-tabs").hidden = true;
  $("rc-view-players").hidden = true;
  $("rc-view-shortlist").hidden = true;
  $("rc-meta").hidden = true;
  $("rc-sl-rows").replaceChildren();               // the saved shortlist is not shown while the service is down
  $("rc-sl-summary").replaceChildren();
  $("rc-tab-short").textContent = "Shortlist";
  rc.shortlist = null;
  renderDown();
  setServiceBuild(null);
  clearTimeout(rc.retryTimer);
  rc.retryTimer = setTimeout(() => recover(false), RETRY_MS);
}

async function recover(manual) {
  clearTimeout(rc.retryTimer);
  let meta;
  try { meta = await api("/api/recruitment/meta"); } catch (err) {
    if (manual) { renderDown(); toast(isDown(err) ? "Recruitment is still unavailable." : err.message, "error"); }
    rc.retryTimer = setTimeout(() => recover(false), RETRY_MS);
    return;
  }
  rc.down = false;
  setServiceBuild(meta);
  $("rc-banner").hidden = true;
  document.querySelector(".rc-tabs").hidden = false;
  $("rc-meta").hidden = false;
  showView(location.hash === "#shortlist" ? "shortlist" : "players");
  await loadList();
  if (rc.down) return;
  loadShortlist();
  checkStatus(false);
}

// ---------------------------------------------------------------- start
window.addEventListener("DOMContentLoaded", async () => {
  try { rc.me = await requireLogin(); } catch (_) { return; }
  readState();
  wireFilters();
  wire6b();
  loadServiceBuild();
  await loadList();                                // first paint from the local copy
  if (rc.down) return;                             // v6-C8: the recruitment service is down (the message is shown)
  loadShortlist();
  if (location.hash === "#shortlist") showView("shortlist");
  requestAnimationFrame(() => setTimeout(() => checkStatus(false), 0));   // then the remote check, after the first paint
});


// ---------------------------------------------------------------- slice 6B: scatter plot
// Cluster colours are fixed by cluster id (colour follows the entity, never its rank). The four hues are a
// validated categorical set (all pairs, white surface); their colour-blind separation is in the 6-8 band, so each
// cluster also has its own marker shape. Unclustered (goalkeepers) is a neutral grey dark enough to stay apart from
// every hue without colour (worst normal-vision pair 17.6, 3:1 on white); the smaller dot keeps it quiet. The list is
// the table view.
const CLUSTER_STYLE = {
  "0": { color: "#2a78d6", shape: "circle" }, "1": { color: "#eda100", shape: "square" },
  "2": { color: "#1baf7a", shape: "triangle" }, "3": { color: "#e87ba4", shape: "diamond" },
  "-1": { color: "#6b6a66", shape: "dot" },
};
const styleOf = (c) => CLUSTER_STYLE[String(c)] || CLUSTER_STYLE["-1"];
const PLOT_W_MIN = 300, PLOT_W_MAX = 960;                      // GUESS: the plot follows its card's width within these (px)
const PLOT_ASPECT = 0.58, PLOT_H_MIN = 250, PLOT_H_MAX = 460;  // GUESS: height = width x 0.58, within these (px)
const PLOT_PAD = 1.35;                                         // GUESS: room around the data on both log axes (x1.35 each side)
const HIT_RADIUS_PX = 14;                                      // GUESS: hover and click target around a mark, bigger than the mark
const NOTE_MAX = 200;                                          // from the brief; the server checks the same limit
const SHAPES = {
  circle: "M -3.6 0 a 3.6 3.6 0 1 0 7.2 0 a 3.6 3.6 0 1 0 -7.2 0 Z",
  square: "M -3.2 -3.2 h 6.4 v 6.4 h -6.4 Z",
  triangle: "M 0 -4.3 L 4 3 L -4 3 Z",
  diamond: "M 0 -4.4 L 4.4 0 L 0 4.4 L -4.4 0 Z",
  dot: "M -2.7 0 a 2.7 2.7 0 1 0 5.4 0 a 2.7 2.7 0 1 0 -5.4 0 Z",
};
const SVGNS = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs = {}, text) {
  const n = document.createElementNS(SVGNS, tag);
  Object.entries(attrs).forEach(([k, v]) => n.setAttribute(k, v));
  if (text != null) n.textContent = text;
  return n;
}

async function loadScatter() {
  if (!rc.data || !rc.data.local) { $("rc-plot-card").hidden = true; return; }
  const d = await newest("scatter", `/api/recruitment/scatter?${query()}`);
  if (!d) return;
  rc.scatter = d;
  renderScatter(d);
}

function tickValues(lo, hi, plotW) {
  const decades = Math.log10(hi / lo);
  const steps = plotW / (decades * 3) >= 52 ? [1, 2, 5] : plotW / (decades * 2) >= 52 ? [1, 3] : [1];
  const out = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) {
    steps.forEach((m) => { const v = m * 10 ** e; if (v >= lo && v <= hi) out.push({ v, major: m === 1 }); });
  }
  return out;
}

function renderScatter(d) {
  $("rc-plot-card").hidden = false;
  const svg = $("rc-plot");
  svg.replaceChildren();
  $("rc-tip").hidden = true;
  rc.plotPts = [];
  const pts = d.points;
  const note = $("rc-plot-note");
  if (!pts.length) {
    svg.setAttribute("viewBox", "0 0 10 1");
    $("rc-legend").replaceChildren();
    note.textContent = d.no_market ? `${d.no_market.toLocaleString()} matching players have no market price, so none can be plotted.`
      : "No player matches these filters.";
    return;
  }
  const W = Math.max(PLOT_W_MIN, Math.min(PLOT_W_MAX, $("rc-plot-wrap").clientWidth || 720));
  const H = Math.round(Math.max(PLOT_H_MIN, Math.min(PLOT_H_MAX, W * PLOT_ASPECT)));
  const M = { l: 62, r: 14, t: 12, b: 44 };
  const plotW = W - M.l - M.r, plotH = H - M.t - M.b;
  let lo = Infinity, hi = 0;
  pts.forEach((p) => { lo = Math.min(lo, p.x, p.y); hi = Math.max(hi, p.x, p.y); });
  lo /= PLOT_PAD; hi *= PLOT_PAD;                   // one domain for both axes, so the "no gap" line is y = x
  const L = Math.log10, span = L(hi) - L(lo);
  const X = (v) => M.l + (L(v) - L(lo)) / span * plotW;
  const Y = (v) => M.t + plotH - (L(v) - L(lo)) / span * plotH;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("width", W);
  svg.setAttribute("height", H);
  const defs = svgEl("defs");
  const clip = svgEl("clipPath", { id: "rc-clip" });
  clip.appendChild(svgEl("rect", { x: M.l, y: M.t, width: plotW, height: plotH }));
  defs.appendChild(clip);
  svg.appendChild(defs);
  const grid = svgEl("g", { class: "rc-grid", "aria-hidden": "true" });
  tickValues(lo, hi, plotW).forEach(({ v, major }) => {
    grid.append(svgEl("line", { x1: X(v), x2: X(v), y1: M.t, y2: M.t + plotH, class: major ? "major" : "" }),
      svgEl("line", { x1: M.l, x2: M.l + plotW, y1: Y(v), y2: Y(v), class: major ? "major" : "" }),
      svgEl("text", { x: X(v), y: M.t + plotH + 15, "text-anchor": "middle" }, tickEur(v)),
      svgEl("text", { x: M.l - 7, y: Y(v) + 4, "text-anchor": "end" }, tickEur(v)));
  });
  grid.append(svgEl("text", { class: "rc-axis-title", x: M.l + plotW / 2, y: H - 6, "text-anchor": "middle" }, "Market value (log scale)"),
    svgEl("text", { class: "rc-axis-title", x: 12, y: M.t + plotH / 2, "text-anchor": "middle",
      transform: `rotate(-90 12 ${M.t + plotH / 2})` }, "Model value (log scale)"));
  svg.appendChild(grid);
  const layer = svgEl("g", { "clip-path": "url(#rc-clip)" });
  const band = d.band && d.band.band != null ? d.band.band / 100 : null;
  if (band) {
    const up = 1 + band, down = Math.max(1 - band, 0.02);
    layer.appendChild(svgEl("polygon", { class: "rc-band", points: [[lo, lo * up], [hi, hi * up], [hi, hi * down], [lo, lo * down]]
      .map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join(" ") }));
  }
  layer.appendChild(svgEl("line", { class: "rc-diag", x1: X(lo), y1: Y(lo), x2: X(hi), y2: Y(hi) }));
  const order = [...pts].sort((a, b) => ((a.c === -1 ? 0 : 1) - (b.c === -1 ? 0 : 1)) || ((a.s ? 1 : 0) - (b.s ? 1 : 0)));
  order.forEach((p) => {
    const st = styleOf(p.c);
    const px = X(p.x), py = Y(p.y);
    layer.appendChild(svgEl("path", { d: SHAPES[st.shape], fill: st.color, class: p.s ? "rc-pt is-short" : "rc-pt",
      transform: `translate(${px.toFixed(1)} ${py.toFixed(1)})` }));
    rc.plotPts.push({ px, py, p });
  });
  rc.hoverRing = svgEl("circle", { class: "rc-hover", r: 7, cx: -20, cy: -20 });
  layer.appendChild(rc.hoverRing);
  svg.appendChild(layer);
  svg.appendChild(svgEl("text", { class: "rc-diag-label", x: X(hi) - 6, y: Y(hi) + 14, "text-anchor": "end" }, "no gap"));
  svg.setAttribute("aria-label", `Scatter plot of ${d.plotted.toLocaleString()} players: market value across, model value up, both on log scales. ` +
    "The table below lists the same players.");
  renderLegend(pts);
  const parts = [];
  parts.push(d.sampled ? `Showing ${d.plotted.toLocaleString()} of ${d.total.toLocaleString()} players: a fixed sample that always includes this page and your shortlist.`
    : `${d.plotted.toLocaleString()} player${d.plotted === 1 ? "" : "s"}.`);
  if (d.no_market) parts.push(`${d.no_market.toLocaleString()} with no market price are not plotted.`);
  if (band) parts.push(`Dashed line: model value equals market value. Shaded band: ${d.band.band_percentile}% of players are within ±${Math.round(d.band.band)}% of it.`);
  if (pts.some((p) => p.s)) parts.push("Thick outline: on your shortlist.");
  parts.push("Click a point to open the player.");
  note.textContent = parts.join(" ");
}

function renderLegend(pts) {
  const counts = {};
  pts.forEach((p) => { counts[p.c] = (counts[p.c] || 0) + 1; });
  const names = {};
  ((rc.scatter && rc.scatter.clusters) || []).forEach((c) => { names[c.id] = c.name; });
  const ul = $("rc-legend");
  ul.replaceChildren();
  Object.keys(CLUSTER_STYLE).map(Number).sort((a, b) => (a === -1) - (b === -1) || a - b).forEach((c) => {
    if (!counts[c]) return;
    const st = styleOf(c);
    const li = el("li");
    const sw = svgEl("svg", { width: 14, height: 14, viewBox: "-7 -7 14 14", "aria-hidden": "true" });
    sw.appendChild(svgEl("path", { d: SHAPES[st.shape], fill: st.color, class: "rc-pt" }));
    li.append(sw, document.createTextNode(`${names[c] || (c === -1 ? "Unclustered" : `Cluster ${c}`)} (${counts[c].toLocaleString()})`));
    ul.appendChild(li);
  });
}

function nearestPoint(evt) {
  const svg = $("rc-plot");
  if (!rc.plotPts || !rc.plotPts.length) return null;
  const m = svg.getScreenCTM();
  if (!m) return null;
  const pt = svg.createSVGPoint();
  pt.x = evt.clientX; pt.y = evt.clientY;
  const loc = pt.matrixTransform(m.inverse());
  let best = null, bestD = HIT_RADIUS_PX * HIT_RADIUS_PX;
  rc.plotPts.forEach((q) => { const dx = q.px - loc.x, dy = q.py - loc.y, dd = dx * dx + dy * dy; if (dd < bestD) { bestD = dd; best = q; } });
  return best;
}

function showTip(q) {
  const tip = $("rc-tip");
  if (!q) { tip.hidden = true; if (rc.hoverRing) rc.hoverRing.setAttribute("cx", -20); return; }
  const p = q.p;
  const names = {};
  ((rc.scatter && rc.scatter.clusters) || []).forEach((c) => { names[c.id] = c.name; });
  tip.replaceChildren(el("b", "", p.n), el("span", "", `Market ${eur(p.x)} · Model ${eur(p.y)}`), el("br"),
    el("span", "", `Model value gap ${pctText(p.g)} · ${names[p.c] || "Unclustered"}`));
  tip.hidden = false;
  const wrap = $("rc-plot-wrap");
  const svg = $("rc-plot");
  const scale = svg.getBoundingClientRect().width / Number(svg.getAttribute("width") || 1);
  const left = Math.min(q.px * scale + 12, wrap.clientWidth - tip.offsetWidth - 4);
  tip.style.left = `${Math.max(4, left)}px`;
  tip.style.top = `${Math.max(4, q.py * scale - tip.offsetHeight - 10)}px`;
  rc.hoverRing.setAttribute("cx", q.px);
  rc.hoverRing.setAttribute("cy", q.py);
}

// ---------------------------------------------------------------- slice 6B: player card
async function openCard(id) {
  let c;
  try { c = await api(`/api/recruitment/players/${id}`); } catch (err) { failed(err); return; }
  rc.card = c;
  renderCard(c);
  const dlg = $("rc-card");
  if (!dlg.open) dlg.showModal();
}

function tile(label, value, cls = "", extra = "") {
  const t = el("div", `rc-tile ${cls}`.trim());
  t.append(el("span", "", label), el("b", "", value));
  if (extra) t.appendChild(el("small", "", extra));
  return t;
}

function renderCard(c) {
  const p = c.player;
  const box = $("rc-card-body");
  box.replaceChildren();
  $("rc-card-title").textContent = p.name;
  box.appendChild(el("p", "rc-card-sub", `${p.club} · ${p.role} · age ${p.age} · overall ${p.overall}${p.positions ? ` · ${p.positions}` : ""}`));
  const tiles = el("div", "rc-tiles");
  tiles.append(tile("Market value", !p.scored ? "–" : p.no_market_price ? "no market price" : eur(p.market_value_eur)),
    tile("Model value", p.scored ? eur(p.model_value_eur) : "–"),
    tile("Model value gap", p.scored && !p.no_market_price ? pctText(p.gap_pct) : "–", p.gap_pct > 0 ? "up" : p.gap_pct < 0 ? "down" : "",
      p.within_error ? "within model error" : ""),
    tile("Squad price", money(p.squad_price)));
  box.append(tiles, el("p", "rc-card-sentence", p.sentence));
  box.appendChild(el("p", "sim-small", p.scored ? `Cluster: ${p.cluster_name}` : "No cluster in the current version."));
  if (c.similar.length) {
    box.appendChild(el("h3", "rc-card-h", "Similar players"));
    box.appendChild(el("p", "sim-small sim-muted", "Same cluster and role, age within 2 years, closest overall rating first."));
    const ul = el("ul", "rc-similar");
    c.similar.forEach((s) => {
      const li = el("li");
      const b = el("button", "rc-link", s.name);
      b.type = "button";
      b.addEventListener("click", () => openCard(s.player_id));
      li.append(b, el("span", "sim-small", ` ${s.club} · age ${s.age} · overall ${s.overall} · ` +
        (s.no_market_price ? "no market price" : `model value gap ${pctText(s.gap_pct)}`)));
      ul.appendChild(li);
    });
    box.appendChild(ul);
  }
  box.appendChild(el("h3", "rc-card-h", "Squad fit"));
  const fit = el("p", `rc-fit ${c.fit.ok ? "is-ok" : "is-no"}`);
  fit.id = "rc-fit";
  if (c.fit.ok) fit.textContent = `You can sign him: ${money(p.squad_price)} squad price, ${money(c.budget_left)} budget left.`;
  else {
    fit.appendChild(el("span", "", c.fit.reason + ". "));
    const a = el("a", "", "Open My Team");
    a.href = "squad.html";
    fit.appendChild(a);
  }
  box.appendChild(fit);
  const note = el("textarea");
  note.id = "rc-note";
  note.maxLength = NOTE_MAX;
  note.rows = 2;
  note.value = c.shortlist.note || "";
  const label = el("label", "rc-note-label", `Note for your shortlist (optional, up to ${NOTE_MAX} characters)`);
  label.appendChild(note);
  if (c.shortlist.on) box.appendChild(el("p", "rc-on-list", `On your shortlist${c.shortlist.version_added ? ` (added with ${c.shortlist.version_added})` : ""}.`));
  box.appendChild(label);
  const acts = el("div", "rc-card-actions");
  const sign = el("button", "sim-btn", "Sign");
  sign.type = "button";
  sign.id = "rc-sign";
  sign.disabled = !c.fit.ok;
  if (!c.fit.ok) sign.setAttribute("aria-describedby", "rc-fit");
  sign.addEventListener("click", () => signPlayer(p, sign));
  acts.appendChild(sign);
  if (c.shortlist.on) {
    const save = el("button", "mg-btn-secondary", "Save note");
    save.type = "button";
    save.addEventListener("click", () => shortlistCall("PUT", p.player_id, { note: note.value }, "Note saved", save));
    const rm = el("button", "mg-btn-secondary", "Remove from shortlist");
    rm.type = "button";
    rm.addEventListener("click", () => shortlistCall("DELETE", p.player_id, {}, "Removed from your shortlist", rm));
    acts.append(save, rm);
  } else {
    const add = el("button", "mg-btn-secondary", "Add to shortlist");
    add.type = "button";
    add.id = "rc-add";
    add.addEventListener("click", () => shortlistCall("POST", p.player_id, { player_id: p.player_id, note: note.value }, "Added to your shortlist", add));
    acts.appendChild(add);
  }
  box.appendChild(acts);
}

async function signPlayer(p, btn) {
  btn.disabled = true;                             // one request per click; the server also serialises purchases
  try {
    // v6-C8: through the recruitment service, which asks the web app to sign (the same squad rules and messages)
    await api("/api/recruitment/sign", "POST", { player_id: p.player_id });
    toast(`Signed ${p.name} for ${money(p.squad_price)}. He is in My Team now.`, "ok");
  } catch (err) { if (isDown(err)) { showUnavailable(); return; } toast(err.message, "error"); }
  await openCard(p.player_id);
  loadShortlist();
  loadList();
}

// ---------------------------------------------------------------- slice 6B: shortlist
async function shortlistCall(method, playerId, body, message, btn) {
  if (btn) btn.disabled = true;
  const url = method === "POST" ? "/api/recruitment/shortlist" : `/api/recruitment/shortlist/${playerId}`;
  try {
    const seq = ++latest.shortlist;                 // a write's answer is newer than any shortlist read started before it
    const d = await api(url, method, body);
    toast(method === "POST" && d.created === false ? "Already on your shortlist" : message, "ok");
    if (seq === latest.shortlist) { rc.shortlist = d; renderShortlist(d); }
  } catch (err) { if (isDown(err)) { showUnavailable(); return; } toast(err.message, "error"); }
  if ($("rc-card").open && rc.card && rc.card.player.player_id === playerId) await openCard(playerId);
  if (btn) btn.disabled = false;
  if (rc.scatter) loadScatter();                   // thick outlines follow the shortlist
}

async function loadShortlist() {
  const d = await newest("shortlist", "/api/recruitment/shortlist");
  if (!d) return;
  rc.shortlist = d;
  renderShortlist(rc.shortlist);
}

function renderShortlist(d) {
  const s = d.summary;
  $("rc-tab-short").textContent = `Shortlist (${s.players})`;
  const tiles = $("rc-sl-summary");
  tiles.replaceChildren(
    tile("Players", String(s.players), "", s.in_squad ? `${s.in_squad} already in your squad` : "not signed yet"),
    tile("Squad price to sign", money(s.squad_price_to_sign), s.over_budget ? "warn" : "",
      `${s.over_budget ? "More than" : "Budget left:"} ${money(s.budget_left)}${s.over_budget ? " budget left" : ""}`),
    tile("Combined model value gap", s.with_gap ? `${s.combined_gap_eur >= 0 ? "+" : "−"}${eur(Math.abs(s.combined_gap_eur))}` : "–", "",
      (s.with_gap ? `model value minus market value, ${s.with_gap} player${s.with_gap === 1 ? "" : "s"}` : "no player with a score and a market price") +
      (s.no_score ? ` · ${s.no_score} with no score in this version` : "")));
  const body = $("rc-sl-rows");
  body.replaceChildren();
  d.items.forEach((r) => {
    const tr = el("tr");
    const name = el("td", "rc-name");
    const b = el("button", "rc-link rc-name-btn", r.name);
    b.type = "button";
    b.addEventListener("click", () => openCard(r.player_id));
    name.appendChild(b);
    if (r.in_squad) name.appendChild(el("span", "rc-flag", "in your squad"));
    if (!r.scored) name.appendChild(el("span", "rc-flag warn", "no score in this version"));
    name.appendChild(el("span", "rc-sentence", r.sentence));
    name.appendChild(rowNoteEditor(r));
    const gap = el("td", "num");
    if (!r.scored || r.no_market_price) gap.appendChild(el("span", "rc-nomarket", "–"));
    else gap.appendChild(el("span", `rc-gap ${r.gap_pct > 0 ? "up" : r.gap_pct < 0 ? "down" : ""}`, pctText(r.gap_pct)));
    const act = el("td");
    const rm = el("button", "mg-btn-secondary rc-small", "Remove");
    rm.type = "button";
    rm.setAttribute("aria-label", `Remove ${r.name} from the shortlist`);
    rm.addEventListener("click", () => shortlistCall("DELETE", r.player_id, {}, "Removed from your shortlist", rm));
    act.appendChild(rm);
    tr.append(name, el("td", "num", r.age), el("td", "", ROLE_ABBR[r.role] || r.role), el("td", "", r.club),
      el("td", "num", money(r.squad_price)),
      el("td", "num", !r.scored ? "–" : r.no_market_price ? "no market price" : eur(r.market_value_eur)),
      el("td", "num", r.scored ? eur(r.model_value_eur) : "–"), gap, el("td", "rc-cluster", r.cluster_name || "–"), act);
    body.appendChild(tr);
  });
  $("rc-sl-empty").hidden = d.items.length > 0;
}

// v6-C7b: the note can be edited on the row. Same route and the same note as the card's "Save note"; the row is not
// redrawn after saving, so the focus and the "Note saved" status stay where the coach is.
function rowNoteEditor(r) {
  const id = `rc-row-note-${r.player_id}`;
  const form = el("form", "rc-row-note");
  const label = el("label", "rc-row-note-label", "Note");
  label.htmlFor = id;
  const text = el("textarea");
  text.id = id;
  text.maxLength = NOTE_MAX;
  text.rows = 2;
  text.value = r.note || "";
  text.setAttribute("aria-describedby", `${id}-status`);
  const save = el("button", "mg-btn-secondary rc-small", "Save");
  save.type = "submit";
  save.setAttribute("aria-label", `Save the note for ${r.name}`);
  const status = el("span", "rc-row-note-status");
  status.id = `${id}-status`;
  status.setAttribute("role", "status");
  text.addEventListener("input", () => { status.textContent = ""; status.classList.remove("is-error"); });
  form.addEventListener("submit", (e) => { e.preventDefault(); saveRowNote(r.player_id, text, save, status); });
  form.append(label, text, save, status);
  return form;
}

async function saveRowNote(playerId, text, btn, status) {
  btn.disabled = true;
  status.textContent = "";
  status.classList.remove("is-error");
  try {
    const seq = ++latest.shortlist;
    const d = await api(`/api/recruitment/shortlist/${playerId}`, "PUT", { note: text.value });
    if (seq === latest.shortlist) rc.shortlist = d;
    const saved = d.items.find((x) => x.player_id === playerId);
    if (saved) text.value = saved.note || "";       // as stored (the server trims spaces at both ends)
    status.textContent = "Note saved";
  } catch (err) {
    if (isDown(err)) { showUnavailable(); return; }
    status.textContent = err.message;
    status.classList.add("is-error");
  }
  btn.disabled = false;
}

// ---------------------------------------------------------------- slice 6B: views and wiring
function showView(view) {
  const short = view === "shortlist";
  $("rc-view-players").hidden = short;
  $("rc-view-shortlist").hidden = !short;
  $("rc-tab-players").setAttribute("aria-selected", String(!short));
  $("rc-tab-short").setAttribute("aria-selected", String(short));
  history.replaceState(null, "", "?" + query() + (short ? "#shortlist" : ""));
  if (short) loadShortlist();
  else if (rc.scatter) renderScatter(rc.scatter);  // the panel was hidden: redraw at its real width
}

function wire6b() {
  $("rc-tab-players").addEventListener("click", () => showView("players"));
  $("rc-tab-short").addEventListener("click", () => showView("shortlist"));
  const svg = $("rc-plot");
  svg.addEventListener("mousemove", (e) => showTip(nearestPoint(e)));
  svg.addEventListener("mouseleave", () => showTip(null));
  svg.addEventListener("click", (e) => { const q = nearestPoint(e); if (q) openCard(q.p.id); });
  const dlg = $("rc-card");
  $("rc-card-close").addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (rc.scatter && !$("rc-view-players").hidden) renderScatter(rc.scatter); }, 200);
  });
}
