// Season analysis (v6-C7): results in order, league position after each matchday, goals for and against,
// and the tactics used in each match. Plain SVG, one chart per idea; the table below is the charts' table view.
const an = { data: null };
const SVG_NS = "http://www.w3.org/2000/svg";
const OUTCOME_WORD = { W: "Won", D: "Drew", L: "Lost" };

function svgEl(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

// A bar with a 4px rounded data end and a square end on the baseline (up: rounded top; down: rounded bottom).
function barPath(x, w, y0, y1) {
  const r = Math.min(4, w / 2, Math.abs(y1 - y0));
  if (y1 < y0) {   // grows up from the baseline y0 to y1
    return `M${x},${y0} V${y1 + r} Q${x},${y1} ${x + r},${y1} H${x + w - r} Q${x + w},${y1} ${x + w},${y1 + r} V${y0} Z`;
  }
  return `M${x},${y0} V${y1 - r} Q${x},${y1} ${x + r},${y1} H${x + w - r} Q${x + w},${y1} ${x + w},${y1 - r} V${y0} Z`;
}

// ---------------------------------------------------------------- tooltip (hover; the table carries the same data)
function showTip(evt, text) {
  const tip = $("an-tip");
  tip.textContent = text;
  tip.hidden = false;
  const pad = 12, w = tip.offsetWidth, h = tip.offsetHeight;
  let x = evt.clientX + pad, y = evt.clientY - h - pad;
  if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
  if (y < 8) y = evt.clientY + pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}
function hideTip() { $("an-tip").hidden = true; }
function hover(node, text) {
  node.addEventListener("mousemove", (e) => showTip(e, text));
  node.addEventListener("mouseleave", hideTip);
}

function vsText(m) { return `${m.venue === "home" ? "v" : "at"} ${m.opponent}`; }

// ---------------------------------------------------------------- chart 1: position after each matchday
// Charts are drawn at the card's real width (redrawn on resize), so their text stays 11-12px on every screen.
function size(svg, H) {
  const W = Math.max(260, Math.round(svg.parentElement.clientWidth));
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("width", W);
  svg.setAttribute("height", H);
  return W;
}

function drawPosition(svg, d) {
  svg.replaceChildren();
  const H = 250, W = size(svg, H), L = 42, R = 40, T = 12, B = 34;
  const clubs = d.season.clubs, days = Math.max(d.season.matchdays, d.matches.length, 2);
  const x = (md) => L + (md - 1) * (W - L - R) / (days - 1);
  const y = (pos) => T + (pos - 1) * (H - T - B) / Math.max(clubs - 1, 1);
  const grid = svgEl("g", { class: "an-grid" });
  for (let p = 1; p <= clubs; p++) {
    grid.append(svgEl("line", { x1: L, x2: W - R, y1: y(p), y2: y(p) }));
    grid.append(svgEl("text", { x: L - 8, y: y(p), class: "an-axis-y" }, ordinal(p)));
  }
  const step = days > 20 ? 5 : days > 10 && W < 520 ? 2 : 1;
  for (let md = 1; md <= days; md++) {
    if (md === 1 || md === days || md % step === 0) grid.append(svgEl("text", { x: x(md), y: H - 16, class: "an-axis-x" }, md));
  }
  grid.append(svgEl("text", { x: W - R, y: H - 2, class: "an-axis-x an-axis-name" }, "Matchday"));
  svg.append(grid);
  const pts = d.matches.map((m) => [x(m.matchday), y(m.position_after), m]);
  if (pts.length > 1) {
    svg.append(svgEl("path", { class: "an-line", d: pts.map((p, i) => `${i ? "L" : "M"}${p[0]},${p[1]}`).join(" ") }));
  }
  pts.forEach(([px, py, m]) => {
    const text = `Matchday ${m.matchday}: ${ordinal(m.position_after)} with ${m.points_after} pts ` +
                 `(${OUTCOME_WORD[m.outcome]} ${m.goals_for}-${m.goals_against} ${vsText(m)})`;
    const hit = svgEl("circle", { cx: px, cy: py, r: 12, class: "an-hit" });
    const dot = svgEl("circle", { cx: px, cy: py, r: 5, class: "an-dot" });
    hover(hit, text);
    hover(dot, text);
    svg.append(hit, dot);
  });
  const last = pts[pts.length - 1];
  if (last) svg.append(svgEl("text", { x: last[0] + 10, y: last[1], class: "an-end" }, ordinal(last[2].position_after)));
}

// ---------------------------------------------------------------- chart 2: goals for (up) and against (down)
function drawGoals(svg, d) {
  svg.replaceChildren();
  const H = 250, W = size(svg, H), L = 30, R = 12, T = 12, B = 34;
  const days = Math.max(d.season.matchdays, d.matches.length, 1);
  const top = Math.max(3, ...d.matches.map((m) => Math.max(m.goals_for, m.goals_against)));
  const mid = T + (H - T - B) / 2, half = (H - T - B) / 2;
  const band = (W - L - R) / days, bw = Math.min(24, band * 0.6);
  const cx = (md) => L + (md - 0.5) * band;
  const yv = (g) => (g / top) * half;
  const grid = svgEl("g", { class: "an-grid" });
  const tick = top > 6 ? 2 * Math.ceil(top / 6) : top > 3 ? 2 : 1;
  for (let g = tick; g <= top; g += tick) {
    grid.append(svgEl("line", { x1: L, x2: W - R, y1: mid - yv(g), y2: mid - yv(g) }),
                svgEl("line", { x1: L, x2: W - R, y1: mid + yv(g), y2: mid + yv(g) }),
                svgEl("text", { x: L - 6, y: mid - yv(g), class: "an-axis-y" }, g),
                svgEl("text", { x: L - 6, y: mid + yv(g), class: "an-axis-y" }, g));
  }
  const step = days > 20 ? 5 : days > 10 && W < 520 ? 2 : 1;
  for (let md = 1; md <= days; md++) {
    if (md === 1 || md === days || md % step === 0) grid.append(svgEl("text", { x: cx(md), y: H - 16, class: "an-axis-x" }, md));
  }
  grid.append(svgEl("text", { x: W - R, y: H - 2, class: "an-axis-x an-axis-name" }, "Matchday"));
  svg.append(grid);
  d.matches.forEach((m) => {
    const x0 = cx(m.matchday) - bw / 2;
    const text = `Matchday ${m.matchday} ${vsText(m)}: scored ${m.goals_for}, conceded ${m.goals_against}`;
    if (m.goals_for > 0) {
      const up = svgEl("path", { d: barPath(x0, bw, mid - 1, mid - 1 - yv(m.goals_for)), class: "an-bar-for" });
      hover(up, text);
      svg.append(up);
    }
    if (m.goals_against > 0) {
      const down = svgEl("path", { d: barPath(x0, bw, mid + 1, mid + 1 + yv(m.goals_against)), class: "an-bar-against" });
      hover(down, text);
      svg.append(down);
    }
    const hit = svgEl("rect", { x: cx(m.matchday) - band / 2, y: T, width: band, height: H - T - B, class: "an-hit" });
    hover(hit, text);
    svg.prepend(hit);
  });
  svg.append(svgEl("line", { x1: L, x2: W - R, y1: mid, y2: mid, class: "an-baseline" }));
}

// ---------------------------------------------------------------- page
function tile(value, label, gold) {
  const t = el("div", "mg-tile" + (gold ? " is-gold" : ""));
  t.append(el("b", "", value), el("span", "", label));
  return t;
}

function render() {
  const d = an.data;
  const pick = $("an-season");
  $("an-season-wrap").hidden = d.seasons.length < 2;
  pick.replaceChildren(...d.seasons.map((s) => {
    const o = el("option", "", `${s.name}${s.status === "finished" ? " (finished)" : ""}`);
    o.value = s.id;
    o.selected = d.season && s.id === d.season.id;
    return o;
  }));
  const empty = !d.season || !d.matches.length;
  $("an-empty").hidden = !empty;
  $("an-season-view").hidden = empty;
  if (empty) {
    $("an-subtitle").textContent = d.season ? `${d.season.name}: no match played yet.` : "Your season, match by match.";
    $("an-empty-text").textContent = d.season
      ? `${d.season.name} has no played match yet. Play your next league match and it shows up here.`
      : "Join a league and play a match: your results, table position, goals and tactics will show up here.";
    return;
  }
  const s = d.standing, last = d.matches[d.matches.length - 1], finished = d.season.status === "finished";
  $("an-sum-title").textContent = finished ? "Season summary" : "Season so far";
  const tier = /^[A-E]$/.test(d.season.tier) ? "" : ` (${d.season.tier} tier)`;     // v6-C7d: division leagues carry it in the name
  $("an-subtitle").textContent = `${d.season.name}${tier}, ${d.matches.length} of ${d.season.matchdays} matchdays` +
    (d.season.status === "finished" ? ", season finished." : ".");
  $("an-tiles").replaceChildren(
    tile(ordinal(s.position), d.season.status === "finished" ? "Final position" : "Position now", s.position === 1),
    tile(String(s.pts), "Points"), tile(`${s.w}-${s.d}-${s.l}`, "Won, drawn, lost"),
    tile(String(last.goals_for_total), "Goals for"), tile(String(last.goals_against_total), "Goals against"));
  $("an-results").replaceChildren(...d.matches.map((m) => {
    const li = el("li");
    const a = el("a", `an-result r-${m.outcome}`);
    a.href = m.report;
    a.setAttribute("aria-label", `Matchday ${m.matchday}: ${OUTCOME_WORD[m.outcome]} ${m.goals_for}-${m.goals_against} ${vsText(m)}. Open the match report`);
    a.append(el("span", "an-md", `MD${m.matchday}`), el("b", "", m.outcome), el("span", "an-score", `${m.goals_for}-${m.goals_against}`));
    a.title = `${OUTCOME_WORD[m.outcome]} ${m.goals_for}-${m.goals_against} ${vsText(m)}`;
    li.appendChild(a);
    return li;
  }));
  const best = Math.min(...d.matches.map((m) => m.position_after));
  $("an-pos-sub").textContent = `Now ${ordinal(last.position_after)} of ${d.season.clubs}; best ${ordinal(best)}. 1st is at the top.`;
  $("an-goals-sub").textContent = `${finished ? "Season" : "Season so far"}: ${last.goals_for_total} for, ${last.goals_against_total} against ` +
    `(goal difference ${last.goals_for_total - last.goals_against_total >= 0 ? "+" : ""}${last.goals_for_total - last.goals_against_total}).`;
  drawCharts();
  $("an-rows").replaceChildren(...d.matches.map((m) => {
    const tr = el("tr");
    const opp = el("td");
    const link = el("a", "an-report", `${vsText(m)}`);
    link.href = m.report;
    opp.appendChild(link);
    const res = el("td");
    res.append(el("span", `mg-form-badge an-badge`), document.createTextNode(` ${m.goals_for}-${m.goals_against}`));
    res.firstChild.appendChild(el("span", `f-${m.outcome}`, m.outcome));
    const live = m.live.length ? m.live.map((c) => `${c.minute}' ${c.label}${c.call ? ` (${c.call})` : ""}`).join("; ") : "-";
    tr.append(el("td", "num", m.matchday), opp, res, el("td", "num", ordinal(m.position_after)),
              el("td", "num", m.points_after), el("td", "num", `${m.goals_for_total}-${m.goals_against_total}`),
              el("td", "", m.formation || "-"), el("td", "an-tactics", m.tactics.length ? m.tactics.join(", ") : "balanced"),
              el("td", "an-tactics", live));
    return tr;
  }));
}

function drawCharts() {
  const d = an.data;
  if (!d || !d.season || !d.matches.length || $("an-season-view").hidden) return;
  drawPosition($("an-pos"), d);
  drawGoals($("an-goals"), d);
}
let resizeTimer = null;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(drawCharts, 150); });

// The video player is a YouTube frame: CSS cannot see focus inside it (:focus-within does not match), so its box
// gets the gold ring from here while the frame has focus. Focus moving between the frame and the browser's own bar
// sends the page no event, so while focus is in the frame or outside the page, it is checked again every 400 ms.
(() => {
  const box = document.querySelector(".an-video"), frame = box && box.querySelector("iframe");
  if (!frame) return;
  let timer = null;
  const sync = () => {
    const on = document.activeElement === frame;
    box.classList.toggle("has-focus", on);
    const watch = on || !document.hasFocus();
    if (watch && !timer) timer = setInterval(sync, 400);
    if (!watch && timer) { clearInterval(timer); timer = null; }
  };
  window.addEventListener("blur", () => setTimeout(sync, 0));
  window.addEventListener("focus", sync);
  document.addEventListener("focusin", sync);
})();

async function load(leagueId) {
  an.data = await api(`/api/analysis/season${leagueId ? `?league_id=${encodeURIComponent(leagueId)}` : ""}`);
  render();
}

window.addEventListener("DOMContentLoaded", async () => {
  let me;
  try { me = await api("/api/auth/me"); } catch (_) { me = { user: null }; }
  if (!me.user) {                      // the videos stay public; the season needs an account
    $("an-empty").hidden = false;
    $("an-empty").querySelector("h2").textContent = "Sign in to see your season";
    $("an-empty-text").textContent = "Your results, table position, goals and tactics appear here once you play league matches.";
    const go = $("an-empty").querySelector("a");
    go.textContent = "Sign in";
    go.href = "login.html?next=analysis.html";
    return;
  }
  $("an-season").addEventListener("change", (e) => load(e.target.value).catch((err) => toast(err.message, "error")));
  try { await load(); } catch (err) { toast(err.message, "error"); }
});
