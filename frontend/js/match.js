// Match report (v6-C7d): a played league match (?fixture=ID) or a friendly (?friendly=ID), replayed minute by minute.
// The Simulation page is gone; its playback and report moved here. Matches are played from My Team (Simulate) and the
// League page; this page only shows them. All text from the server is inserted with textContent.
const state = { result: null, index: 0, timer: null, playing: false, speed: 2 };   // speed 0 = instant
const BASE_DELAY_MS = 450;
const roleShort = (role) => ROLE_SHORT[role] || role.slice(0, 3).toUpperCase();

function showError(message, signIn) {
  const box = $("mt-error");
  box.replaceChildren(el("span", "", message));
  if (signIn) {
    const link = el("a", "", " Sign in");
    link.href = "login.html?next=" + encodeURIComponent(location.pathname.replace(/^\//, "") + location.search);
    box.appendChild(link);
  }
  box.hidden = false;
}

// ---------------------------------------------------------------- playback
function startPlayback(result) {
  state.result = result;
  const { home, away } = result.teams;
  $("scoreboard").hidden = false;
  $("live").hidden = false;
  $("sb-home").textContent = home.name;
  $("sb-away").textContent = away.name;
  $("sb-home-formation").textContent = home.formation.join("-");
  $("sb-away-formation").textContent = away.formation.join("-");
  $("sb-seed").textContent = result.seed ?? "-";
  const ref = result.meta && result.meta.referee;
  $("sb-referee").textContent = ref ? `Referee: ${ref.name} (rating ${ref.rating}, ${ref.patience ? "patient" : "strict"})` : "";
  restart();
}

function restart() {
  stop();
  $("btn-play").disabled = false;
  state.index = 0;
  $("feed").replaceChildren();
  $("sb-home-score").textContent = "0";
  $("sb-away-score").textContent = "0";
  $("sb-minute").textContent = "0";
  $("sb-progress").style.width = "0%";
  $("sb-stoppage").hidden = true;
  $("stats-card").hidden = true;
  $("report").hidden = true;
  play();
}

function stop() {
  state.playing = false;
  clearTimeout(state.timer);
  $("btn-play").textContent = "Play";
}

function play() {
  if (!state.result || state.index >= state.result.events.length) return;
  state.playing = true;
  $("btn-play").textContent = "Pause";
  if (state.speed === 0) {
    while (state.index < state.result.events.length) applyNext();
    finish();
    return;
  }
  schedule();
}

function schedule() {
  state.timer = setTimeout(() => {
    if (!state.playing) return;
    applyNext();
    if (state.index >= state.result.events.length) finish();
    else schedule();
  }, BASE_DELAY_MS / state.speed);
}

function finish() {
  stop();
  $("btn-play").textContent = "Finished";
  $("btn-play").disabled = true;
  renderReport();
}

// Minute markers have no delay of their own: apply them together with the event that follows.
function applyNext() {
  const events = state.result.events;
  while (state.index < events.length) {
    const ev = events[state.index++];
    renderEvent(ev);
    if (ev.type !== "MINUTE") break;
  }
}

function renderEvent(ev) {
  const feed = $("feed");
  $("sb-minute").textContent = ev.minute;
  $("sb-progress").style.width = Math.min(100, Math.round((ev.minute / 90) * 100)) + "%";
  $("sb-home-score").textContent = ev.score.home;
  $("sb-away-score").textContent = ev.score.away;
  if (ev.type === "MINUTE") {
    feed.prepend(el("div", "sim-sep", `${ev.minute}'`));
    return;
  }
  if (ev.type === "STOPPAGE") {
    const badge = $("sb-stoppage");
    badge.textContent = `+${state.result.stoppage_minutes}`;
    badge.hidden = false;
  }
  const line = el("div", `sim-line t-${ev.type}`);
  line.append(el("span", "sim-min", `${ev.minute}'`), el("span", "sim-badge", ev.type.replace(/_/g, " ")), el("span", "", ev.text));
  feed.prepend(line);
}

// ---------------------------------------------------------------- report
const STAT_ROWS = [
  ["Shots", "shots"], ["Shots on target", "shots_on_target"], ["Saves", "saves"], ["Fouls", "fouls"],
  ["Yellow cards", "yellow_cards"], ["Red cards", "red_cards"], ["Substitutions", "substitutions"],
];

function renderReport() {
  const { teams, possession } = state.result;
  $("st-home").textContent = teams.home.name;
  $("st-away").textContent = teams.away.name;
  const body = $("stats-body");
  body.replaceChildren();
  STAT_ROWS.forEach(([label, key]) => {
    const row = el("tr");
    row.append(el("td", "", teams.home.stats[key]), el("td", "", label), el("td", "", teams.away.stats[key]));
    body.appendChild(row);
  });
  const homePct = Math.round(possession.home * 100);
  $("poss-home").textContent = homePct + "%";
  $("poss-away").textContent = 100 - homePct + "%";
  $("poss-bar-home").style.width = homePct + "%";
  $("stats-card").hidden = false;
  renderTacticsReport();
  $("rp-home").textContent = teams.home.name;
  $("rp-away").textContent = teams.away.name;
  renderPlayers($("rp-home-list"), teams.home.players);
  renderPlayers($("rp-away-list"), teams.away.players);
  $("report").hidden = false;
}

const TACTIC_WORDS = { default: "Balanced", overlapping: "Overlapping", underlapping: "Underlapping", inverted: "Inverted",
                       stay_back_three: "Stay back", ball_playing: "Ball-playing", stopper: "Stoppers", low: "Low",
                       medium: "Medium", high: "High" };
const STYLE_WORDS = { park_the_bus: "Park the bus", high_press: "High press", possession: "Possession",
                      wing_play: "Wing play", counter_attack: "Counter-attack", balanced: "Balanced" };
const CALL_WORDS = { good: "good call", fair: "fair call", poor: "poor call", auto: "no answer" };

function renderTacticsReport() {
  const r = state.result;
  const section = $("tactics-report");
  if (!r.tactics || !r.tactics_impact) { section.hidden = true; return; }
  const body = $("tr-body");
  body.replaceChildren();
  ["home", "away"].forEach((side) => {
    const t = r.tactics[side];
    const col = el("div");
    col.appendChild(el("h3", "", `${r.teams[side].name} · ${STYLE_WORDS[(r.styles || {})[side]] || ""}`));
    col.appendChild(el("p", "sim-muted sim-small",
      `Left-back ${TACTIC_WORDS[t.fullback_left] || t.fullback_left} · Right-back ${TACTIC_WORDS[t.fullback_right] || t.fullback_right} · ` +
      `Centre-backs ${TACTIC_WORDS[t.cb_style] || t.cb_style} · Line ${TACTIC_WORDS[t.defensive_line]} · Pressing ${TACTIC_WORDS[t.pressing]}`));
    const list = el("ul", "sim-recent");
    const lines = r.tactics_impact[side];
    if (!lines.length) list.appendChild(el("li", "sim-muted", "Balanced setup: no tactical bets."));
    lines.forEach((l) => list.appendChild(el("li", "mt-impact", (l.kind === "risk" ? "⚠️ " : "✅ ") + l.text)));
    col.appendChild(list);
    const decisions = (r.decisions || []).filter((d) => d.side === side);
    if (decisions.length) {
      col.appendChild(el("h4", "", "Live decisions"));
      const dl = el("ul", "sim-recent");
      decisions.forEach((d) => dl.appendChild(el("li", "mt-impact", `${d.minute}' ${d.label}: ${CALL_WORDS[d.call] || d.call}. ${d.reason}`)));
      col.appendChild(dl);
    }
    body.appendChild(col);
  });
  section.hidden = false;
}

function renderPlayers(container, players) {
  container.replaceChildren();
  players.forEach((p) => {
    const row = el("div", "sim-player" + (p.is_starter ? "" : " is-bench"));
    const extras = [];
    if (p.goals) extras.push(`${p.goals} goal${p.goals > 1 ? "s" : ""}`);
    if (p.assists) extras.push(`${p.assists} ast`);
    if (p.yellow_cards) extras.push(`${p.yellow_cards} yellow`);
    if (p.saves) extras.push(`${p.saves} saves`);
    extras.push(`${p.minutes_played}'`);
    row.append(el("span", "sim-num", p.shirt_number),
               el("span", "", `${p.name} (${roleShort(p.role)} ${Math.round(p.rating * 10)})`),
               el("span", "sim-extras", extras.join(" · ")),
               el("span", `sim-status s-${p.status}`, p.status.replace(/_/g, " ")));
    container.appendChild(row);
  });
}

// ---------------------------------------------------------------- which match
function backLink(text, href) {
  const intro = $("mt-intro");
  const back = el("a", "mt-back", text);
  back.href = href;
  intro.replaceChildren(back);
}

async function open() {
  const params = new URLSearchParams(location.search);
  const fixture = params.get("fixture"), friendly = params.get("friendly");
  if (!fixture && !friendly) {
    backLink("Play a match from My Team", "squad.html");
    return showError("No match chosen. Your matches open here from My Team, the League page and Messages.");
  }
  try {
    await requireLogin();
  } catch (_) { return; }
  const tag = $("mt-tag");
  try {
    if (friendly) {
      const r = await api(`/api/friendlies/${encodeURIComponent(friendly)}`);
      $("mt-title").textContent = "Friendly";
      tag.textContent = "Friendly";
      tag.className = "mg-tier mg-tag";
      tag.hidden = false;
      backLink("Back to My Team", "squad.html");
      document.title = `Friendly: ${r.teams.home.name} v ${r.teams.away.name} | The Football Analysis`;
      startPlayback(r);
    } else {
      const r = await api(`/api/fixtures/${encodeURIComponent(fixture)}`);
      $("mt-title").textContent = r.meta && r.meta.fixture ? `League match, matchday ${r.meta.fixture.matchday}` : "League match";
      backLink("Back to my league", "league.html");
      document.title = `${r.teams.home.name} v ${r.teams.away.name} | The Football Analysis`;
      startPlayback(r);
    }
  } catch (err) {
    showError(`This match can't be shown: ${err.message}`);
  }
}

window.addEventListener("DOMContentLoaded", () => {
  open();
  $("btn-play").addEventListener("click", () => {
    if (!state.result || state.index >= state.result.events.length) return;
    if (state.playing) stop(); else play();
  });
  $("btn-restart").addEventListener("click", restart);
  document.querySelectorAll("[data-speed]").forEach((button) => {
    button.addEventListener("click", () => {
      state.speed = Number(button.dataset.speed);
      document.querySelectorAll("[data-speed]").forEach((b) => b.classList.toggle("is-active", b === button));
      if (state.playing) { stop(); play(); }
    });
  });
});
