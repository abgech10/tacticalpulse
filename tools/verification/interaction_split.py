"""v6-C2 (A2): how much of each role pair's win-rate change is the interaction itself?

    python -m tools.verification.interaction_split 400      (about 4.5 minutes; 400 seeds per game)

Same seeds and games as the balance lab's role swing (backend/tactics_lab.py, section 4): each pair is played as it
is, with each of its two roles alone, and with that pair's INTERACTIONS entry set to zero (in this process only).
Reads backend/db/football.db; writes nothing. Game mechanics (GUESS values), not a claim of realism.
"""
import sys

from backend import tactics as T
from backend import tactics_lab as lab
from backend.tactics import Tactics

PAIRS = {
    "inverted_false9": ({"fullback_left": "inverted", "fullback_right": "inverted"}, {"striker": "false_nine"}),
    "underlap_narrow": ({"fullback_left": "underlapping", "fullback_right": "underlapping"},
                        {"winger_left_width": "narrow", "winger_right_width": "narrow"}),
    "overlap_wide": ({"fullback_left": "overlapping", "fullback_right": "overlapping"},
                     {"winger_left_width": "wide", "winger_right_width": "wide"}),
    "overlap_narrow": ({"fullback_left": "overlapping", "fullback_right": "overlapping"},
                       {"winger_left_width": "narrow", "winger_right_width": "narrow"}),
}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    runs = int(argv[0]) if argv else 200
    squads, opponents, th = lab.load()
    seeds = range(20_001, 20_001 + runs)
    games = [(me, opponents[s], lab.style_tactics(s, lab.STYLE_FORMATION[s]))
             for me in squads.values() for s in lab.BOT_STYLE_ORDER]

    def wins(t):
        return [int(lab.E.simulate_match(me, opp, lab.REFEREE, seed=s, home_tactics=t, away_tactics=theirs,
                                         fit_thresholds=th)["winner"] == "home") for me, opp, theirs in games for s in seeds]

    def change(a, b):
        return lab._ci([100.0 * (x - y) for x, y in zip(a, b)])

    fmt = lambda c: f"{c[0]:+5.1f} (+/-{c[1]:.1f})"
    neutral = wins(Tactics())
    print(f"{len(neutral)} matches per setup; win-rate change against neutral, percentage points (95% CI)")
    for iid, (a, b) in PAIRS.items():
        wa, wb, both = wins(Tactics(**a)), wins(Tactics(**b)), wins(Tactics(**a, **b))
        saved = dict(T.INTERACTIONS[iid])
        T.INTERACTIONS[iid] = {k: (v if k in ("kind", "text") else 0.0) for k, v in saved.items()}
        try:
            off = wins(Tactics(**a, **b))
        finally:
            T.INTERACTIONS[iid] = saved
        print(f"{iid:16s} first alone {fmt(change(wa, neutral))}  second alone {fmt(change(wb, neutral))}  "
              f"pair {fmt(change(both, neutral))}  without the interaction {fmt(change(off, neutral))}  "
              f"interaction itself {fmt(change(both, off))}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
