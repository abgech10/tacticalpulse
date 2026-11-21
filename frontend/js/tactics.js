// Tactics card on the league page (Sprint 5, slice 1). Uses helpers from app.js ($, el, api, toast).
// Every number shown comes from POST /api/tactics/preview, which uses the same compute_effects as the engine.
const SVGNS = "http://www.w3.org/2000/svg";
const FIT_LETTER = { good: "G", ok: "O", poor: "P" };
const FIT_WORD = { good: "Good", ok: "OK", poor: "Poor" };
// v6-C2: every role setting, its select and its neutral value
const ROLE_CONTROLS = {
  fullback_left: ["tc-fbl", "default"], fullback_right: ["tc-fbr", "default"], cb_style: ["tc-cb", "default"],
  defensive_line: ["tc-line", "medium"], pressing: ["tc-press", "medium"], cb_distribution: ["tc-cbd", "default"],
  dm_marking: ["tc-dmm", "default"], dm_passing: ["tc-dmp", "default"], cam_role: ["tc-cam", "default"],
  winger_left: ["tc-wls", "default"], winger_right: ["tc-wrs", "default"], winger_left_width: ["tc-wlw", "default"],
  winger_right_width: ["tc-wrw", "default"], striker: ["tc-st", "default"],
};
// short tag drawn above a player on the pitch
const JOB_TAG = { overlapping: "Overlap", underlapping: "Underlap", inverted: "Invert", stay_back_three: "Back 3",
  ball_playing: "Ball-play", stopper: "Stopper", build_up: "Build-up", release_medium: "Medium ball", clear_long: "Clear long",
  zonal: "Zonal", man: "Man-mark", vertical: "Vertical", retain: "Retain", long_ball: "Long ball", drift_wide: "10 wide",
  stay_central: "10 central", free_roam: "10 roam", third_midfielder: "10 deep", dribble: "Dribble", early_cross: "Cross",
  accurate_pass: "Pass", wide: "Wide", narrow: "Narrow", false_nine: "False 9" };

// Which controls a formation can use (mirrors backend/tactics.available_roles; the server resets the rest anyway).
function rolesAvailable(formation) {
  return { fullbacks: formation.startsWith("4"), wingers: formation !== "5-3-2",
           third_midfielder: ["4-5-1", "3-5-2", "4-4-2"].includes(formation) };
}

const TacticsUI = {
  lineup: null,          // the /api/lineup payload
  preview: null,         // the last /api/tactics/preview payload
  selected: () => [],    // set by league.js: the currently ticked starter ids
  timer: null,

  current() {
    const out = {};
    Object.entries(ROLE_CONTROLS).forEach(([field, [id, neutral]]) => { out[field] = $(id).value || neutral; });
    return out;
  },

  setFromLineup(lineup) {
    this.lineup = lineup;
    this.markSaved(lineup);
    const t = lineup.tactics || {};
    Object.entries(ROLE_CONTROLS).forEach(([field, [id, neutral]]) => { $(id).value = t[field] || neutral; });
    this.toggleBackFour();
    return this.refresh(false);
  },

  toggleBackFour() {
    const can = rolesAvailable($("lu-formation").value);
    $("tc-fb-group").hidden = !can.fullbacks;
    $("tc-cb-group").hidden = !can.fullbacks;
    $("tc-fb-note").hidden = can.fullbacks;
    $("tc-wing-group").hidden = !can.wingers;
    $("tc-wing-note").hidden = can.wingers;
    const third = $("tc-cam").querySelector('option[value="third_midfielder"]');
    third.disabled = !can.third_midfielder;
    if (!can.third_midfielder && $("tc-cam").value === "third_midfielder") $("tc-cam").value = "default";
    $("tc-cam-note").hidden = can.third_midfielder;
  },

  // Ask the server what the current choices do, then redraw everything. With a working slot order (Part B) the
  // preview places each player in his chosen spot; otherwise the server places them and we adopt its order.
  async refresh(announce = true, auto = false) {
    const ids = this.selected();
    const useOrder = !auto && this.orderMatches(ids);
    const body = { formation: $("lu-formation").value, tactics: this.current(),
                   starter_ids: auto ? null : useOrder ? this.order : (ids.length === 11 ? ids : null),
                   slot_order: useOrder };
    let preview;
    try {
      preview = await api("/api/tactics/preview", "POST", body);
    } catch (err) {
      $("tc-lines").replaceChildren(el("li", "fit-poor", err.message));
      return err;                                  // applyOrder puts the last good order back
    }
    this.adoptOrder(preview);
    const before = this.preview;
    this.preview = preview;
    this.renderPitch(preview);
    this.renderWarnings(preview);
    this.renderLines(preview);
    this.renderZones(preview);
    if (announce && before) this.announce(before.summary, preview.summary);
    return null;
  },

  // v6-C2 (A2): two chosen roles that collide are warned about where the choices are made
  renderWarnings(preview) {
    const box = $("tc-warnings");
    box.replaceChildren();
    (preview.interactions || []).forEach((i) => {
      const clash = i.kind === "collision";
      const item = el("p", clash ? "tc-warn" : "tc-combo");
      item.append(el("strong", "", clash ? "⚠ Roles collide: " : "✓ Roles combine: "), document.createTextNode(i.text + "."));
      box.appendChild(item);
    });
    box.hidden = !box.children.length;
  },

  // ------------------------------------------------------------- pitch
  drawMarkings(svg) {
    const add = (tag, attrs) => {
      const node = document.createElementNS(SVGNS, tag);
      Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
      svg.appendChild(node);
      return node;
    };
    for (let i = 0; i < 7; i += 2) add("rect", { x: 0, y: i * 20, width: 100, height: 20, class: "stripe" });
    add("rect", { x: 2, y: 2, width: 96, height: 136, class: "mark", rx: 1 });
    add("line", { x1: 2, y1: 70, x2: 98, y2: 70, class: "mark" });
    add("circle", { cx: 50, cy: 70, r: 9, class: "mark" });
    add("rect", { x: 26, y: 2, width: 48, height: 18, class: "mark" });
    add("rect", { x: 26, y: 120, width: 48, height: 18, class: "mark" });
    add("rect", { x: 39, y: 2, width: 22, height: 6, class: "mark" });
    add("rect", { x: 39, y: 132, width: 22, height: 6, class: "mark" });
    const defs = add("defs", {});
    const marker = document.createElementNS(SVGNS, "marker");
    [["id", "tc-head"], ["viewBox", "0 0 10 10"], ["refX", "8"], ["refY", "5"], ["markerWidth", "4"],
     ["markerHeight", "4"], ["orient", "auto-start-reverse"]].forEach(([k, v]) => marker.setAttribute(k, v));
    const tip = document.createElementNS(SVGNS, "path");
    tip.setAttribute("d", "M1 1 L9 5 L1 9 z");
    tip.setAttribute("fill", "#fff");
    marker.appendChild(tip);
    defs.appendChild(marker);
    const arrows = add("g", { id: "tc-arrows" });
    const players = add("g", { id: "tc-players" });
    return { arrows, players };
  },

  renderPitch(preview) {
    const svg = $("pitch");
    if (!svg.querySelector("#tc-players")) this.drawMarkings(svg);
    const layer = svg.querySelector("#tc-players");
    const existing = new Map([...layer.children].map((g) => [g.dataset.playerId, g]));
    const keep = new Set();
    const ordered = [], from = new Map();          // nodes in slot order, and where each existing one was drawn
    this.slotsByIndex(preview).forEach((s) => {
      const key = String(s.player_id ?? s.name);
      keep.add(key);
      let g = existing.get(key);
      if (!g) {
        g = document.createElementNS(SVGNS, "g");
        g.dataset.playerId = key;
        g.setAttribute("class", "tc-player");
        g.setAttribute("tabindex", "0");
        g.setAttribute("role", "button");
        const ring = document.createElementNS(SVGNS, "circle");
        ring.setAttribute("r", "5.6");
        ring.setAttribute("class", "ring");
        const dot = document.createElementNS(SVGNS, "circle");
        dot.setAttribute("r", "4");
        dot.setAttribute("class", "dot");
        const letter = document.createElementNS(SVGNS, "text");
        letter.setAttribute("class", "letter");
        const name = document.createElementNS(SVGNS, "text");
        name.setAttribute("class", "name");
        name.setAttribute("y", "8.6");
        const job = document.createElementNS(SVGNS, "text");
        job.setAttribute("class", "job");
        job.setAttribute("y", "-6.6");
        g.append(ring, dot, letter, name, job);
        g.addEventListener("pointerdown", (e) => this.dragStart(e, g));
        g.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this.activate({ kind: "slot", index: g._slot.index }); }
          if (e.key === "Escape") this.cancelPick();
        });
        g.style.transform = `translate(50px, 140px)`;          // new players run on from their own goal line
        layer.appendChild(g);
        requestAnimationFrame(() => { g.style.transform = `translate(${s.x}px, ${s.y}px)`; });
      } else {
        from.set(g, g.style.transform);
        g.style.transform = `translate(${s.x}px, ${s.y}px)`;
      }
      ordered.push(g);
      g._slot = s;
      g.dataset.index = s.index;
      const ring = g.querySelector(".ring");
      ring.setAttribute("class", "ring" + (s.fit ? ` fit-${s.fit}` : ""));
      ring.style.opacity = s.fit ? 1 : 0;
      g.querySelector(".letter").textContent = s.fit ? FIT_LETTER[s.fit] : s.slot;
      g.querySelector(".letter").style.fontSize = s.fit ? "3.2px" : "2.2px";
      g.querySelector(".name").textContent = s.name.split(" ").slice(-1)[0];
      g.querySelector(".job").textContent = s.job ? (JOB_TAG[s.job] || s.job) : "";
      g.setAttribute("aria-label", this.slotLabel(s));
      g.classList.toggle("is-picked", !!this.pick && this.pick.kind === "slot" && this.pick.index === s.index);
    });
    existing.forEach((g, key) => { if (!keep.has(key)) g.remove(); });
    this.keepTabOrder(layer, ordered, from);
    this.renderArrows(preview);
    this.renderBench();
  },

  // After a swap the Tab order follows the pitch again (goalkeeper, then each line from left to right). A node that
  // moves in the page loses keyboard focus and its CSS transition, so focus is put back and the move is animated here.
  keepTabOrder(layer, ordered, from) {
    if (ordered.every((g, i) => layer.children[i] === g)) return;
    const focused = document.activeElement;
    const still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    ordered.forEach((g, i) => {
      if (layer.children[i] === g) return;
      layer.insertBefore(g, layer.children[i] || null);
      const start = from.get(g);
      if (!still && start && start !== g.style.transform && g.animate) {
        g.animate([{ transform: start }, { transform: g.style.transform }], { duration: 600, easing: "ease" });
      }
    });
    if (focused && layer.contains(focused)) focused.focus({ preventScroll: true });
  },

  // "Left back, Smith" (+ his role and fit) - the accessible name of a spot
  slotLabel(s) {
    return `${s.slot_name || s.slot}, ${s.name}` + (s.job_label ? `, ${s.job_label}` : "") + (s.fit ? `, fit ${FIT_WORD[s.fit]}` : "");
  },

  slotsByIndex(preview) {
    return [...(preview || this.preview).slots].sort((a, b) => a.index - b.index);
  },

  // ------------------------------------------------------------- Part B: the XI in slot order
  order: null,          // player ids by slot index: what Save stores (starter_ids in slot order)
  savedOrder: null,     // the order as last loaded or saved
  pick: null,           // tap / keyboard selection: {kind: "slot", index} or {kind: "bench", id}
  onXIChange: null,     // set by league.js: keeps the lineup checkboxes in step with bench swaps

  orderMatches(ids) {
    return !!this.order && this.order.length === 11 && ids.length === 11 && ids.every((id) => this.order.includes(id));
  },

  adoptOrder(preview) {
    const order = this.slotsByIndex(preview).map((s) => s.player_id);
    if (!this.orderMatches(order)) this.order = order;
    if (!this.savedOrder) this.savedOrder = this.lineup && this.lineup.slot_order ? [...this.lineup.starter_ids] : [...order];
    this.markUnsaved();
  },

  // called after loading or saving: what the server holds is now "saved"
  markSaved(lineup) {
    this.order = lineup.slot_order ? [...lineup.starter_ids] : null;
    this.savedOrder = lineup.slot_order ? [...lineup.starter_ids] : null;
    this.pick = null;
  },

  markUnsaved() {
    const changed = !!this.order && !!this.savedOrder && this.order.some((id, i) => id !== this.savedOrder[i]);
    $("tc-unsaved").hidden = !changed;
  },

  player(id) { return this.lineup.players.find((p) => p.id === id); },

  benchPlayers() {
    const on = new Set(this.order || []);
    return this.lineup.players.filter((p) => !on.has(p.id));
  },

  renderBench() {
    const box = $("tc-bench");
    if (!this.lineup) return;
    box.replaceChildren();
    this.benchPlayers().forEach((p) => {
      const b = el("button", "tc-bench-player", `${p.name} (${ROLE_SHORT[p.role]})`);
      b.type = "button";
      b.dataset.benchId = p.id;
      b.setAttribute("aria-label", `Bench, ${p.name}, ${p.role.toLowerCase()}`);
      b.classList.toggle("is-picked", !!this.pick && this.pick.kind === "bench" && this.pick.id === p.id);
      b.addEventListener("click", () => this.activate({ kind: "bench", id: p.id }));
      b.addEventListener("keydown", (e) => { if (e.key === "Escape") this.cancelPick(); });
      box.appendChild(b);
    });
  },

  describe(item) {
    if (item.kind === "bench") return `${this.player(item.id).name} (bench)`;
    const s = this.slotsByIndex()[item.index];
    return `${s.name} (${s.slot_name})`;
  },

  // tap / keyboard: first choice selects, second swaps; the same one again cancels
  activate(item) {
    if (!this.pick) {
      this.pick = item;
      $("pitch-caption").textContent = `Selected ${this.describe(item)}. Now choose a spot on the pitch` +
        (item.kind === "slot" ? " or a bench player" : "") + " to swap with. Escape cancels.";
      this.renderPitch(this.preview);
      return;
    }
    const first = this.pick;
    this.pick = null;
    if (first.kind === item.kind && (first.index === item.index && first.id === item.id)) {
      this.explain(item);
      this.renderPitch(this.preview);
      return;
    }
    this.trySwap(first, item);
  },

  cancelPick() {
    if (!this.pick) return;
    this.pick = null;
    $("pitch-caption").textContent = "Selection cancelled.";
    this.renderPitch(this.preview);
  },

  // Only legal swaps: a player may only take a spot of his own line, so the formation keeps its shape.
  trySwap(a, b) {
    if (a.kind === "bench" && b.kind === "bench") return this.refuse("Choose a spot on the pitch to bring a bench player on.");
    const [slotItem, other] = a.kind === "slot" ? [a, b] : [b, a];
    const slots = this.slotsByIndex();
    const s = slots[slotItem.index];
    const order = [...this.order];
    if (other.kind === "slot") {
      const t = slots[other.index];
      const ps = this.player(order[slotItem.index]), pt = this.player(order[other.index]);
      if (ps.role !== t.role || pt.role !== s.role) {
        const [who, spot] = ps.role !== t.role ? [ps, t] : [pt, s];
        return this.refuse(`${who.name} is a ${who.role.toLowerCase()} and can't take a ${spot.role.toLowerCase()}'s spot ` +
                           `(${spot.slot_name}): the ${$("lu-formation").value} would lose its shape.`);
      }
      [order[slotItem.index], order[other.index]] = [order[other.index], order[slotItem.index]];
      this.applyOrder(order, `${ps.name} and ${pt.name} swapped spots.`);
    } else {
      const incoming = this.player(other.id), outgoing = this.player(order[slotItem.index]);
      if (incoming.role !== s.role) {
        return this.refuse(`${incoming.name} is a ${incoming.role.toLowerCase()} and can't take a ${s.role.toLowerCase()}'s ` +
                           `spot (${s.slot_name}): the ${$("lu-formation").value} would lose its shape.`);
      }
      order[slotItem.index] = incoming.id;
      this.applyOrder(order, `${incoming.name} comes in for ${outgoing.name} (${s.slot_name}).`);
    }
  },

  refuse(message) {
    toast(message, "error");
    $("pitch-caption").textContent = message;
    this.renderPitch(this.preview);                         // the dragged player snaps back
  },

  async applyOrder(order, message) {
    const previous = this.order;
    this.order = order;
    if (this.onXIChange) this.onXIChange(order);
    this.markUnsaved();
    const failed = await this.refresh(false);
    if (failed) {                                  // the server refused the placement: keep the last good one
      this.order = previous;
      if (this.onXIChange) this.onXIChange(previous);
      this.markUnsaved();
      await this.refresh(false);
      return this.refuse(failed.message);
    }
    $("pitch-caption").textContent = message + " Not saved yet: press Save to keep it.";
  },

  // Reset to auto: the automatic XI for the formation, placed by the server (not saved until Save).
  async resetToAuto() {
    this.order = null;
    this.pick = null;
    await this.refresh(false, true);
    if (this.onXIChange) this.onXIChange(this.order);
    this.markUnsaved();
    $("pitch-caption").textContent = "Automatic XI for the " + $("lu-formation").value + ". Not saved yet: press Save to keep it.";
  },

  // a checkbox change in the lineup card: keep everyone in his spot, newcomers fill the empty spots of their line
  syncSelection(ids) {
    if (!this.order || this.orderMatches(ids) || !this.preview) return;
    const slots = this.slotsByIndex();
    const order = this.order.map((id) => (ids.includes(id) ? id : null));
    const newcomers = ids.filter((id) => !order.includes(id));
    order.forEach((id, i) => {
      if (id !== null) return;
      const k = newcomers.findIndex((n) => this.player(n).role === slots[i].role);
      if (k >= 0) order[i] = newcomers.splice(k, 1)[0];
    });
    this.order = order.every((id) => id !== null) ? order : null;
    this.markUnsaved();
  },

  // ---- drag and drop (mouse and touch: pointer events)
  dragStart(e, g) {
    if (e.button !== undefined && e.button !== 0) return;
    const svg = $("pitch");
    const start = { x: e.clientX, y: e.clientY };
    let moved = false;
    const toSvg = (ev) => {
      const pt = svg.createSVGPoint();
      pt.x = ev.clientX; pt.y = ev.clientY;
      return pt.matrixTransform(svg.getScreenCTM().inverse());
    };
    g.setPointerCapture(e.pointerId);
    const move = (ev) => {
      if (!moved && Math.hypot(ev.clientX - start.x, ev.clientY - start.y) < 6) return;
      moved = true;
      g.classList.add("is-dragging");
      const p = toSvg(ev);
      g.style.transform = `translate(${p.x}px, ${p.y}px)`;
    };
    const up = (ev) => {
      g.removeEventListener("pointermove", move);
      g.removeEventListener("pointerup", up);
      g.removeEventListener("pointercancel", up);
      g.classList.remove("is-dragging");
      const from = { kind: "slot", index: g._slot.index };
      if (!moved) return this.activate(from);                 // a tap: select, or swap with the selection
      this.pick = null;
      const target = this.dropTarget(ev, toSvg(ev), g);
      if (!target) return this.renderPitch(this.preview);      // dropped nowhere: snap back
      this.trySwap(from, target);
    };
    g.addEventListener("pointermove", move);
    g.addEventListener("pointerup", up);
    g.addEventListener("pointercancel", up);
  },

  dropTarget(ev, p, dragged) {
    dragged.style.pointerEvents = "none";
    const under = document.elementFromPoint(ev.clientX, ev.clientY);
    dragged.style.pointerEvents = "";
    const bench = under && under.closest("[data-bench-id]");
    if (bench) return { kind: "bench", id: Number(bench.dataset.benchId) };
    let best = null, bestD = 10;                                 // within 10 pitch units of a spot
    this.slotsByIndex().forEach((s) => {
      if (s.index === dragged._slot.index) return;
      const d = Math.hypot(s.x - p.x, s.y - p.y);
      if (d < bestD) { best = s; bestD = d; }
    });
    return best ? { kind: "slot", index: best.index } : null;
  },

  renderArrows(preview) {
    const layer = $("pitch").querySelector("#tc-arrows");
    layer.replaceChildren();
    const t = preview.tactics;
    const arrow = (d) => {
      const path = document.createElementNS(SVGNS, "path");
      path.setAttribute("d", d);
      path.setAttribute("class", "tc-arrow");
      path.setAttribute("marker-end", "url(#tc-head)");
      layer.appendChild(path);
    };
    preview.slots.forEach((s) => {
      const role = s.slot === "LB" ? t.fullback_left : s.slot === "RB" ? t.fullback_right : null;
      if (!role || role === "default") return;
      const inward = s.slot === "LB" ? 1 : -1;
      if (role === "overlapping") arrow(`M${s.x} ${s.y - 7} L${s.x} ${s.y - 42}`);
      if (role === "underlapping") arrow(`M${s.x} ${s.y - 7} Q${s.x + inward * 6} ${s.y - 24} ${s.x + inward * 12} ${s.y - 40}`);
      if (role === "inverted") arrow(`M${s.x} ${s.y - 7} Q${s.x} ${s.y - 26} ${s.x + inward * 22} ${s.y - 30}`);
      if (role === "stay_back_three") arrow(`M${s.x + inward * 6} ${s.y + 1} L${s.x + inward * 16} ${s.y + 5}`);
    });
  },

  explain(item) {
    if (item.kind === "bench") {
      const p = this.player(item.id);
      $("pitch-caption").textContent = `${p.name} (${p.role.toLowerCase()}, ${p.overall}) is on the bench.`;
      return;
    }
    const s = this.slotsByIndex()[item.index];
    $("pitch-caption").textContent = s.fit
      ? `${s.name} (${s.slot_name}) - ${s.job_label}: fit ${FIT_WORD[s.fit]}${s.reason ? ". " + s.reason : ""}.`
      : `${s.name} (${s.slot_name}${s.natural ? "" : ", out of position"}). No special role in this setup.`;
  },

  // ------------------------------------------------------------- lines, zones, toast
  renderLines(preview) {
    const list = $("tc-lines");
    list.replaceChildren();
    if (!preview.lines.length) {
      list.appendChild(el("li", "", "Balanced setup: no tactical bets, no extra risk."));
      return;
    }
    preview.lines.forEach((line) => {
      const item = el("li", line.fit ? `fit-${line.fit}` : "");
      if (line.fit) item.appendChild(el("span", `tc-fit fit-${line.fit}`, FIT_LETTER[line.fit]));
      item.appendChild(document.createTextNode(line.text));
      (line.why || []).forEach((w) => item.appendChild(el("span", "why",
        (w.startsWith("+") ? "Matchup bonus: " : "Matchup warning: ") + w.slice(2))));
      list.appendChild(item);
    });
  },

  renderZones(preview) {
    const box = $("zone-map");
    box.replaceChildren();
    const names = { L: "Left", C: "Centre", R: "Right" };
    $("zone-vs").textContent = preview.opponent ? `vs ${preview.opponent.name} (${preview.opponent.style_label})` : "";
    ["L", "C", "R"].forEach((lane) => {
      const zone = el("div", "tc-zone");
      let value, text;
      if (preview.advantage) {
        value = preview.advantage[lane];
        text = value > 0.3 ? "you are stronger" : value < -0.3 ? "they are stronger" : "even";
      } else {
        value = preview.zones[lane].attack - preview.zones[lane].defence;
        text = "attack minus defence";
      }
      const strength = Math.min(1, Math.abs(value) / 3);
      zone.style.backgroundColor = value >= 0 ? `rgba(34, 197, 94, ${0.15 + 0.45 * strength})`
                                              : `rgba(239, 68, 68, ${0.15 + 0.45 * strength})`;
      zone.append(el("span", "", names[lane]), el("b", "", (value > 0 ? "+" : "") + value.toFixed(1)), el("span", "", text));
      zone.setAttribute("aria-label", `${names[lane]} lane: ${value.toFixed(1)}, ${text}`);
      box.appendChild(zone);
    });
  },

  announce(a, b) {
    const parts = [];
    const pct = (x) => `${x > 0 ? "+" : ""}${Math.round(x * 100)}%`;
    const side = { L: "Left", C: "Centre", R: "Right" };
    ["L", "C", "R"].forEach((ln) => {
      const dw = b.lane_weight[ln] / a.lane_weight[ln] - 1;
      if (Math.abs(dw) >= 0.01) parts.push(`${side[ln]} attacks ${pct(dw)}`);
      const de = b.exposure[ln] - a.exposure[ln];
      if (Math.abs(de) >= 0.01) parts.push(`${side[ln]} counter risk ${pct(de)}`);
    });
    const dc = b.chance_mult / a.chance_mult - 1;
    if (Math.abs(dc) >= 0.01) parts.push(`chances ${pct(dc)}`);
    const dr = b.resistance_mult / a.resistance_mult - 1;
    if (Math.abs(dr) >= 0.01) parts.push(`defence ${pct(dr)}`);
    const df = b.foul_mult / a.foul_mult - 1;
    if (Math.abs(df) >= 0.01) parts.push(`fouls ${pct(df)}`);
    if (parts.length) toast(parts.join(" · "), "ok");
  },

  // ------------------------------------------------------------- scout and match report
  async scout(fixtureId) {
    const card = $("scout-card");
    try {
      const s = await api(`/api/fixtures/${fixtureId}/scout`);
      const body = $("scout-body");
      const head = el("p", "");
      head.append(el("span", "sc-style", s.style_label), document.createTextNode(` ${s.opponent} · ${s.formation}`));
      const notes = el("ul", "sc-notes");
      s.notes.forEach((n) => notes.appendChild(el("li", "", n)));
      body.replaceChildren(head, notes, el("p", "sc-tip", `Assistant's tip: ${s.tip}`));
      card.hidden = false;
    } catch (_) {
      card.hidden = true;
    }
  },

  impactList(result, side) {
    const lines = (result.tactics_impact && result.tactics_impact[side]) || [];
    const list = el("ul", "tc-impact");
    if (!lines.length) list.appendChild(el("li", "", "Balanced setup: no tactical bets were placed in this match."));
    lines.forEach((l) => list.appendChild(el("li", l.kind === "risk" ? "is-risk" : "", l.text)));
    return list;
  },
};

function tacticsWiring() {
  Object.values(ROLE_CONTROLS).forEach(([id]) => $(id).addEventListener("change", () => TacticsUI.refresh(true)));
  $("tc-reset").addEventListener("click", () => TacticsUI.resetToAuto().catch((err) => toast(err.message, "error")));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") TacticsUI.cancelPick(); });
}
