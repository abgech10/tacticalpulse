// League dashboard: next match + lineup, table, fixtures, notifications.
const lg = { view: null, lineup: null, selected: new Set() };

async function refresh() {
  const [view, notes, honours] = await Promise.all([api("/api/league"), api("/api/notifications"), api("/api/achievements")]);
  lg.view = view;
  renderNotes(notes);
  renderHonours(honours);
  $("no-league").hidden = $("open-league").hidden = $("league-main").hidden = true;
  $("tier-badge").hidden = $("season-progress-wrap").hidden = $("league-meta").hidden = $("divisions-card").hidden = true;
  if (!view.league) return showNoLeague();
  $("league-title").textContent = view.league.name;
  divisionBadge($("tier-badge"), view.league);
  $("league-meta").textContent = `Your team rating ${Number(view.team_rating).toFixed(1)}` +
    (view.league.average_rating ? ` · league average ${Number(view.league.average_rating).toFixed(1)}` : "");
  $("league-meta").hidden = false;
  renderDivisions(view);
  $("league-sub").textContent = `${view.league.size} clubs · ${view.league.matchdays} matchdays · ` +
    { open: "waiting to start", active: "season in progress", finished: "season finished" }[view.league.status];
  if (view.league.status === "open") return showOpen(view);
  const done = view.league.my_played;
  $("season-progress").style.width = `${Math.round((done / view.league.matchdays) * 100)}%`;
  $("season-progress-label").textContent = `${done} of ${view.league.matchdays} matches played`;
  $("season-progress-wrap").hidden = false;
  $("league-main").hidden = false;
  renderNext(view);
  renderTable(view);
  renderFixtures(view);
  if (!lg.lineup) await loadLineup();
}

async function showNoLeague() {
  const squad = await api("/api/squad");
  $("no-league").hidden = false;
  $("no-league-text").textContent = squad.complete
    ? "Your squad is complete. Join a league with managers of a similar level."
    : `Your squad has ${squad.players.length} of 16 players. Finish it to join a league.`;
  $("join-btn").hidden = !squad.complete;
  $("to-squad").hidden = squad.complete;
}

function renderDivisions(view) {
  const list = $("dv-list");
  const top = Math.max(...view.divisions.map((d) => d.average || 0));
  list.replaceChildren(...view.divisions.map((d) => {
    const item = el("li", d.division === view.league.division ? "is-yours" : "");
    const band = d.high ? `${d.low.toFixed(1)} to ${(d.high - 0.1).toFixed(1)}` : `${d.low.toFixed(1)} and up`;
    const name = el("span");
    name.append(el("b", "", d.name), el("br"),
                el("span", "sim-muted sim-small", d.division === "E" ? `below ${cutOf(view, "D")}` : band));
    const bar = el("div", "dv-bar");
    const fill = el("div");
    fill.style.width = `${Math.round(((d.average || 0) - 55) / (top - 55) * 100)}%`;
    bar.appendChild(fill);
    bar.setAttribute("aria-hidden", "true");
    const avg = el("span", "dv-avg", d.average ?? "-");
    avg.title = `${d.clubs} clubs, average rating ${d.average}; a title is worth ${d.title_points} points`;
    item.append(name, bar, avg);
    return item;
  }));
  $("divisions-card").hidden = false;
}

function cutOf(view, letter) {
  return view.divisions.find((d) => d.division === letter).low.toFixed(1);
}

function showOpen(view) {
  $("open-league").hidden = false;
  const list = $("open-members");
  list.replaceChildren(...view.members.map((m) => el("li", "", m.name + (m.is_you ? " (you)" : ""))));
}

function renderNext(view) {
  const box = $("next-match");
  box.replaceChildren();
  const nf = view.next_fixture;
  $("next-title-text").textContent = view.league.status === "finished" ? "Season review" : "Next match";
  if (!nf) {
    $("scout-card").hidden = true;
    box.appendChild(view.league.status === "finished" ? seasonEndCard(view) : el("p", "mg-result", "No match left to play."));
    return;
  }
  const me = view.members.find((m) => m.is_you).name;
  const [home, away] = nf.venue === "home" ? [me, nf.opponent] : [nf.opponent, me];
  const side = (name, tag) => {
    const node = el("div", "side");
    node.append(crest(name, true), el("span", "", name), el("span", "tag", tag));
    return node;
  };
  const opponentTag = nf.opponent_is_bot ? "computer club" : "manager";
  const versus = el("div", "mg-versus");
  versus.append(side(home, home === me ? "you · home" : `${opponentTag} · home`), el("span", "vs", "VS"),
                side(away, away === me ? "you · away" : `${opponentTag} · away`));
  const actions = el("div", "mg-actions lv-start");
  if (nf.live) {
    const resume = el("a", "sim-btn", "Resume live match");
    resume.href = `live.html?fixture=${nf.id}`;
    actions.appendChild(resume);
  } else {
    const play = el("button", "sim-btn", "Play instantly");
    play.type = "button";
    play.addEventListener("click", () => playMatch(nf, play));
    const coach = el("button", "mg-btn-secondary", "Coach live");
    coach.type = "button";
    coach.title = "Your assistant stops the match at 60', 75' and when you concede";
    coach.addEventListener("click", async () => {
      coach.disabled = true;
      try {
        if (lg.lineup && !$("lu-save").disabled) await saveLineup(true);
        await api(`/api/fixtures/${nf.id}/live/start`, "POST", {});
        location.href = `live.html?fixture=${nf.id}`;
      } catch (err) { toast(err.message, "error"); coach.disabled = false; }
    });
    actions.append(play, coach);
  }
  box.append(el("span", "sim-muted sim-small", `Matchday ${nf.matchday} of ${view.league.matchdays}`), versus, actions);
  TacticsUI.scout(nf.id);
}

function seasonEndCard(view) {
  const rec = view.my_record;
  const me = view.standings.find((r) => r.member_id === view.my_member_id);
  const pos = rec ? rec.position : me.position;
  const champion = pos === 1;
  const card = el("div", "mg-season-end" + (champion ? " is-champion" : ""));
  card.append(el("span", "big", champion ? "🏆" : pos <= 3 ? "🥉" : "🏁"),
              el("h3", "", champion ? "Champions!" : `You finished ${ordinal(pos)} of ${view.standings.length}`),
              el("span", "line", champion ? `${me.name} won ${view.league.name}.` : `${view.standings[0].name} won the title.`),
              el("span", "line", `${me.w} wins · ${me.d} draws · ${me.l} defeats · goals ${me.gf}-${me.ga} · ${me.pts} points`));
  const actions = el("div", "mg-actions");
  const restart = el("button", "sim-btn", "Start next season");
  restart.type = "button";
  restart.style.margin = "0";
  restart.addEventListener("click", async () => {
    restart.disabled = true;
    try {
      await api("/api/league/new-season", "POST", {});
      lg.lineup = null;
      toast("New season! You have been placed in a league of your level.", "ok");
      await refresh();
      window.scrollTo({ top: 0 });                         // smooth through the CSS, instant with reduced motion (v6-C7)
    } catch (err) { toast(err.message, "error"); restart.disabled = false; }
  });
  const squad = el("a", "mg-btn-secondary", "Change squad first");
  squad.href = "squad.html";
  actions.append(restart, squad);
  card.append(actions, el("span", "sim-muted sim-small", "Your squad is unlocked until the next season starts."));
  return card;
}

async function playMatch(nf, button) {
  button.disabled = true;
  button.textContent = "Playing...";
  try {
    if (lg.lineup) {
      if ($("lu-save").disabled) throw new Error("Fix your lineup first: " + $("lu-count").textContent);
      await saveLineup(true);
    }
    const result = await api(`/api/fixtures/${nf.id}/play`, "POST", {});
    const s = result.score;
    toast(`Full time: ${result.teams.home.name} ${s.home}-${s.away} ${result.teams.away.name}`, "ok");
    await refresh();
    const box = $("next-match");
    const last = el("p", "mg-result", `Full time: ${result.teams.home.name} ${s.home}-${s.away} ${result.teams.away.name}. `);
    const link = el("a", "", "Watch the match");
    link.href = `match.html?fixture=${result.fixture_id}`;
    link.style.textDecoration = "underline";
    last.appendChild(link);
    last.appendChild(el("span", "sim-small", " Tactics impact:"));
    last.appendChild(TacticsUI.impactList(result, nf.venue));
    box.prepend(last);
  } catch (err) {
    toast(err.message, "error");
    button.disabled = false;
    button.textContent = "Play match";
  }
}

function renderTable(view) {
  const body = $("table-body");
  body.replaceChildren();
  view.standings.forEach((r) => {
    const row = el("tr", `pos-${r.position}` + (r.member_id === view.my_member_id ? " is-you" : ""));
    const club = el("td");
    const cell = el("div", "mg-club-cell");
    const name = el("span", "", r.name);
    if (r.is_bot) {                                       // v6-C8c: a computer club opens with its players
      const open = el("button", "mg-club-open", r.name);
      open.type = "button";
      open.dataset.member = r.member_id;
      open.setAttribute("aria-haspopup", "dialog");
      open.addEventListener("click", () => openClub(r.member_id));
      name.replaceChildren(open, el("span", "mg-bot", "BOT"));
    }
    cell.append(crest(r.name), name);
    club.appendChild(cell);
    const form = el("td");
    const badge = el("span", "mg-form-badge");
    r.form.forEach((f) => badge.appendChild(el("span", `f-${f}`, f)));
    form.appendChild(badge);
    row.append(el("td", "num", r.position), club, el("td", "num", r.p), el("td", "num", r.w), el("td", "num", r.d),
               el("td", "num", r.l), el("td", "num", (r.gd > 0 ? "+" : "") + r.gd), el("td", "num", r.pts), form);
    body.appendChild(row);
  });
}

function renderFixtures(view) {
  const select = $("md-select");
  const current = view.next_fixture ? view.next_fixture.matchday : view.league.matchdays;
  const chosen = select.dataset.touched ? Number(select.value) : current;
  select.replaceChildren();
  for (let md = 1; md <= view.league.matchdays; md++) {
    const option = el("option", "", `Matchday ${md}`);
    option.value = md;
    select.appendChild(option);
  }
  select.value = chosen;
  const list = $("fixture-list");
  list.replaceChildren();
  view.fixtures.filter((f) => f.matchday === Number(select.value)).forEach((f) => {
    const mine = [f.home_member_id, f.away_member_id].includes(view.my_member_id);
    const row = el("div", "mg-fixture" + (mine ? " is-mine" : ""));
    let score;
    if (f.status === "played") {
      score = el("a", "score", `${f.home_score} - ${f.away_score}`);
      score.href = `match.html?fixture=${f.id}`;
      score.title = "Watch the match";
    } else {
      score = el("span", "score sim-muted", "vs");
    }
    row.append(el("span", "home", f.home), score, el("span", "", f.away));
    list.appendChild(row);
  });
}

// ---------------------------------------------------------------- a computer club's players (v6-C8c)
function changeText(change, words) {
  if (change > 0) return [`▲ +${change.toFixed(1)}${words}`, "is-up"];
  if (change < 0) return [`▼ −${Math.abs(change).toFixed(1)}${words}`, "is-down"];
  return ["No change this season", "is-same"];
}

async function openClub(memberId) {
  const dlg = $("club-dialog");
  $("club-title").textContent = "Club";
  $("club-body").replaceChildren(el("p", "sim-muted", "Loading the club..."));
  if (!dlg.open) dlg.showModal();
  try {
    renderClub(await api(`/api/league/clubs/${memberId}`));
  } catch (err) {
    $("club-body").replaceChildren(el("p", "sim-muted", err.message));
  }
}

function renderClub(club) {
  $("club-title").textContent = club.name;
  const body = $("club-body");
  body.replaceChildren();
  const sub = el("p", "mg-club-sub");
  const [text, cls] = changeText(club.change, " since the season start");
  sub.append(`${club.league} · club rating `, el("b", "mg-club-rating", club.rating.toFixed(1)), " ",
             el("span", `mg-club-change ${cls}`, text));
  body.appendChild(sub);
  const wrap = el("div", "mg-table-wrap");
  const table = el("table", "mg-table mg-club-table");
  const head = el("tr");
  [["Player", ""], ["Pos", ""], ["Age", "num"], ["Rating", "num"]].forEach(([h, c]) => head.appendChild(el("th", c, h)));
  const thead = el("thead");
  thead.appendChild(head);
  const tbody = el("tbody");
  tbody.id = "club-players";
  const short = { Goalkeeper: "GK", Defender: "DEF", Midfielder: "MID", Attacker: "ATT" };
  club.players.forEach((p) => {
    const row = el("tr");
    const who = el("td");
    if (p.in_best_xi) {
      const xi = el("span", "mg-xi", "XI");
      xi.setAttribute("aria-hidden", "true");
      xi.title = "In the best XI: the club rating averages these 11 players";
      who.append(xi, el("span", "sr-only", "In the best XI: "));
    }
    who.append(p.name);
    const age = el("td", "num", `${p.age}`);
    if (p.age_change) age.appendChild(el("span", "mg-aged", ` (+${p.age_change})`));
    const rating = el("td", "num", `${p.overall}`);
    if (p.season_change) {
      rating.appendChild(el("span", `mg-growth ${p.season_change > 0 ? "is-up" : "is-down"}`,
                            ` ${p.season_change > 0 ? "+" : ""}${p.season_change.toFixed(1)}`));   // as on My Team
    }
    row.append(who, el("td", "", short[p.role] || p.role), age, rating);
    tbody.appendChild(row);
  });
  table.append(thead, tbody);
  wrap.appendChild(table);
  body.appendChild(wrap);
  body.appendChild(el("p", "sim-muted sim-small mg-club-note",
    club.league_status === "finished"
      ? "Coloured figures: the change at the season end, against the values this league's season started with."
      : "Coloured figures appear once the season ends: every player in the game is then a year older and his rating moves."));
}

// ---------------------------------------------------------------- lineup
async function loadLineup() {
  lg.lineup = await api("/api/lineup");
  const select = $("lu-formation");
  if (!select.options.length) {
    lg.lineup.formations.forEach((f) => { const o = el("option", "", f); o.value = f; select.appendChild(o); });
  }
  select.value = lg.lineup.formation;
  lg.selected = new Set(lg.lineup.starter_ids);
  renderLineup();
  TacticsUI.selected = () => [...lg.selected];
  TacticsUI.onXIChange = (order) => {                       // a bench swap on the pitch changes the XI
    lg.selected = new Set(order);
    document.querySelectorAll("#lu-players input[data-player-id]").forEach((input) => {
      input.checked = lg.selected.has(Number(input.dataset.playerId));
    });
    updateLineupState(false);
  };
  await TacticsUI.setFromLineup(lg.lineup);
}

function needed() {
  const [d, m, a] = $("lu-formation").value.split("-").map(Number);
  return { Goalkeeper: 1, Defender: d, Midfielder: m, Attacker: a };
}

// Builds the checkbox list (on load / formation change). Ticking a box only updates the state,
// so keyboard focus stays where it is.
function renderLineup() {
  const box = $("lu-players");
  box.replaceChildren();
  const need = needed();
  ROLE_ORDER.forEach((role) => {
    const group = el("div", "mg-lineup-role");
    group.appendChild(el("h4", "", `${role}s: pick ${need[role]}`));
    lg.lineup.players.filter((p) => p.role === role).forEach((p) => {
      const label = el("label", "mg-pick");
      const input = el("input");
      input.type = "checkbox";
      input.dataset.playerId = p.id;
      input.checked = lg.selected.has(p.id);
      input.addEventListener("change", () => {
        if (input.checked) lg.selected.add(p.id); else lg.selected.delete(p.id);
        updateLineupState();
      });
      label.append(input, el("span", "", `${p.name} (${p.overall})`));
      group.appendChild(label);
    });
    box.appendChild(group);
  });
  updateLineupState();
}

function updateLineupState(refreshTactics = true) {
  const need = needed();
  const problems = [];
  ROLE_ORDER.forEach((role) => {
    const picked = lg.lineup.players.filter((p) => p.role === role && lg.selected.has(p.id)).length;
    if (picked !== need[role]) problems.push(`${need[role]} ${ROLE_SHORT[role]} (${picked} picked)`);
  });
  document.querySelectorAll("#lu-players input[data-player-id]").forEach((input) => {
    input.closest("label").classList.toggle("is-on", input.checked);
  });
  $("lu-count").textContent = problems.length ? `Needs: ${problems.join(", ")}` : "Lineup is valid.";
  $("lu-save").disabled = problems.length > 0;
  $("tc-save-xi").disabled = problems.length > 0;
  if (!problems.length && TacticsUI.lineup && refreshTactics) {
    TacticsUI.syncSelection([...lg.selected]);              // newcomers fill the empty spots of their line
    clearTimeout(TacticsUI.timer);
    TacticsUI.timer = setTimeout(() => TacticsUI.refresh(true), 250);
  }
}

// Save sends the XI in slot order (v6-C2): the existing route stores it in starter_ids, and validates it again.
async function saveLineup(quiet = false) {
  const ids = [...lg.selected];
  const ordered = TacticsUI.orderMatches(ids);
  lg.lineup = await api("/api/lineup", "PUT", { formation: $("lu-formation").value,
                                                starter_ids: ordered ? TacticsUI.order : ids, slot_order: ordered,
                                                tactics: TacticsUI.current() });
  lg.selected = new Set(lg.lineup.starter_ids);
  TacticsUI.lineup = lg.lineup;
  TacticsUI.markSaved(lg.lineup);
  updateLineupState(false);
  TacticsUI.markUnsaved();
  if (!quiet) toast("Lineup and tactics saved", "ok");
}

// ---------------------------------------------------------------- honours
function renderHonours(h) {
  const section = $("honours");
  section.hidden = h.summary.seasons === 0;
  if (section.hidden) return;
  const s = h.summary;
  const tile = (value, label, gold) => {
    const t = el("div", "mg-tile" + (gold ? " is-gold" : ""));
    t.append(el("b", "", value), el("span", "", label));
    return t;
  };
  $("hon-stats").replaceChildren(
    tile(`🏆 ${s.titles}`, s.titles === 1 ? "title" : "titles", s.titles > 0),
    tile(s.seasons, s.seasons === 1 ? "season" : "seasons"),
    tile(s.best_finish ? ordinal(s.best_finish) : "-", "best finish"),
    tile(`${s.win_rate}%`, "matches won"),
    tile(`${s.goals_for}-${s.goals_against}`, "goals"),
    tile(s.points, "points"));
  $("hon-titles").textContent = s.titles_text +
    (s.earlier_titles.length ? ` · before divisions: ${s.earlier_titles.map((e) => `${e.tier} ${e.titles}`).join(", ")}` : "");
  const trophies = $("hon-trophies");
  trophies.replaceChildren();
  h.seasons.filter((r) => r.champion).forEach((r) => {
    const t = el("div", "mg-trophy");
    t.append(el("span", "cup", r.division === "A" ? "👑" : "🏆"), el("span", "", r.league_name), el("span", "sim-muted", `${r.points} pts`));
    trophies.appendChild(t);
  });
  if (!trophies.children.length) trophies.appendChild(el("p", "sim-muted sim-small", "No trophies yet. Win a league to fill the cabinet."));
  const badges = $("hon-badges");
  badges.replaceChildren(...h.badges.map((b) => {
    const node = el("div", "mg-badge" + (b.earned ? " is-earned" : ""));
    node.title = b.earned ? `Earned ${b.times}x, first in ${b.first}` : "Not earned yet";
    node.append(el("span", "icon", b.icon), el("b", "", b.name + (b.times > 1 ? ` ×${b.times}` : "")), el("span", "", b.description));
    return node;
  }));
  const body = $("hon-history");
  body.replaceChildren(...h.seasons.map((r) => {
    const row = el("tr", r.champion ? "pos-1" : "");
    row.append(el("td", "", r.division ? r.league_name : `${r.league_name} (${r.tier} tier)`), el("td", "num", `${ordinal(r.position)} / ${r.clubs}`),
               el("td", "num", r.won), el("td", "num", r.drawn), el("td", "num", r.lost),
               el("td", "num", `${r.goals_for}-${r.goals_against}`), el("td", "num", r.points));
    return row;
  }));
}

// ---------------------------------------------------------------- notifications
function renderNotes(notes) {
  const list = $("notes");
  list.replaceChildren();
  if (!notes.length) list.appendChild(el("li", "sim-muted", "Nothing yet."));
  notes.slice(0, 12).forEach((n) => {
    const item = el("li", n.is_read ? "" : "is-unread", n.text + " ");
    if (n.href && n.href.startsWith("match.html")) {                 // v6-C7d: the report page (href, mapped by the server)
      const a = el("a", "", "Watch");
      a.href = n.href;
      item.appendChild(a);
    }
    list.appendChild(item);
  });
}

window.addEventListener("DOMContentLoaded", async () => {
  const clubDialog = $("club-dialog");                         // v6-C8c
  $("club-close").addEventListener("click", () => clubDialog.close());
  clubDialog.addEventListener("click", (e) => { if (e.target === clubDialog) clubDialog.close(); });
  try {
    await requireLogin();
    await refresh();
  } catch (err) {
    if (err.message !== "Not signed in") toast(err.message, "error");
    return;
  }
  $("join-btn").addEventListener("click", async () => {
    try { await api("/api/league/join", "POST", {}); await refresh(); } catch (err) { toast(err.message, "error"); }
  });
  $("start-btn").addEventListener("click", async () => {
    try { await api("/api/league/start", "POST", {}); await refresh(); toast("Season started!", "ok"); }
    catch (err) { toast(err.message, "error"); }
  });
  $("md-select").addEventListener("change", (e) => { e.target.dataset.touched = "1"; renderFixtures(lg.view); });
  $("lu-formation").addEventListener("change", async () => {
    // switching formation picks the best XI for it; full-back roles are remembered while in a back three/five
    const remembered = TacticsUI.current();
    try {
      lg.lineup = await api("/api/lineup", "PUT", { formation: $("lu-formation").value, tactics: remembered });
      lg.selected = new Set(lg.lineup.starter_ids);
      renderLineup();
      // roles the new formation can hold come back as they were (the server reset the ones it cannot)
      const can = rolesAvailable($("lu-formation").value);
      const keep = {};
      if (can.fullbacks) Object.assign(keep, { fullback_left: remembered.fullback_left,
                                               fullback_right: remembered.fullback_right, cb_style: remembered.cb_style });
      if (can.wingers) ["winger_left", "winger_right", "winger_left_width", "winger_right_width"].forEach((k) => { keep[k] = remembered[k]; });
      if (can.third_midfielder || remembered.cam_role !== "third_midfielder") keep.cam_role = remembered.cam_role;
      lg.lineup.tactics = { ...lg.lineup.tactics, ...keep };
      await TacticsUI.setFromLineup(lg.lineup);
      toast("Best XI picked for " + $("lu-formation").value, "ok");
    } catch (err) { toast(err.message, "error"); }
  });
  $("lu-auto").addEventListener("click", async () => {
    try {
      lg.lineup = await api("/api/lineup", "PUT", { formation: $("lu-formation").value, tactics: TacticsUI.current() });
      lg.selected = new Set(lg.lineup.starter_ids);
      renderLineup();
      await TacticsUI.setFromLineup(lg.lineup);
      toast("Best XI picked", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
  $("tc-save").addEventListener("click", () => saveLineup().catch((err) => toast(err.message, "error")));
  $("tc-save-xi").addEventListener("click", () => saveLineup().catch((err) => toast(err.message, "error")));
  tacticsWiring();
  $("lu-save").addEventListener("click", () => saveLineup().catch((err) => toast(err.message, "error")));
  $("notes-read").addEventListener("click", async () => {
    try { await api("/api/notifications/read", "POST", {}); await refresh(); } catch (err) { toast(err.message, "error"); }
  });
});
