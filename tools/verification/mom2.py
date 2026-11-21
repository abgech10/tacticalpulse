"""v6-A2 momentum tuning, paired method (same random future for every variant):
python -m tools.verification.mom2 [pairs] [strength:minutes:both ...]
Per setting: single good call at 60' vs no momentum (expected points), single poor call, and an
always-best coach (good calls at 60' and 75') vs an always-worst coach (poor calls at both): win-rate gap with a 95% interval."""
import copy, random, statistics, sys, time
sys.path.insert(0, '.')
from backend import engine as E
from backend import coaching as C
from tests.test_tactics import xi, bench

def build(seed):
    r = random.Random(seed)
    h = {"name": "H", "formation": "4-3-3", "starters": xi(rb_ath=r.randint(40, 85), attackers_ath=r.randint(50, 85)), "bench": bench()}
    a = {"name": "A", "formation": "4-3-3", "starters": xi(attackers_ath=r.randint(55, 90)), "bench": bench()}
    return E.build_match(h, a, "balanced", seed=seed)

def play(base, calls, strength):
    s = copy.deepcopy(base)
    s.rng = random.Random(base.seed * 7 + 1)          # same future random stream for every variant
    for minute, sign in calls:
        s.run_until(minute)
        if sign:
            s.apply_decision(minute, "home", {"momentum": sign * strength})
    s.run_until(90)
    sf, sa = C.score(s, "home")
    return (3 if sf > sa else 1 if sf == sa else 0), int(sf > sa)

def ci(diffs):
    m = statistics.fmean(diffs); se = statistics.stdev(diffs) / len(diffs) ** 0.5
    return m, 1.96 * se

def run(pairs, strength, minutes, both):
    E.MOMENTUM_STRENGTH, E.MOMENTUM_MINUTES, E.MOMENTUM_BOTH_WAYS = strength, minutes, both
    rows = []
    for seed in range(1, pairs + 1):
        m = build(seed); m.run_until(60)
        none = play(m, [], strength)
        good = play(m, [(60, 1)], strength); poor = play(m, [(60, -1)], strength)
        best = play(m, [(60, 1), (75, 1)], strength); worst = play(m, [(60, -1), (75, -1)], strength)
        rows.append((none, good, poor, best, worst))
    g = ci([r[1][0] - r[0][0] for r in rows]); p = ci([r[2][0] - r[0][0] for r in rows])
    w = ci([r[3][1] - r[4][1] for r in rows])
    return g, p, w

if __name__ == "__main__":
    pairs = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    settings = [tuple(x.split(":")) for x in sys.argv[2:]] or [("0.12", "10", "0"), ("0.25", "15", "1")]
    for st, mi, bo in settings:
        t = time.time()
        g, p, w = run(pairs, float(st), int(mi), bo == "1")
        print(f"strength {float(st):.2f}, {int(mi)} min, {'attack+defence' if bo == '1' else 'attack only   '}: "
              f"good call {g[0]:+.3f} pts (±{g[1]:.3f}) | poor call {p[0]:+.3f} pts (±{p[1]:.3f}) | "
              f"best vs worst coach {100 * w[0]:+.1f} win pts (±{100 * w[1]:.1f}) | {pairs} pairs, {time.time() - t:.0f}s")
