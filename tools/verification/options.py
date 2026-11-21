"""v6-A2 option count: python -m tools.verification.options   (200 pause states, 50 per formation)"""
import collections, random, sys
sys.path.insert(0, '.')
from backend import coaching as C
from backend import engine as E
from tests.test_tactics import xi, bench

for formation in ("4-3-3", "4-4-2", "4-5-1", "3-5-2"):
    counts, fewer, levers = [], [], collections.Counter()
    seed = 0
    while len(counts) < 50:
        seed += 1
        r = random.Random(f"{formation}:{seed}")
        h = {"name": "H", "formation": formation, "starters": xi(rb_ath=r.randint(40, 85), attackers_ath=r.randint(50, 85)), "bench": bench()}
        a = {"name": "A", "formation": "4-3-3", "starters": xi(attackers_ath=r.randint(55, 90)), "bench": bench()}
        tactics = {"pressing": r.choice(["low", "medium", "high"]), "defensive_line": r.choice(["low", "medium", "high"])}
        if formation.startswith("4"):
            tactics.update(fullback_left=r.choice(["default", "overlapping", "inverted", "stay_back_three"]),
                           fullback_right=r.choice(["default", "overlapping", "inverted", "stay_back_three"]),
                           cb_style=r.choice(["default", "ball_playing", "stopper"]))
        m = E.build_match(h, a, "balanced", seed=seed, home_tactics=tactics)
        decisions = []
        p = C.next_pause(m, "home", decisions)
        if p is None:
            continue
        if r.random() < 0.5:                                  # sometimes take the second pause (75' or after conceding)
            decisions.append({"minute": p["minute"]}); m.apply_decision(p["minute"], "home", {})
            p2 = C.next_pause(m, "home", decisions)
            if p2 is None:
                continue
        opts = C.options_for(m, "home")
        n = len(opts) - 1
        counts.append(n)
        for o in opts[1:]:
            levers[o["id"].split("_")[0]] += 1
        if n < 3:
            fewer.append(opts[0].get("why_fewer", "NO REASON GIVEN"))
    print(f"{formation}: {sum(c >= 3 for c in counts)}/50 pauses with 3+ options ({sum(c >= 3 for c in counts) / 50:.0%}), "
          f"min {min(counts)}; option kinds offered: {dict(levers.most_common())}")
    for why in sorted(set(fewer)):
        print("   fewer than 3:", why)
