"""
Tactics balance lab (v6, slice A).

    python -m backend.tactics_lab                 # swing table + Layer 2 effect (a few minutes)
    python -m backend.tactics_lab --runs 100      # quicker, noisier

1. Swing table: the same real squads play every combination of full-back role x defensive line x
   pressing (36 setups, 4-3-3) against an opponent of each bot style, with the SAME seeds for every
   setup (common random numbers), so differences come from the tactics. Target: for typical
   matchups the best setup is at most ~15 points of win rate above the neutral setup and the worst
   at most ~15 below it (TACTIC_SWING).
2. Layer 2 effect (v6-A2, paired design): the same match is paused at 60' and played on with the same
   random future in every variant - no momentum, one good call, one poor call, and a coach whose calls at
   60' and 75' are always good vs always poor. The tactics are identical in every variant, so the
   differences are exactly what decision momentum adds. At least 1,000 pairs, with 95% intervals.
   Momentum is a game mechanic (confidence), not a claim of realism.
3. Role shares (v6-C2, A3): which live option is the best call in each of the 110 standard test states; no option
   may be best in more than ROLE_SHARE_MAX of them.     python -m backend.tactics_lab --runs 0 --pairs 0 --roles 55
4. Role swing (v6-C2): win-rate change of each new role and role pair against the neutral setup, same seeds.
                                    python -m backend.tactics_lab --runs 0 --pairs 0 --roles 0 --role-swing 400
"""
from __future__ import annotations

import argparse
import itertools
import statistics
from typing import Dict, List

from backend import coaching as C
from backend import config
from backend import engine as E
from backend.db.database import connect, fit_thresholds
from backend.services.match_service import MatchService
from backend.tactics import STYLE_FORMATION, STYLE_LABEL, BOT_STYLE_ORDER, Tactics, style_tactics

TACTIC_SWING = 15          # target, percentage points of win rate above/below the neutral setup
SQUADS = ["Everton", "Wolverhampton Wanderers", "Southampton"]
OPPONENT = "Leicester City"
REFEREE = {"rating": 8, "patience": True}

GRID = [Tactics(fullback_left=fb, fullback_right=fb, defensive_line=line, pressing=press)
        for fb, line, press in itertools.product(("default", "overlapping", "inverted", "stay_back_three"),
                                                 ("low", "medium", "high"), ("low", "medium", "high"))]


def describe(t: Tactics) -> str:
    fb = {"default": "balanced FBs", "overlapping": "overlapping FBs", "inverted": "inverted FBs",
          "stay_back_three": "back three"}[t.fullback_left]
    return f"{fb}, {t.defensive_line} line, {t.pressing} press"


def load(db_path=None):
    conn = connect(db_path or config.DB_PATH)
    svc = MatchService(conn)
    ids = {t["name"]: t["id"] for t in svc.list_teams()}
    squads = {name: svc.build_team(ids[name], "4-3-3") for name in SQUADS}
    opponents = {style: svc.build_team(ids[OPPONENT], STYLE_FORMATION[style]) for style in BOT_STYLE_ORDER}
    th = fit_thresholds(conn)
    conn.close()
    return squads, opponents, th


def win_rate(me, opp, mine: Tactics, theirs: Tactics, th, runs: int, first_seed: int = 1) -> float:
    wins = sum(E.simulate_match(me, opp, REFEREE, seed=s, home_tactics=mine, away_tactics=theirs,
                                fit_thresholds=th)["winner"] == "home" for s in range(first_seed, first_seed + runs))
    return 100.0 * wins / runs


def swing_table(runs: int = 200, db_path=None) -> List[Dict]:
    squads, opponents, th = load(db_path)
    rows = []
    for style in BOT_STYLE_ORDER:
        theirs = style_tactics(style, STYLE_FORMATION[style])
        per_squad = []
        for name, me in squads.items():
            # pick best/worst on seeds 1..runs, then MEASURE them on fresh seeds (no winner's curse)
            rates = {t: win_rate(me, opponents[style], t, theirs, th, runs) for t in GRID}
            best = max(rates, key=rates.get)
            worst = min(rates, key=rates.get)
            hold = lambda t: win_rate(me, opponents[style], t, theirs, th, runs, first_seed=10_001)
            neutral = hold(Tactics())
            per_squad.append({"neutral": neutral, "best": hold(best), "worst": hold(worst),
                              "best_setup": describe(best), "worst_setup": describe(worst)})
        rows.append({"style": STYLE_LABEL[style],
                     "neutral": statistics.mean(r["neutral"] for r in per_squad),
                     "up": statistics.mean(r["best"] - r["neutral"] for r in per_squad),
                     "down": statistics.mean(r["neutral"] - r["worst"] for r in per_squad),
                     "best_setup": per_squad[0]["best_setup"], "worst_setup": per_squad[0]["worst_setup"]})
    return rows


def _paired_play(base, calls, strength):
    import copy
    import random
    s = copy.deepcopy(base)
    s.rng = random.Random(base.seed * 7 + 1)               # same future random stream for every variant
    for minute, sign in calls:
        s.run_until(minute)
        if sign:
            s.apply_decision(minute, "home", {"momentum": sign * strength})
    s.run_until(90)
    sf, sa = s.home.score, s.away.score
    return (3 if sf > sa else 1 if sf == sa else 0), int(sf > sa)


def _ci(diffs):
    mean = statistics.fmean(diffs)
    return mean, 1.96 * statistics.stdev(diffs) / len(diffs) ** 0.5


def layer2(pairs: int = 1000, db_path=None) -> Dict[str, tuple]:
    """What decision momentum adds, measured with paired matches (same random future in every variant)."""
    squads, opponents, th = load(db_path)
    me = squads[SQUADS[0]]
    strength = E.MOMENTUM_STRENGTH
    rows = []
    for i in range(pairs):
        style = ("counter_attack", "high_press")[i % 2]
        m = E.build_match(me, opponents[style], REFEREE, seed=5000 + i,
                          away_tactics=style_tactics(style, STYLE_FORMATION[style]), fit_thresholds=th)
        m.run_until(60)
        rows.append([_paired_play(m, calls, strength) for calls in
                     ([], [(60, 1)], [(60, -1)], [(60, 1), (75, 1)], [(60, -1), (75, -1)])])
    return {"good": _ci([r[1][0] - r[0][0] for r in rows]), "poor": _ci([r[2][0] - r[0][0] for r in rows]),
            "best_vs_worst": _ci([100.0 * (r[3][1] - r[4][1]) for r in rows]), "pairs": pairs}


# ---------------------------------------------------------------------------------------------------------------
# 3. Role shares (v6-C2, A3): on the standard test states - the 110 live-coaching pauses of the v6-A2 checks
#    (tools/verification/noise2.py "keep" states: 55 with synthetic squads, 55 with real club squads) - which option
#    is the best call? No single option should be best in more than ROLE_SHARE_MAX of them.
ROLE_SHARE_MAX = 0.25      # GUESS (A3): the brief's cap on any one option's share of "best call" states
STANDARD_STATES = (("synthetic", 5000, 55), ("club", 7000, 55))
ROLE_OPTION = {"overlap_lb": "overlapping full-back", "overlap_rb": "overlapping full-back",
               "inverte_lb": "inverted full-back", "inverte_rb": "inverted full-back",
               "stay_back": "full-backs stay back", "tuck": "full-backs tuck in",
               "cb_stopper": "stopper centre-backs", "cb_ball_playing": "ball-playing centre-backs"}


def _synthetic_player(name, role, pos, ath=60, tech=60, d=60, rating=7.0):
    return {"name": name, "role": role, "positions": pos, "rating": rating, "ath_score": ath, "tech_score": tech,
            "def_score": d, "age": 25, "stamina": 8.0, "shirt_number": 1}


def _synthetic_xi(rb_ath=60, attackers_ath=60):
    """The synthetic squad of the v6-A2 checks (tests/test_tactics.xi), so the states are the same ones."""
    p = _synthetic_player
    return ([p("GK", "Goalkeeper", "GK"), p("LB", "Defender", "LB", ath=60), p("RB", "Defender", "RB", ath=rb_ath),
             p("CB1", "Defender", "CB", d=80), p("CB2", "Defender", "CB", d=78)]
            + [p(f"M{i}", "Midfielder", "CM") for i in range(3)]
            + [p("LW", "Attacker", "LW", ath=attackers_ath), p("ST", "Attacker", "ST", ath=attackers_ath),
               p("RW", "Attacker", "RW", ath=attackers_ath)])


def _synthetic_bench():
    return [_synthetic_player(f"B{i}", r, p) for i, (r, p) in enumerate(
        [("Goalkeeper", "GK"), ("Defender", "CB"), ("Midfielder", "CM"), ("Attacker", "ST")])]


def standard_states(per_kind: int = 55, db_path=None) -> List[tuple]:
    """(kind, paused match) for the standard test states, deterministic."""
    import random
    from backend.tactics import STYLE_TACTICS
    conn = connect(db_path or config.DB_PATH)
    svc = MatchService(conn)
    th = fit_thresholds(conn)
    clubs = [t for t in svc.list_teams() if t["league"] in ("English Premier League", "Spain Primera Division")]

    def synthetic(seed):
        r = random.Random(seed)
        h = {"name": "H", "formation": r.choice(["4-3-3", "4-4-2", "4-5-1", "3-5-2"]),
             "starters": _synthetic_xi(rb_ath=r.randint(40, 85), attackers_ath=r.randint(50, 85)),
             "bench": _synthetic_bench()}
        a = {"name": "A", "formation": "4-3-3", "starters": _synthetic_xi(attackers_ath=r.randint(55, 90)),
             "bench": _synthetic_bench()}
        return E.build_match(h, a, "balanced", seed=seed, home_tactics={"pressing": r.choice(["low", "medium", "high"])},
                             away_tactics=STYLE_TACTICS[r.choice(list(STYLE_TACTICS))])

    def club(seed):
        r = random.Random(seed)
        a, b = r.sample(clubs, 2)
        h = svc.build_team(a["id"], r.choice(["4-3-3", "4-4-2", "3-5-2"]))
        w = svc.build_team(b["id"], "4-3-3")
        return E.build_match(h, w, {"rating": 8, "patience": True}, seed=seed, fit_thresholds=th,
                             away_tactics=STYLE_TACTICS[r.choice(list(STYLE_TACTICS))])

    out = []
    for kind, offset, count in STANDARD_STATES:
        maker, seed, got = (synthetic if kind == "synthetic" else club), offset, 0
        while got < min(count, per_kind):
            seed += 1
            m = maker(seed)
            if C.next_pause(m, "home", []) is not None:
                out.append((kind, m))
                got += 1
    conn.close()
    return out


def role_shares(per_kind: int = 55, runs=None, db_path=None) -> Dict:
    """Best option in each standard state (adaptive evaluation unless `runs` is given) and each option's share."""
    import collections
    best = collections.Counter()
    by_kind = {"synthetic": collections.Counter(), "club": collections.Counter()}
    momentum_states = 0
    for kind, m in standard_states(per_kind, db_path):
        opts = C.options_for(m, "home")
        ev = C.evaluate(m, "home", opts, runs=runs)
        name = ROLE_OPTION.get(ev["best"], ev["best"])
        best[name] += 1
        by_kind[kind][name] += 1
        momentum_states += C.verdict(ev, ev["best"])["momentum"] != 0
    n = sum(best.values())
    shares = {k: v / n for k, v in best.most_common()}
    top = max(shares, key=shares.get)
    return {"states": n, "best": dict(best), "shares": shares, "by_kind": {k: dict(v) for k, v in by_kind.items()},
            "max_choice": top, "max_share": shares[top], "ok": shares[top] <= ROLE_SHARE_MAX,
            "best_call_earns_momentum": momentum_states / n}


def role_shares_report(per_kind: int = 55) -> None:
    print(f"\nRole shares (A3): the best call in each of the standard test states ({per_kind} synthetic + {per_kind} "
          f"real-club pauses), cap {ROLE_SHARE_MAX:.0%}:")
    r = role_shares(per_kind)
    for name, share in r["shares"].items():
        flag = "   <- above the cap" if share > ROLE_SHARE_MAX else ""
        print(f"  {name:26s} {r['best'][name]:4d}  {share:6.1%}{flag}")
    print(f"  largest share: {r['max_choice']} {r['max_share']:.1%} -> {'OK' if r['ok'] else 'ABOVE THE CAP'}")
    print(f"  picking the best option earns momentum in {r['best_call_earns_momentum']:.0%} of these states "
          f"(A4: no momentum when the options are within {C.MOMENTUM_MIN_GAP:.2f} points)")


# ---------------------------------------------------------------------------------------------------------------
# 4. Role swing (v6-C2): win-rate change of each new role, and of the role pairs (A2), against the neutral setup on
#    the same seeds (common random numbers): SQUADS in 4-3-3 v OPPONENT in each bot style. Game mechanics, not realism.
ROLE_SETUPS = [
    ("overlapping full-backs (for comparison)", {"fullback_left": "overlapping", "fullback_right": "overlapping"}),
    ("underlapping full-backs", {"fullback_left": "underlapping", "fullback_right": "underlapping"}),
    ("stopper centre-backs (A3)", {"cb_style": "stopper"}),
    ("centre-backs: build-up", {"cb_distribution": "build_up"}),
    ("centre-backs: medium ball", {"cb_distribution": "release_medium"}),
    ("centre-backs: clear long", {"cb_distribution": "clear_long"}),
    ("6/8: zonal marking", {"dm_marking": "zonal"}),
    ("6/8: man marking", {"dm_marking": "man"}),
    ("6/8: vertical pass", {"dm_passing": "vertical"}),
    ("6/8: retain", {"dm_passing": "retain"}),
    ("6/8: long ball", {"dm_passing": "long_ball"}),
    ("10: drift wide", {"cam_role": "drift_wide"}),
    ("10: stay central", {"cam_role": "stay_central"}),
    ("10: free roam", {"cam_role": "free_roam"}),
    ("wingers: dribble", {"winger_left": "dribble", "winger_right": "dribble"}),
    ("wingers: early cross", {"winger_left": "early_cross", "winger_right": "early_cross"}),
    ("wingers: accurate pass", {"winger_left": "accurate_pass", "winger_right": "accurate_pass"}),
    ("wingers: wide", {"winger_left_width": "wide", "winger_right_width": "wide"}),
    ("wingers: narrow", {"winger_left_width": "narrow", "winger_right_width": "narrow"}),
    ("striker: false 9", {"striker": "false_nine"}),
    ("clash: overlapping FBs + wide wingers", {"fullback_left": "overlapping", "fullback_right": "overlapping",
                                               "winger_left_width": "wide", "winger_right_width": "wide"}),
    ("combo: overlapping FBs + narrow wingers", {"fullback_left": "overlapping", "fullback_right": "overlapping",
                                                 "winger_left_width": "narrow", "winger_right_width": "narrow"}),
    ("combo: underlapping FBs + narrow wingers", {"fullback_left": "underlapping", "fullback_right": "underlapping",
                                                  "winger_left_width": "narrow", "winger_right_width": "narrow"}),
    ("clash: inverted FBs + false 9", {"fullback_left": "inverted", "fullback_right": "inverted", "striker": "false_nine"}),
    ("combo: build-up CBs + retaining 6/8", {"cb_distribution": "build_up", "dm_passing": "retain"}),
]


def role_swing(runs: int = 200, db_path=None) -> List[Dict]:
    """Win-rate change (percentage points) of every ROLE_SETUPS entry against the neutral setup, same seeds,
    averaged over SQUADS x bot styles, with a 95% interval from the paired per-seed differences."""
    squads, opponents, th = load(db_path)
    seeds = range(20_001, 20_001 + runs)
    games = [(me, opponents[style], style_tactics(style, STYLE_FORMATION[style]))
             for me in squads.values() for style in BOT_STYLE_ORDER]
    def wins(t):
        return [int(E.simulate_match(me, opp, REFEREE, seed=s, home_tactics=t, away_tactics=theirs,
                                     fit_thresholds=th)["winner"] == "home") for me, opp, theirs in games for s in seeds]
    neutral = wins(Tactics())
    rows = []
    for label, setup in ROLE_SETUPS:
        diffs = [100.0 * (a - b) for a, b in zip(wins(Tactics(**setup)), neutral)]
        mean, half = _ci(diffs)
        rows.append({"setup": label, "change": mean, "ci": half})
    return [{"setup": "neutral", "win": 100.0 * statistics.fmean(neutral), "games": len(neutral)}] + rows


def role_swing_report(runs: int) -> None:
    rows = role_swing(runs)
    print(f"\nRole swing (v6-C2): {', '.join(SQUADS)} (4-3-3) v {OPPONENT} in each bot style, {runs} seeds each "
          f"({rows[0]['games']} matches per setup), same seeds for every setup. Neutral wins {rows[0]['win']:.1f}%.")
    print(f"  {'setup':44s}{'win-rate change':>18s}")
    for r in rows[1:]:
        print(f"  {r['setup']:44s}{r['change']:+9.1f} points (95% CI +/-{r['ci']:.1f})")
    print("  Game mechanics (GUESS values), not a claim of realism.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=200, help="seeds per setup for the swing table (0 = Layer 2 only)")
    parser.add_argument("--pairs", type=int, default=1000, help="paired matches for the Layer 2 test (0 = skip)")
    parser.add_argument("--roles", type=int, default=55, help="standard test states per kind for the role shares (0 = skip)")
    parser.add_argument("--role-swing", type=int, default=0, help="seeds per setup for the role swing table (0 = skip)")
    args = parser.parse_args()
    if args.role_swing > 0:
        role_swing_report(args.role_swing)
        if args.runs <= 0 and args.pairs <= 0 and args.roles <= 0:
            return
    if args.roles > 0 and args.runs <= 0 and args.pairs <= 0:
        return role_shares_report(args.roles)
    if args.runs <= 0:
        layer2_report(args.pairs)
        if args.roles > 0:
            role_shares_report(args.roles)
        return
    print(f"Swing table: {', '.join(SQUADS)} (4-3-3) v {OPPONENT} in each bot style, {len(GRID)} setups x {args.runs} seeds;")
    print("best/worst chosen on one seed set and measured on a separate one\n")
    print(f"{'opponent style':16s}{'neutral':>9s}{'best +':>8s}{'worst -':>9s}   best setup / worst setup (first squad)")
    for r in swing_table(args.runs):
        flag = "" if r["up"] <= TACTIC_SWING and r["down"] <= TACTIC_SWING else "   <- outside +/-15"
        print(f"{r['style']:16s}{r['neutral']:8.0f}%{r['up']:7.0f}{r['down']:9.0f}   {r['best_setup']} / {r['worst_setup']}{flag}")
    layer2_report(args.pairs)
    if args.roles > 0:
        role_shares_report(args.roles)


def layer2_report(pairs: int) -> None:
    if pairs <= 0:
        return
    print(f"\nLayer 2 (decision momentum: {E.MOMENTUM_STRENGTH:+.0%} for {E.MOMENTUM_MINUTES} min, "
          f"{'attack and defence' if E.MOMENTUM_BOTH_WAYS else 'attack only'}), {pairs} paired matches, "
          f"{SQUADS[0]} v {OPPONENT} (counter-attack / high press), same random future in every variant:")
    l2 = layer2(pairs)
    print(f"  one good call at 60'          : {l2['good'][0]:+.3f} expected points (95% CI +/-{l2['good'][1]:.3f})")
    print(f"  one poor call at 60'          : {l2['poor'][0]:+.3f} expected points (95% CI +/-{l2['poor'][1]:.3f})")
    print(f"  always good vs always poor    : {l2['best_vs_worst'][0]:+.1f} win-rate points (95% CI +/-{l2['best_vs_worst'][1]:.1f})")
    print("  Momentum is a game mechanic (confidence after a good or poor call), not a claim of realism.")


if __name__ == "__main__":
    main()
