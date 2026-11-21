"""
Live coaching (v6, slice A). Pure Python on top of the engine: no Flask, no database.

  next_pause(match, side, decisions)   play on until the next pause point (or full time)
  options_for(match, side)             the assistant's 3-4 options at a pause (deterministic)
  evaluate(match, side, options)       Layer 2: judge every option by EXPECTED result
  verdict(evaluation, chosen)          good / fair / poor call, momentum and the reason

Judging by expected result, not hindsight: each option is replayed EVAL_RUNS times from the
paused state with evaluation seeds derived from (match seed, minute, run number). They never
touch the real match's own random stream, so a lucky real outcome cannot make a call look good.
The same evaluation seeds are used for every option (common random numbers, as in the lab):
differences between options then come from the decision, not from luck. Same match seed + same
decisions => same pauses, options and verdicts.
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
from typing import Any, Dict, List, Optional

import statistics

from backend import engine as E
from backend.engine import Match, eligible
from backend.tactics import LANE_NAME, Tactics, compute_effects, fit_level, is_back_four, DEFAULT_FIT_THRESHOLDS

PAUSE_MINUTES = (60, 75)
MAX_PROMPTS = 4
MIN_PROMPT_GAP = 8          # GUESS: minutes between two pop-ups (back-to-back goals give one prompt)
EVAL_RUNS_MIN = 100         # GUESS: replays per option before checking whether the verdict is clear
EVAL_RUNS_MAX = 300         # GUESS: cap on replays per option (about 2 s for 4 options on a laptop)
EVAL_BLOCK = 50             # GUESS: replays added per round when a verdict is borderline
BORDERLINE_SE = 2.0         # borderline = within 2 standard errors of a margin (from the v6-A2 brief)
RESOLVE_BEST = False        # measured in v6-A2: resolving best-vs-runner-up near-ties doubled the time and never changed a verdict
EVAL_RUNS = EVAL_RUNS_MIN   # kept for older callers
GOOD_CALL_MARGIN = 0.10     # GUESS: within 0.10 expected points of the best option = good call
POOR_CALL_MARGIN = 0.30     # GUESS: 0.30 or more expected points below the best = poor call
GOAL_DIFF_WEIGHT = 0.15     # GUESS: value = expected points + 0.15 x expected goal difference, so damage
                            # limitation still counts when the points are already gone
MOMENTUM_MIN_GAP = 0.10     # GUESS (v6-C2, A4): momentum moves only when the choice mattered - a good call must beat
                            # the worst option on offer, and a poor call trail the best, by more than this many points
                            # of value. When every option is within it, any pick would have been a good call: no momentum.


def team_of(match: Match, side: str):
    return match.home if side == "home" else match.away


def score(match: Match, side: str):
    me, opp = team_of(match, side), team_of(match, "away" if side == "home" else "home")
    return me.score, opp.score


# ----------------------------------------------------------------- pauses
def next_pause(match: Match, side: str, decisions: List[Dict]) -> Optional[Dict[str, Any]]:
    """Play on from the current minute until a pause point; None at full time."""
    prompts = len(decisions)
    last = decisions[-1]["minute"] if decisions else None
    match.start()
    while not match.finished:
        events = match.step_minute()
        m = match.minute
        if match.finished:
            return None
        conceded = any(e["type"] == "GOAL" and e.get("team") not in (None, side) for e in events)
        reason = "minute" if m in PAUSE_MINUTES else "conceded" if conceded else None
        if reason and prompts < MAX_PROMPTS and (last is None or m - last >= MIN_PROMPT_GAP):
            return {"minute": m, "reason": reason}
    return None


def situation(match: Match, side: str, reason: str) -> str:
    me = team_of(match, side)
    opp = team_of(match, "away" if side == "home" else "home")
    sf, sa = score(match, side)
    state = f"{sf}-{sa} up" if sf > sa else f"{sf}-{sa} down" if sf < sa else f"level at {sf}-{sa}"
    lead = f"We have just conceded. {state.capitalize()}" if reason == "conceded" else state.capitalize()
    counters = sum(1 for e in match.events if e["type"] == "COUNTER" and e.get("exposed") == side)
    style = match.styles.get(opp, "balanced").replace("_", " ")
    extra = f" They have caught us on the counter {counters} time{'s' if counters != 1 else ''}." if counters else ""
    return f"{match.minute}', {lead}. {opp.name} play {style}.{extra}"


# ----------------------------------------------------------------- options
def _changed(t: Tactics, **kw) -> Dict[str, str]:
    return {**t.to_dict(), **kw}


def _effects_for(match: Match, team, tactics: Tactics):
    return compute_effects(tactics, team.formation, match.assigned(team), match.fit_thresholds,
                           match.styles.get(match.other(team), "balanced"),
                           match.tactics[match.other(team)].defensive_line)


def _preview(match: Match, team, new_tactics: Optional[Tactics]) -> str:
    """One line from the shared effect function: how the option changes the effects."""
    if new_tactics is None:
        return "No change: the current effects stay as they are."
    a, b = _effects_for(match, team, match.tactics[team]), _effects_for(match, team, new_tactics)
    pct = lambda x: f"{'+' if x >= 0 else ''}{round(x * 100)}%"
    parts = []
    dc = b.chance_mult / a.chance_mult - 1
    if abs(dc) >= 0.01:
        parts.append(f"chances {pct(dc)}")
    dr = b.resistance_mult / a.resistance_mult - 1
    if abs(dr) >= 0.01:
        parts.append(f"defence {pct(dr)}")
    for ln in ("L", "C", "R"):
        dw = b.lane_weight[ln] / a.lane_weight[ln] - 1
        if abs(dw) >= 0.01:
            parts.append(f"{LANE_NAME[ln]} attacks {pct(dw)}")
    de = sum(b.exposure.values()) - sum(a.exposure.values())
    if abs(de) >= 0.01:
        parts.append(f"counter risk {pct(de)}")
    df = b.foul_mult / a.foul_mult - 1
    if abs(df) >= 0.01:
        parts.append(f"fouls {pct(df)}")
    return ", ".join(parts) or "Small change to the effects."


OPTIONS_SHOWN = 3            # options besides "Keep as is"
SITUATION_BONUS = 0.05       # GUESS: heuristic bonus for the move that fits the scoreline
LEVEL = ("low", "medium", "high")


def _heuristic(match: Match, team, new: Tactics, sf: int, sa: int, counters: int) -> float:
    """Cheap ranking of a candidate (no replays): how much it moves attack and defence, weighted by the
    situation. Behind -> attack counts more; ahead or being countered -> defence counts more."""
    a, b = _effects_for(match, team, match.tactics[team]), _effects_for(match, team, new)
    attack = (b.chance_mult / a.chance_mult - 1) + 0.3 * sum(b.lane_weight[l] - a.lane_weight[l] for l in "LCR")
    defence = (b.resistance_mult / a.resistance_mult - 1) - 0.5 * (sum(b.exposure.values()) - sum(a.exposure.values()))
    w_att, w_def = (1.0, 0.3) if sf < sa else (0.3, 1.0) if sf > sa else (0.6, 0.6)
    if counters >= 2:
        w_def += 0.5
    return w_att * attack + w_def * defence


def options_for(match: Match, side: str) -> List[Dict[str, Any]]:
    """"Keep as is" plus the 3 best-ranked distinct, legal options (fewer only when the formation has no
    more levers; then `why_fewer` explains). Deterministic: same state, same options."""
    team = team_of(match, side)
    t = match.tactics[team]
    sf, sa = score(match, side)
    back_four = is_back_four(team.formation)
    counters = sum(1 for e in match.events if e["type"] == "COUNTER" and e.get("exposed") == side)
    th = match.fit_thresholds or DEFAULT_FIT_THRESHOLDS
    cands: List[Dict[str, Any]] = []

    def cand(oid, label, detail, lever, situational=False, **changes):
        new = Tactics.from_dict(_changed(t, **changes)).for_formation(team.formation)
        if new == t:
            return
        score_ = _heuristic(match, team, new, sf, sa, counters) + (SITUATION_BONUS if situational else 0.0)
        cands.append({"id": oid, "label": label, "detail": detail, "lever": lever, "score": score_,
                      "change": {"tactics": new.to_dict()}, "preview": _preview(match, team, new)})

    # situational moves
    if sf < sa:
        cand("push", "Push forward", "Press high and squeeze up to win the ball back near their goal.", "press",
             True, pressing="high", defensive_line="high")
    elif sf > sa:
        extra = {"fullback_left": "stay_back_three", "fullback_right": "stay_back_three"} if back_four else {}
        cand("protect", "Protect the lead", "Drop deeper and keep the full-backs at home.", "line", True,
             pressing="low", defensive_line="low", **extra)
    if back_four and counters >= 2 and ("overlapping" in (t.fullback_left, t.fullback_right) or t.defensive_line == "high"):
        cand("tuck", "Tuck the full-backs in", "Stop the counters: full-backs stay back, line drops to medium.",
             "fullbacks", True, fullback_left="stay_back_three", fullback_right="stay_back_three", defensive_line="medium")
    # pressing and line: every other level is a candidate
    press_text = {"high": ("Press high", "Go after the ball higher up."),
                  "medium": ("Normal pressing", "Go back to a measured press."),
                  "low": ("Sit off (low press)", "Let them have it and keep the shape.")}
    for level in ("high", "medium", "low"):
        if level != t.pressing:
            cand(f"press_{level}", press_text[level][0], press_text[level][1], "press", pressing=level)
    i = LEVEL.index(t.defensive_line)
    for j, level in enumerate(LEVEL):
        if j == i:
            continue
        up = j > i
        label = ("Push the line up" if up else "Drop the line deeper") + (" (all the way)" if abs(j - i) == 2 else "")
        cand(f"line_{level}", label, f"Defensive line {t.defensive_line} -> {level}.", "line", defensive_line=level)
    # full-backs and centre-backs (back four only)
    if back_four:
        fbs = {p.slot: p for p in team.starters if eligible(p) and p.slot in ("LB", "RB")}
        field = {"LB": "fullback_left", "RB": "fullback_right"}
        side_word = {"LB": "left", "RB": "right"}
        rank = {"good": 2, "ok": 1, "poor": 0}
        for role, score_key, verb in (("overlapping", "ath_score", "Overlap with"), ("inverted", "tech_score", "Invert")):
            ordered = sorted(fbs.values(), key=lambda p: (-rank[fit_level(getattr(p, score_key), th[score_key])],
                                                          -(getattr(p, score_key) or 0), p.slot))
            for p in ordered:
                if getattr(t, field[p.slot]) != role:
                    cand(f"{role[:7]}_{p.slot.lower()}", f"{verb} {p.name}",
                         f"{p.name} ({p.slot}) {'goes forward' if role == 'overlapping' else 'tucks into midfield'} "
                         f"on the {side_word[p.slot]}.", "fullbacks", **{field[p.slot]: role})
                    break
        if (t.fullback_left, t.fullback_right) != ("stay_back_three", "stay_back_three"):
            cand("stay_back", "Full-backs stay back", "Both full-backs hold position: a back three in possession.",
                 "fullbacks", fullback_left="stay_back_three", fullback_right="stay_back_three")
        for style, label in (("ball_playing", "Ball-playing centre-backs"), ("stopper", "Stopper centre-backs")):
            if t.cb_style != style:
                cand(f"cb_{style}", label, "Centre-backs " + ("step out and pass." if style == "ball_playing"
                                                              else "stay deep and win duels."), "cbs", cb_style=style)
    # substitution: only a real upgrade (there is no fatigue model)
    if team.substitution_count < 5:
        outfield = [p for p in team.starters if eligible(p) and p.role in ("Attacker", "Midfielder")]
        if outfield:
            weakest = min(outfield, key=lambda p: (p.rating, p.name))
            bench = sorted((p for p in team.bench if p.role == weakest.role and not p.substituted_out
                            and not p.red_carded and not p.injured), key=lambda p: (-p.rating, p.name))
            if bench and bench[0].rating > weakest.rating:
                fresh = bench[0]
                cands.append({"id": "sub", "label": f"Fresh legs: {fresh.name} on", "lever": "sub",
                              "score": (fresh.rating - weakest.rating) / 10 + SITUATION_BONUS,
                              "detail": f"{fresh.name} ({round(fresh.rating * 10)}) replaces {weakest.name} ({round(weakest.rating * 10)}).",
                              "change": {"substitution": {"out": weakest.name, "in": fresh.name}},
                              "preview": f"{weakest.role}: {round(weakest.rating * 10)} -> {round(fresh.rating * 10)} rating"})

    # rank: best per lever first (variety), then the rest; identical resulting setups only once
    cands.sort(key=lambda c: (-c["score"], c["id"]))
    picked, seen, levers = [], set(), set()
    for pass_ in (0, 1):
        for c in cands:
            key = json.dumps(c["change"], sort_keys=True)
            if len(picked) >= OPTIONS_SHOWN or key in seen or (pass_ == 0 and c["lever"] in levers):
                continue
            picked.append(c)
            seen.add(key)
            levers.add(c["lever"])
    picked.sort(key=lambda c: (-c["score"], c["id"]))
    out = [{"id": "keep", "label": "Keep as is", "detail": "Trust the plan and change nothing.", "change": {},
            "preview": "No change: the current effects stay as they are."}]
    out += [{k: c[k] for k in ("id", "label", "detail", "change", "preview")} for c in picked]
    if len(out) < 1 + OPTIONS_SHOWN:
        reason = ("A back three has no full-back or centre-back roles to change" if not back_four
                  else "Every other lever is already set")
        for o in out:
            o["why_fewer"] = f"{reason}, so only {len(out) - 1} change{'s are' if len(out) != 2 else ' is'} possible."
    return out


# ----------------------------------------------------------------- evaluation (Layer 2)
def eval_seed(match_seed: int, minute: int, run: int) -> int:
    digest = hashlib.sha256(f"tacticalpulse-eval:{match_seed}:{minute}:{run}".encode()).hexdigest()
    return int(digest[:12], 16)


def _replay(match: Match, side: str, opt: Dict[str, Any], k: int) -> tuple:
    """One replay of `opt` from the paused state on evaluation seed k: (value, points, win, draw, gd, 2+ counters).
    Replay k of an option is the same whatever else is evaluated (prefix-stable, so adding replays never
    changes earlier ones)."""
    minute = match.minute
    sim = copy.deepcopy(match)
    sim.apply_decision(minute, side, {k2: v for k2, v in opt["change"].items() if k2 != "momentum"})
    sim.rng = random.Random(eval_seed(match.seed, minute, k))
    before = sum(1 for e in sim.events if e["type"] == "COUNTER" and e.get("exposed") == side)
    sim.run_until(Match.MINUTES)
    sf, sa = score(sim, side)
    pts = 3 if sf > sa else 1 if sf == sa else 0
    later = sum(1 for e in sim.events if e["type"] == "COUNTER" and e.get("exposed") == side) - before
    return pts + GOAL_DIFF_WEIGHT * (sf - sa), pts, sf > sa, sf == sa, sf - sa, later >= 2


def _summary(options, runs_of, n: int) -> Dict[str, Any]:
    vals = {o["id"]: [r[0] for r in runs_of[o["id"]][:n]] for o in options}
    means = {oid: statistics.fmean(v) for oid, v in vals.items()}
    best = max(options, key=lambda o: (means[o["id"]], o["id"] == "keep"))["id"]
    out = {}
    for o in options:
        rs = runs_of[o["id"]][:n]
        diffs = [b - c for b, c in zip(vals[best], vals[o["id"]])]          # paired on the same seeds
        se = statistics.stdev(diffs) / n ** 0.5 if n > 1 and o["id"] != best else 0.0
        out[o["id"]] = {"label": o["label"], "value": round(means[o["id"]], 3),
                        "expected_points": round(statistics.fmean(r[1] for r in rs), 3),
                        "win": round(statistics.fmean(r[2] for r in rs), 3), "draw": round(statistics.fmean(r[3] for r in rs), 3),
                        "loss": round(1 - statistics.fmean(r[2] for r in rs) - statistics.fmean(r[3] for r in rs), 3),
                        "goal_diff": round(statistics.fmean(r[4] for r in rs), 2),
                        "two_plus_counters": round(statistics.fmean(r[5] for r in rs), 3),
                        "gap": round(means[best] - means[o["id"]], 4), "gap_se": round(se, 4)}
    return {"options": out, "best": best}


def _borderline(summary: Dict[str, Any], chosen: Optional[str], resolve_best: bool = RESOLVE_BEST) -> bool:
    opts = summary["options"]
    check = [chosen] if chosen else list(opts)
    for oid in check:
        g, se = opts[oid]["gap"], opts[oid]["gap_se"]
        if oid != summary["best"] and (abs(g - GOOD_CALL_MARGIN) < BORDERLINE_SE * se or abs(g - POOR_CALL_MARGIN) < BORDERLINE_SE * se):
            return True
    if not resolve_best:
        return False
    others = sorted((o for oid, o in opts.items() if oid != summary["best"]), key=lambda o: o["gap"])
    return bool(others) and others[0]["gap"] < BORDERLINE_SE * others[0]["gap_se"]       # best vs runner-up unclear


def evaluate(match: Match, side: str, options: List[Dict[str, Any]], runs: Optional[int] = None,
             chosen: Optional[str] = None, cache: Optional[Dict] = None, resolve_best: bool = None) -> Dict[str, Any]:
    """Expected result of every option from the paused state, on evaluation seeds independent of the real match.
    runs=None: adaptive - EVAL_RUNS_MIN replays, then blocks of EVAL_BLOCK while the verdict (for `chosen`, or for
    every option) or the best option is borderline, up to EVAL_RUNS_MAX. runs=N: exactly N (reference runs).
    `cache` lets several calls on the same state reuse replays."""
    runs_of = cache if cache is not None else {}
    def ensure(n):
        for o in options:
            got = runs_of.setdefault(o["id"], [])
            while len(got) < n:
                got.append(_replay(match, side, o, len(got)))
    n = runs or EVAL_RUNS_MIN
    ensure(n)
    summary = _summary(options, runs_of, n)
    if runs is None:
        rb = RESOLVE_BEST if resolve_best is None else resolve_best
        while n < EVAL_RUNS_MAX and _borderline(summary, chosen, rb):
            n = min(EVAL_RUNS_MAX, n + EVAL_BLOCK)
            ensure(n)
            summary = _summary(options, runs_of, n)
    return {"minute": match.minute, "runs": n, **summary}


def verdict(evaluation: Dict[str, Any], chosen: str) -> Dict[str, Any]:
    """Noise-aware call: 'poor' only if the gap to the best clears POOR_CALL_MARGIN by more than one standard
    error; 'good' only if within GOOD_CALL_MARGIN and not significantly worse than the best; else 'fair'."""
    opts = evaluation["options"]
    best, mine = opts[evaluation["best"]], opts[chosen]
    gap, se = mine["gap"], mine["gap_se"]
    if chosen == evaluation["best"] or (gap <= GOOD_CALL_MARGIN and gap <= BORDERLINE_SE * se):
        call = "good"
    elif gap > POOR_CALL_MARGIN + se:
        call = "poor"
    else:
        call = "fair"
    strength = E.MOMENTUM_STRENGTH if E.DECISION_MOMENTUM_ENABLED else 0.0
    # A4: how much did this choice matter? A good call is measured against the worst option on offer, a poor call
    # against the best one. Below MOMENTUM_MIN_GAP the call keeps its label but confidence does not move.
    spread = max(o["gap"] for o in opts.values())
    mattered = (spread - gap) if call == "good" else gap
    close = call != "fair" and mattered <= MOMENTUM_MIN_GAP
    momentum = 0.0 if close else strength if call == "good" else -strength if call == "poor" else 0.0
    runs = evaluation["runs"]
    gd = lambda o: f"{'+' if o['goal_diff'] >= 0 else ''}{o['goal_diff']:.1f}"
    reason = (f"{mine['label']} won {round(mine['win'] * 100)}% of {runs} replays "
              f"({mine['expected_points']:.2f} expected points, goal difference {gd(mine)})")
    if chosen == evaluation["best"]:
        reason += ", the best of the options"
    elif call == "good":
        reason += f"; practically as good as the best option, {best['label']} (within about {gap:.2f} points)"
    else:
        reason += (f"; about {gap:.2f} points below the best option, {best['label']}, which won "
                   f"{round(best['win'] * 100)}% ({best['expected_points']:.2f} points, goal difference {gd(best)})")
    if mine["two_plus_counters"] >= 0.25:
        reason += f". It conceded 2+ counter-attacks in {round(mine['two_plus_counters'] * 100)}% of replays"
    reason += "."
    both = " and defending" if E.MOMENTUM_BOTH_WAYS else ""
    message = {"good": f"Good call. The players respond: +{round(momentum * 100)}% attacking{both} momentum for {E.MOMENTUM_MINUTES} minutes.",
               "fair": "Fair call. No change in confidence.",
               "poor": f"Poor call. Heads drop: {round(momentum * 100)}% attacking{both} momentum for {E.MOMENTUM_MINUTES} minutes."}[call]
    if close:      # same "<Call> call. ..." shape as the other messages (the live page swaps the first words)
        message = (f"Good call. The options were close (best to worst {spread:.2f} points), so confidence "
                   "does not change." if call == "good" else
                   f"Poor call. Only {gap:.2f} points behind the best option, so confidence does not change.")
    if not strength and call != "fair":
        message = f"{call.capitalize()} call. (Decision momentum is switched off.)"
    return {"call": call, "gap": round(gap, 3), "gap_se": round(se, 3), "momentum": momentum, "reason": reason,
            "message": message, "best": evaluation["best"], "best_label": best["label"], "runs": runs,
            "mattered": round(mattered, 3), "momentum_threshold": MOMENTUM_MIN_GAP}


# ----------------------------------------------------------------- "Change a player" (v6-C7b)
# The coach's own substitution at a pause. It is judged by the same evaluator as the assistant's options (it joins the
# options for that one evaluation) and applied by the engine's own substitution (Match.apply_decision ->
# _decided_substitution -> substitute), which handles the bench, the slot and lane, and the substitution count.
SUBSTITUTION_LIMIT = 5      # the engine's limit (engine.sub_allowed, Match._decided_substitution); the engine refuses a 6th too
LINE_WORD = {"Goalkeeper": "goal", "Defender": "defence", "Midfielder": "midfield", "Attacker": "attack"}
ROLE_NOUN = {"Goalkeeper": "a goalkeeper", "Defender": "a defender", "Midfielder": "a midfielder", "Attacker": "an attacker"}


def _rating(p) -> int:
    return round(p.rating * 10)                     # the 0-100 rating the options show ("Defender: 64 -> 71 rating")


def _slot_name(slot) -> str:
    from backend.services.tactics_service import SLOT_NAME      # the pitch's names ("Left back")
    return SLOT_NAME.get(slot, slot) if slot else "his spot"


def _bench_status(p) -> str:
    if p.red_carded:
        return "sent off"
    if p.injured:
        return "injured"
    if p.substituted_out:
        return "already used"                       # taken off earlier: a player cannot come back on
    return "bench"


def _everyone(team) -> list:
    return team.starters + [p for p in team.bench if not any(p is s for s in team.starters)]


def change_preview(out_role: str, before: int, after: int, name: str, slot_name: str) -> str:
    where = "plays in goal" if out_role == "Goalkeeper" else f"plays in {LINE_WORD[out_role]}, at {slot_name.lower()}"
    return f"{out_role}: {before} -> {after} rating ({after - before:+d}); {name} {where}."


def same_line_message(out_p, in_p) -> Optional[str]:
    """None when the pair is in the same line, else the short refusal (the live page shows the same words)."""
    if out_p.role == in_p.role:
        return None
    if "Goalkeeper" in (out_p.role, in_p.role):
        return "A goalkeeper can only be swapped for a goalkeeper."
    return (f"Same line only: {out_p.name} is {ROLE_NOUN[out_p.role]}, so bring on {ROLE_NOUN[out_p.role]}. "
            f"{in_p.name} is {ROLE_NOUN[in_p.role]}.")


def change_picker(match: Match, side: str) -> Dict[str, Any]:
    """What "Change a player" offers at this pause: who can come off (starters on the pitch who are not sent off and
    not injured), the whole bench (each with why he can or cannot come on), and whether the option is open at all.
    v6-C7d: only the substitution limit closes the option. An empty bench or no player of the right line is shown
    inside the picker instead (the pair is then refused with its reason)."""
    team = team_of(match, side)
    off = [{"name": p.name, "shirt": p.shirt_number, "role": p.role, "slot": p.slot, "slot_name": _slot_name(p.slot),
            "rating": _rating(p)} for p in team.starters if eligible(p)]
    on = []
    for p in team.bench:
        status = _bench_status(p)
        on.append({"name": p.name, "shirt": p.shirt_number, "role": p.role, "rating": _rating(p),
                   "available": status == "bench", "status": status})
    used = team.substitution_count
    reason = f"All {SUBSTITUTION_LIMIT} substitutions are used." if used >= SUBSTITUTION_LIMIT else None
    return {"available": used < SUBSTITUTION_LIMIT, "reason": reason, "used": used, "limit": SUBSTITUTION_LIMIT,
            "off": off, "on": on}


def change_option(match: Match, side: str, out_name, in_name) -> Dict[str, Any]:
    """The coach's pick as an option, in the same shape as the assistant's. Raises ValueError with a short message when
    a rule stops it: the substitution limit, a player who is not on the pitch (already off, injured, sent off) or not
    free on the bench, and same line only (a goalkeeper only for a goalkeeper)."""
    team = team_of(match, side)
    if team.substitution_count >= SUBSTITUTION_LIMIT:
        raise ValueError(f"All {SUBSTITUTION_LIMIT} substitutions are used.")
    out_name, in_name = str(out_name or "").strip(), str(in_name or "").strip()
    everyone = _everyone(team)
    for name in (out_name, in_name):
        if sum(1 for p in everyone if p.name == name) > 1:      # the engine finds players by name
            raise ValueError(f"Two players in your team are called {name}, so this change cannot be made here.")
    who_out = next((p for p in everyone if p.name == out_name), None)
    who_in = next((p for p in everyone if p.name == in_name), None)
    for who, name in ((who_out, out_name), (who_in, in_name)):
        if who is None:
            raise ValueError(f"{name or 'That player'} is not in your team.")
        if who.red_carded:
            raise ValueError(f"{who.name} was sent off: a sent-off player can never be taken off or brought on.")
    if not eligible(who_out) or not any(p is who_out for p in team.starters):
        if who_out.injured:
            raise ValueError(f"{who_out.name} is injured and already off the pitch.")
        if who_out.substituted_out:
            raise ValueError(f"{who_out.name} has already been taken off.")
        raise ValueError(f"{who_out.name} is on the bench, not on the pitch.")
    if not any(p is who_in for p in team.bench) or _bench_status(who_in) != "bench":
        if who_in.injured:
            raise ValueError(f"{who_in.name} is injured and cannot come on.")
        if who_in.substituted_out:
            raise ValueError(f"{who_in.name} has already been taken off and cannot come back on.")
        raise ValueError(f"{who_in.name} is already on the pitch.")
    refusal = same_line_message(who_out, who_in)
    if refusal:
        raise ValueError(refusal)
    before, after, slot = _rating(who_out), _rating(who_in), _slot_name(who_out.slot)
    return {"id": "change", "label": f"Change: {who_in.name} on for {who_out.name}",
            "detail": f"{who_in.name} ({after}) replaces {who_out.name} ({before}) at {slot.lower()}.",
            "change": {"substitution": {"out": who_out.name, "in": who_in.name}},
            "preview": change_preview(who_out.role, before, after, who_in.name, slot),
            "players": {"out": {"name": who_out.name, "shirt": who_out.shirt_number, "role": who_out.role,
                                "rating": before, "slot": who_out.slot, "slot_name": slot},
                        "in": {"name": who_in.name, "shirt": who_in.shirt_number, "role": who_in.role, "rating": after}}}


def change_impact(match: Match, side: str, decisions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """"Tactics impact" lines for the coach's own changes, from what happened after each one (full time only)."""
    team = team_of(match, side)
    out = []
    plural = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"
    for d in decisions:
        if d.get("option_id") != "change" or d.get("side") != side:
            continue
        sub = (d.get("change") or {}).get("substitution") or {}
        info = d.get("players") or {}
        m, before, after = d["minute"], (info.get("out") or {}).get("rating"), (info.get("in") or {}).get("rating")
        role = (info.get("in") or {}).get("role", "")
        came_on = next((p for p in _everyone(team) if p.name == sub.get("in") and p.entered_minute == m), None)
        goals_for = sum(1 for e in match.events if e["type"] == "GOAL" and e["minute"] > m and e.get("team") == side)
        goals_against = sum(1 for e in match.events if e["type"] == "GOAL" and e["minute"] > m
                            and e.get("team") not in (None, side))
        text = f"Coach's change, {m}': {sub.get('in')} on for {sub.get('out')}"
        if before is not None and after is not None:
            text += f" ({role.lower()}, rating {before} -> {after})"
        text += f". From then on: {goals_for}-{goals_against}"
        if came_on is not None:
            bits = ([plural(came_on.saves, "save")] if came_on.role == "Goalkeeper" else
                    [plural(came_on.goals, "goal"), plural(came_on.shots, "shot")]
                    + ([plural(came_on.assists, "assist")] if came_on.assists else []))
            text += f"; {came_on.name} played {came_on.minutes_played} minutes ({', '.join(bits)})"
        weaker = before is not None and after is not None and after < before
        out.append({"tag": "coach_change", "kind": "risk" if weaker else "benefit", "text": text + "."})
    return out
