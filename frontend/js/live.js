// Live coaching page (v6-A). Shows the match up to the current pause, then the assistant's pop-up.
// The server never sends events after the pause; refreshing the page resumes at the same moment.
const lv = { id: null, state: null, shown: 0, busy: false };
const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const STEP_MS = REDUCED ? 0 : 70;
const CALL_WORD = { good: "Good call", fair: "Fair call", poor: "Poor call", auto: "No answer" };
// v6-C7b "Change a player": the same words as the server's rules (backend/coaching.py)
const LINE_WORD = { Goalkeeper: "goal", Defender: "defence", Midfielder: "midfield", Attacker: "attack" };
const ROLE_NOUN = { Goalkeeper: "a goalkeeper", Defender: "a defender", Midfielder: "a midfielder", Attacker: "an attacker" };
const signed = (n) => (n >= 0 ? `+${n}` : `${n}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function showError(message) {
  const box = $("lv-error");
  box.textContent = message;
  box.hidden = false;
}

function line(ev) {
  if (ev.type === "MINUTE") return el("div", "sim-sep", `${ev.minute}'`);
  const row = el("div", `sim-line t-${ev.type}`);
  row.append(el("span", "sim-min", `${ev.minute}'`), el("span", "sim-badge", ev.type.replace(/_/g, " ")), el("span", "", ev.text));
  return row;
}

async function playEvents(events) {
  for (let i = lv.shown; i < events.length; i++) {
    const ev = events[i];
    $("lv-feed").prepend(line(ev));
    $("lv-min").textContent = ev.minute;
    $("lv-progress").style.width = `${Math.min(100, Math.round(ev.minute / 90 * 100))}%`;
    if (ev.score) { $("lv-hs").textContent = ev.score.home; $("lv-as").textContent = ev.score.away; }
    if (STEP_MS && ev.type !== "MINUTE") await sleep(STEP_MS);
  }
  lv.shown = events.length;
}

function renderBoard(s) {
  $("lv-board").hidden = $("lv-grid").hidden = false;
  $("lv-title").textContent = `${s.teams.home} vs ${s.teams.away}`;
  $("lv-home").textContent = s.teams.home;
  $("lv-away").textContent = s.teams.away;
  if (s.possession) {
    const h = Math.round(s.possession.home * 100);
    $("lv-poss-h").textContent = `${h}%`;
    $("lv-poss-a").textContent = `${100 - h}%`;
    $("lv-poss-bar").style.width = `${h}%`;
  }
}

function decisionItem(d) {
  const li = el("li");
  li.append(el("span", `lv-badge call-${d.call}`, CALL_WORD[d.call] || d.call),
            el("b", "", `${d.minute}' ${d.label}`), el("br"), el("span", "sim-small", d.reason));
  return li;
}

function renderDecisions(list, target) {
  const box = $(target);
  box.replaceChildren();
  if (!list.length) box.appendChild(el("li", "sim-muted", "No decisions yet."));
  list.forEach((d) => box.appendChild(decisionItem(d)));
}

function momentumLine(d) {
  const box = $("lv-mom");
  box.className = "lv-mom-line";
  if (!d || !d.momentum) { box.textContent = d ? d.message || "" : ""; return; }
  box.classList.add(d.momentum > 0 ? "is-good" : "is-poor");
  box.textContent = `${d.message} (from ${d.minute + 1}' to ${d.minute + (d.momentum_minutes || 10)}')`;   // older records: 10
}

function openDialog(pause) {
  const dlg = $("coach");
  $("coach-situation").textContent = pause.situation;
  $("coach-thinking").hidden = true;
  $("coach-verdict").hidden = true;
  const box = $("coach-options");
  box.replaceChildren();
  if (pause.why_fewer) box.appendChild(el("p", "sim-muted sim-small", pause.why_fewer));
  pause.options.forEach((o) => {
    const b = el("button", "lv-option");
    b.type = "button";
    b.dataset.option = o.id;
    b.append(el("b", "", o.label), el("span", "", o.detail), el("span", "pv", o.preview));
    b.addEventListener("click", () => decide(o.id));
    box.appendChild(b);
  });
  if (pause.change) box.appendChild(changeButton(pause.change));
  $("coach-picker").hidden = true;
  $("pick-off").replaceChildren();                 // v6-C7d fix: a new pause starts with a fresh, usable picker; the
  $("pick-on").replaceChildren();                  // previous decision had disabled its lists and Cancel for good
  setChoicesDisabled(false);
  box.hidden = false;
  if (!dlg.open) dlg.showModal();
  box.querySelector("button").focus();
}

async function decide(optionId, change) {
  if (lv.busy) return;
  lv.busy = true;
  const picking = !$("coach-picker").hidden;
  setChoicesDisabled(true);
  $("coach-thinking").hidden = false;
  try {
    const minute = lv.state && lv.state.pause ? lv.state.pause.minute : undefined;   // the pause this choice answers
    const body = { option_id: optionId, minute };
    if (change) body.change = change;                                                // v6-C7b: who comes off and on
    const s = await api(`/api/fixtures/${lv.id}/live/decide`, "POST", body);
    const d = s.verdict;
    $("coach-thinking").hidden = true;
    $("coach-options").hidden = true;
    $("coach-picker").hidden = true;
    const call = $("coach-call");
    call.className = `lv-call call-${d.call}`;
    call.textContent = `${CALL_WORD[d.call]}. ${d.message.replace(/^(Good|Fair|Poor) call\. /, "")}`;
    $("coach-reason").textContent = d.reason;
    $("coach-verdict").hidden = false;
    $("coach-continue").focus();
    lv.pending = s;
    momentumLine(d);
  } catch (err) {
    $("coach-thinking").hidden = true;
    setChoicesDisabled(false);
    if (picking) showPickError(err.message);                // a refused change: the match is unchanged
    else toast(err.message, "error");
  } finally {
    lv.busy = false;
  }
}

function setChoicesDisabled(off) {
  document.querySelectorAll(".lv-option").forEach((b) => { b.disabled = off || b.dataset.unavailable === "1"; });
  ["pick-off", "pick-on", "pick-cancel"].forEach((id) => { $(id).disabled = off; });
  $("pick-confirm").disabled = off || !pickReady();
}

// ---------------------------------------------------------------- v6-C7b: "Change a player"
function changeButton(ch) {
  const b = el("button", "lv-option lv-option-change");
  b.type = "button";
  b.id = "coach-change";
  b.dataset.option = "change";
  b.append(el("b", "", "Change a player"),
           el("span", "", ch.available ? "Choose who comes off and who comes on, in the same line."
                                       : `Substitution limit reached: ${ch.used} of ${ch.limit} used`),
           el("span", "pv", `Substitutions used: ${ch.used} of ${ch.limit}`));
  if (!ch.available) { b.disabled = true; b.dataset.unavailable = "1"; }     // greyed out, the reason stays readable
  b.addEventListener("click", openPicker);
  return b;
}

const pickedOff = () => { const v = $("pick-off").value; return v === "" ? null : lv.state.pause.change.off[Number(v)]; };
const pickedOn = () => { const v = $("pick-on").value; return v === "" ? null : lv.state.pause.change.on[Number(v)]; };

function sameLineMessage(out, inn) {
  if (out.role === inn.role) return "";
  if (out.role === "Goalkeeper" || inn.role === "Goalkeeper") return "A goalkeeper can only be swapped for a goalkeeper.";
  return `Same line only: ${out.name} is ${ROLE_NOUN[out.role]}, so bring on ${ROLE_NOUN[out.role]}. ` +
         `${inn.name} is ${ROLE_NOUN[inn.role]}.`;
}

function pickReady() {
  const out = pickedOff(), inn = pickedOn();
  return Boolean(out && inn && !sameLineMessage(out, inn));
}

function changePreview(out, inn) {
  const where = out.role === "Goalkeeper" ? "plays in goal" : `plays in ${LINE_WORD[out.role]}, at ${out.slot_name.toLowerCase()}`;
  return `${out.role}: ${out.rating} -> ${inn.rating} rating (${signed(inn.rating - out.rating)}); ${inn.name} ${where}.`;
}

function fillBench() {
  const ch = lv.state.pause.change, on = $("pick-on"), keep = on.value, out = pickedOff();
  on.replaceChildren(new Option("Choose a player", ""));
  ch.on.forEach((p, i) => {
    let text = `${p.name} (${p.role.toLowerCase()}, ${p.rating}`;
    if (!p.available) text += `, ${p.status}`;
    else if (out && out.role === p.role) text += `, ${signed(p.rating - out.rating)}`;
    else if (out) text += ", other line";
    const o = new Option(`${text})`, String(i));
    o.disabled = !p.available;
    on.appendChild(o);
  });
  on.value = keep;
}

function showPickError(message) {
  const box = $("pick-error");
  box.textContent = message;
  box.hidden = !message;
}

function updatePick() {
  const out = pickedOff(), inn = pickedOn();
  showPickError("");
  $("pick-preview").textContent = !out ? "Choose who comes off first." : !inn ? "Now choose who comes on." : "";
  if (!lv.state.pause.change.on.some((p) => p.available)) {
    $("pick-preview").textContent = "Nobody on the bench can come on now: everyone there is used or injured.";
  }
  if (out && inn) {
    const refusal = sameLineMessage(out, inn);
    if (refusal) showPickError(refusal);
    else $("pick-preview").textContent = changePreview(out, inn);
  }
  $("pick-confirm").disabled = !pickReady();
}

function openPicker() {
  const ch = lv.state.pause.change;
  const off = $("pick-off");
  ["pick-off", "pick-on", "pick-cancel"].forEach((id) => { $(id).disabled = false; });
  off.replaceChildren(new Option("Choose a player", ""));
  ch.off.forEach((p, i) => off.appendChild(new Option(`${p.slot_name}: ${p.name} (${p.role.toLowerCase()}, ${p.rating})`, String(i))));
  $("pick-on").replaceChildren();
  fillBench();
  $("coach-options").hidden = true;
  $("coach-picker").hidden = false;
  updatePick();
  off.focus();
}

function closePicker() {                                     // Cancel: nothing was sent, the match is unchanged
  $("coach-picker").hidden = true;
  $("coach-options").hidden = false;
  $("coach-change").focus();
}

async function show(s) {
  lv.state = s;
  renderBoard(s);
  renderDecisions(s.decisions || [], "lv-decisions");
  await playEvents(s.events || []);
  if (s.status === "paused") {
    openDialog(s.pause);
  } else {
    showReport(s);
  }
}

function showReport(s) {
  const dlg = $("coach");
  if (dlg.open) dlg.close();
  const r = s.report || {};
  $("lv-report").hidden = false;
  const score = r.score || s.score;
  $("lv-final").textContent = `Full time: ${s.teams.home} ${score.home}-${score.away} ${s.teams.away}` +
    (s.status === "abandoned" ? " (finished automatically: no answer in time)" : "");
  renderDecisions(r.decisions || s.decisions || [], "lv-report-decisions");
  const impact = (r.tactics_impact && r.tactics_impact[s.side]) || [];
  const list = el("ul", "tc-impact");
  if (!impact.length) list.appendChild(el("li", "", "Balanced setup: no tactical bets were placed."));
  impact.forEach((l) => list.appendChild(el("li", l.kind === "risk" ? "is-risk" : "", l.text)));
  $("lv-impact").replaceChildren(list);
  $("lv-replay").href = `match.html?fixture=${s.fixture_id}`;
  $("lv-report").scrollIntoView({ behavior: REDUCED ? "auto" : "smooth" });
}

// v6-C7d: not kicked off yet (the home page sends a manager here when his league match is due): show the match and
// let him kick off live or play it instantly. A match already played opens on its report.
async function kickOff(notStarted) {
  const status = await api("/api/matches/simulate");
  const next = status.next;
  if (!next || next.kind !== "league" || next.fixture_id !== lv.id) {
    try {
      await api(`/api/fixtures/${lv.id}`);                         // played already: the report
      location.replace(`match.html?fixture=${lv.id}`);
    } catch (_) { showError(notStarted.message); }
    return;
  }
  const me = (await api("/api/auth/me")).user.club_name;
  const [home, away] = next.venue === "home" ? [me, next.opponent] : [next.opponent, me];
  $("lv-title").textContent = `${home} vs ${away}`;
  $("lv-kickoff-heading").textContent = `Matchday ${next.matchday}: your next match`;
  $("lv-kickoff-text").textContent = `${next.league_name}: ${home} vs ${away} (you play ${next.venue}, against ` +
    `${next.opponent_is_bot ? "a computer club" : "another manager"}).`;
  $("lv-kickoff").hidden = false;
  $("lv-kickoff-live").addEventListener("click", async (e) => {
    e.target.disabled = true;
    try {
      const s = await api(`/api/fixtures/${lv.id}/live/start`, "POST", {});
      $("lv-kickoff").hidden = true;
      await show(s);
    } catch (err) { showError(err.message); e.target.disabled = false; }
  });
  $("lv-kickoff-instant").addEventListener("click", async (e) => {
    e.target.disabled = true;
    try {
      await api(`/api/fixtures/${lv.id}/play`, "POST", {});
      location.href = `match.html?fixture=${lv.id}`;
    } catch (err) { showError(err.message); e.target.disabled = false; }
  });
}

window.addEventListener("DOMContentLoaded", async () => {
  lv.id = Number(new URLSearchParams(location.search).get("fixture"));
  if (!lv.id) return showError("No match selected. Start a match from My Team or your league page.");
  try {
    await requireLogin();
    await show(await api(`/api/fixtures/${lv.id}/live`));
  } catch (err) {
    if (err.status === 404) {
      try { await kickOff(err); } catch (e2) { showError(e2.message); }
    } else if (err.message !== "Not signed in") showError(err.message);
  }
  $("coach-continue").addEventListener("click", async () => {
    $("coach").close();
    const next = lv.pending;
    lv.pending = null;
    if (next) await show(next);
  });
  // Escape would close the dialog without a decision; keep it open until the coach answers.
  $("coach").addEventListener("cancel", (e) => e.preventDefault());
  $("pick-off").addEventListener("change", () => { fillBench(); updatePick(); });
  $("pick-on").addEventListener("change", updatePick);
  $("pick-confirm").addEventListener("click", () => {
    const out = pickedOff(), inn = pickedOn();
    if (out && inn) decide("change", { out: out.name, in: inn.name });
  });
  $("pick-cancel").addEventListener("click", closePicker);
});
