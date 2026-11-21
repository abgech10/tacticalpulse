// My Team: the squad builder (player market on the left, your squad on the right) and, since v6-C7d, the match play:
// Simulate (your due league match, live, or else a friendly against a club of your division), the lineup and friendlies.
const PAGE = 40;
const squadState = { squad: null, offset: 0, owned: new Set(), filterTimer: null };

function filters() {
  return new URLSearchParams({
    q: $("f-q").value.trim(), role: $("f-role").value, max_price: $("f-max").value, sort: $("f-sort").value,
    limit: PAGE, offset: squadState.offset,
  });
}

async function loadMarket(append = false) {
  if (!append) squadState.offset = 0;
  const players = await api("/api/players?" + filters());
  const body = $("market-body");
  if (!append) body.replaceChildren();
  players.forEach((p) => body.appendChild(marketRow(p)));
  $("more-btn").hidden = players.length < PAGE;
  if (!append && !players.length) {
    const row = el("tr");
    const cell = el("td", "sim-muted", "No players match these filters.");
    cell.colSpan = 5;
    row.appendChild(cell);
    body.appendChild(row);
  }
}

function marketRow(p) {
  const row = el("tr");
  const who = el("td");
  who.append(el("span", "", p.name), el("span", "mg-club", `${p.club} · ${p.age}`));
  const buyCell = el("td", "num");
  const button = el("button", "mg-small-btn mg-buy", squadState.owned.has(p.id) ? "Owned" : "Buy");
  button.type = "button";
  button.dataset.playerId = p.id;
  button.disabled = squadState.owned.has(p.id) || (squadState.squad && squadState.squad.locked);
  button.addEventListener("click", () => buy(p, button));
  buyCell.appendChild(button);
  row.append(who, cellWith(el("span", "mg-role", ROLE_SHORT[p.role])), el("td", "num", p.overall),
             el("td", "num", money(p.price)), buyCell);
  return row;
}

function cellWith(node) {
  const td = el("td");
  td.appendChild(node);
  return td;
}

async function buy(p, button) {
  button.disabled = true;
  try {
    renderSquad(await api("/api/squad/buy", "POST", { player_id: p.id }));
    refreshPlay();                                           // a squad change clears the saved lineup
    toast(`${p.name} signed for ${money(p.price)}`, "ok");
  } catch (err) {
    button.disabled = false;
    toast(err.message, "error");
  }
}

async function sell(p) {
  try {
    renderSquad(await api("/api/squad/sell", "POST", { player_id: p.id }));
    refreshPlay();
    toast(`${p.name} sold`, "ok");
  } catch (err) {
    toast(err.message, "error");
  }
}

// v6-C8b: the team rating's change since the season start (the server compares it with the stored season-start rating)
function ratingChange(r) {
  if (!r || r.season === null) return { cls: "is-none", text: "No season played yet" };
  if (r.change === null) return { cls: "is-none", text: "Season start not recorded" };
  const d = Math.abs(r.change).toFixed(1);
  if (r.change > 0) return { cls: "is-up", text: `▲ +${d} since season start`, label: `Up ${d} since the season start` };
  if (r.change < 0) return { cls: "is-down", text: `▼ −${d} since season start`, label: `Down ${d} since the season start` };
  return { cls: "is-same", text: "No change this season" };
}

function renderSquad(squad) {
  squadState.squad = squad;
  squadState.owned = new Set(squad.players.map((p) => p.id));
  $("sum-budget").textContent = money(squad.budget_left);
  $("sum-size").textContent = `${squad.players.length}/${squad.rules.size}`;
  $("sum-strength").textContent = squad.strength ? squad.strength.toFixed(1) : "-";   // v6-C8b: 61.0, as in the messages
  const change = ratingChange(squad.rating);
  const changeEl = $("sum-change");
  changeEl.className = `mg-change ${change.cls}`;
  changeEl.textContent = change.text;
  if (change.label) changeEl.setAttribute("aria-label", change.label); else changeEl.removeAttribute("aria-label");
  const chips = $("sum-roles");
  chips.replaceChildren();
  ROLE_ORDER.forEach((role) => {
    const need = squad.rules.roles[role];
    chips.appendChild(el("span", "mg-chip" + (squad.counts[role] === need ? " is-done" : ""),
                         `${ROLE_SHORT[role]} ${squad.counts[role]}/${need}`));
  });
  $("join-btn").hidden = !(squad.complete && !squad.locked);
  $("league-link").hidden = !squad.locked;
  $("sum-note").textContent = squad.locked
    ? "Your squad is locked during the season. It unlocks when the season ends."
    : squad.complete ? "Squad complete! Join a league to start playing." : "Players can be sold back for what you paid until you join a league.";

  const list = $("squad-list");
  list.replaceChildren();
  ROLE_ORDER.forEach((role) => {
    const group = el("div", "mg-group");
    group.appendChild(el("h3", "", `${role}s`));
    const mine = squad.players.filter((p) => p.role === role);
    mine.forEach((p) => {
      const row = el("div", "mg-row");
      const who = el("span");
      const name = el("span");
      if (p.in_best_xi) {                            // v6-C8b: one of the 11 players the team rating averages
        const xi = el("span", "mg-xi", "XI");
        xi.title = "In the best XI: counts in the team rating";
        xi.setAttribute("aria-hidden", "true");
        name.append(xi, el("span", "sr-only", "In the best XI: "));
      }
      name.append(`${p.name} (${p.overall}`);
      const moved = p.season_change;                 // v6-C8c: his change this season, from the one player pool
      if (moved) name.appendChild(el("span", `mg-growth ${moved > 0 ? "is-up" : "is-down"}`,
                                     ` ${moved > 0 ? "+" : ""}${moved.toFixed(1)}`));
      name.append(")");
      const meta = el("span", "mg-club", `${p.club} · ${p.age}`);
      if (p.age_change) meta.appendChild(el("span", "mg-aged", ` (+${p.age_change})`));   // older since the season began
      who.append(name, meta);
      if (moved) who.title = `${moved > 0 ? "Up" : "Down"} ${Math.abs(moved).toFixed(1)} since the season start; ` +
                             `${p.base_overall} in the original data`;
      const button = el("button", "mg-small-btn mg-sell", "Sell");
      button.type = "button";
      button.hidden = squad.locked;
      button.addEventListener("click", () => sell(p));
      row.append(who, el("span", "num", money(p.bought_price)), button);
      group.appendChild(row);
    });
    for (let i = mine.length; i < squad.rules.roles[role]; i++) group.appendChild(el("div", "mg-empty", "Empty place"));
    list.appendChild(group);
  });
  document.querySelectorAll("#market-body button[data-player-id]").forEach((b) => {
    const owned = squadState.owned.has(Number(b.dataset.playerId));
    b.textContent = owned ? "Owned" : "Buy";
    b.disabled = owned || squad.locked;
  });
}

// ---------------------------------------------------------------- play (v6-C7d)
const play = { status: null, lineup: null, opponents: null };
const OUTCOME = { W: "won", D: "drew", L: "lost" };

function renderStatus(st) {
  play.status = st;
  const button = $("simulate-btn");
  button.disabled = !st.available;
  $("simulate-reason").textContent = st.available ? "" : st.reason;
  const next = st.next;
  let text;
  if (!st.team_made) text = "Build your team first: complete the squad, then save a lineup below.";
  else if (next.kind === "league") {
    text = `Next: matchday ${next.matchday} in ${next.league_name}, ${next.venue === "home" ? "at home" : "away"} against ` +
      `${next.opponent}. Simulate kicks it off live: your assistant stops the match at 60', 75' and when you concede.`;
  } else {
    text = `No league match is due. Simulate plays a friendly against a club of your division (${next.division_name}).`;
  }
  $("play-next").textContent = text;
  $("play-league").textContent = st.league_note || "";
  const badge = $("sum-division");
  if (st.league) {
    divisionBadge(badge, st.league);
    $("sum-division-note").textContent = st.league.status === "finished" ? "last season" : "this season";
  } else if (st.division_by_rating) {
    divisionBadge(badge, { division_name: `Division ${st.division_by_rating}`, tier: st.division_by_rating, move: null });
    $("sum-division-note").textContent = "by rating, when you join";
  } else {
    badge.hidden = true;
    $("sum-division-note").textContent = "division (complete the squad)";
  }
}

function renderLineupBox(squad, lineup) {
  play.lineup = lineup;
  const select = $("lineup-formation");
  if (!select.options.length) {
    lineup.formations.forEach((f) => { const o = el("option", "", f); o.value = f; select.appendChild(o); });
  }
  select.value = lineup.formation;
  const complete = squad && squad.complete;
  select.disabled = $("lineup-save").disabled = !complete;
  $("lineup-save").textContent = lineup.saved ? "Replace with the best XI" : "Save the best XI";
  $("lineup-state").textContent = !complete
    ? "Complete your squad first: the lineup comes from your 16 players."
    : lineup.saved
      ? `Saved: ${lineup.formation}. Pick the XI yourself and set the tactics on the League page.`
      : "No lineup saved yet. Save the best XI for a formation (you can fine-tune it on the League page).";
}

function renderFriendlies(history) {
  $("fr-left").textContent = `${history.left_today} of ${history.limit} left today.`;
  const list = $("fr-history");
  list.replaceChildren();
  if (!history.friendlies.length) list.appendChild(el("li", "sim-muted", "No friendlies yet."));
  history.friendlies.forEach((f) => {
    const item = el("li");
    const link = el("a", "", `${f.tag}: you ${OUTCOME[f.outcome]} ${f.home_score}-${f.away_score} against ${f.opponent}`);
    link.href = f.link;
    item.append(link, el("span", "sim-muted sim-small", ` · Division ${f.division}`));
    list.appendChild(item);
  });
  const st = play.status;
  $("fr-play").disabled = !(st && st.team_made) || history.left_today === 0;
  $("fr-play").title = !(st && st.team_made) ? "Build your team first: a complete squad and a saved lineup"
    : history.left_today === 0 ? "No friendlies left today" : "";
}

function fillClubs() {
  const d = play.opponents.divisions.find((x) => x.division === $("fr-division").value);
  $("fr-club").replaceChildren(...d.opponents.map((c) => {
    const o = el("option", "", `${c.name} (${c.rating})`);
    o.value = c.id;
    return o;
  }));
}

async function refreshPlay() {
  const [st, lineup, history] = await Promise.all([api("/api/matches/simulate"), api("/api/lineup"), api("/api/friendlies")]);
  renderStatus(st);
  renderLineupBox(squadState.squad, lineup);
  if (!play.opponents) {
    play.opponents = await api("/api/friendlies/opponents");
    $("fr-division").replaceChildren(...play.opponents.divisions.map((d) => {
      const o = el("option", "", `${d.name} (average ${d.average})`);
      o.value = d.division;
      return o;
    }));
    $("fr-division").value = st.division_by_rating || "A";
    fillClubs();
  }
  renderFriendlies(history);
}

window.addEventListener("DOMContentLoaded", async () => {
  try {
    const me = await requireLogin();
    $("squad-title").textContent = me.user.club_name;
    renderSquad(await api("/api/squad"));
    await refreshPlay();
    await loadMarket();
  } catch (err) {
    if (err.message !== "Not signed in") toast(err.message, "error");
    return;
  }
  ["f-q", "f-max"].forEach((id) => $(id).addEventListener("input", () => {
    clearTimeout(squadState.filterTimer);
    squadState.filterTimer = setTimeout(() => loadMarket().catch((e) => toast(e.message, "error")), 300);
  }));
  ["f-role", "f-sort"].forEach((id) => $(id).addEventListener("change", () => loadMarket().catch((e) => toast(e.message, "error"))));
  $("more-btn").addEventListener("click", () => {
    squadState.offset += PAGE;
    loadMarket(true).catch((e) => toast(e.message, "error"));
  });
  $("join-btn").addEventListener("click", async () => {
    try {
      await api("/api/league/join", "POST", {});
      location.href = "league.html";
    } catch (err) { toast(err.message, "error"); }
  });
  $("simulate-btn").addEventListener("click", async (e) => {
    e.target.disabled = true;
    e.target.textContent = "Starting...";
    try {
      const r = await api("/api/matches/simulate", "POST", {});
      location.href = r.link;                                 // the live match, or the friendly's report
    } catch (err) {
      toast(err.message, "error");
      e.target.textContent = "Simulate";
      await refreshPlay().catch(() => {});
    }
  });
  $("lineup-save").addEventListener("click", async () => {
    try {
      await api("/api/lineup", "PUT", { formation: $("lineup-formation").value });
      renderSquad(await api("/api/squad"));          // v6-C8b: the summary is read again after every squad action
      await refreshPlay();
      toast(`Best XI saved for ${$("lineup-formation").value}`, "ok");
    } catch (err) { toast(err.message, "error"); }
  });
  $("fr-division").addEventListener("change", fillClubs);
  $("fr-play").addEventListener("click", async (e) => {
    e.target.disabled = true;
    try {
      const r = await api("/api/friendlies", "POST", { bot_team_id: Number($("fr-club").value) });
      location.href = `match.html?friendly=${r.friendly_id}`;
    } catch (err) {
      toast(err.message, "error");
      await refreshPlay().catch(() => {});
    }
  });
});
