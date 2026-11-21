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

def play(m, mom, minute):
    s = copy.deepcopy(m)
    s.apply_decision(minute, "home", {"momentum": mom} if mom else {})
    s.rng = random.Random(m.seed * 7 + 1)      # same future random stream for all three variants
    s.run_until(90)
    sf, sa = C.score(s, "home")
    return (3 if sf > sa else 1 if sf == sa else 0), sf - sa, sf > sa

N = 2500
t0 = time.time()
res = {0: [], 0.12: [], -0.12: []}
for seed in range(1, N + 1):
    m = build(seed)
    m.run_until(60)
    for mom in res: res[mom].append(play(m, mom, m.minute))
    if time.time() - t0 > 400: break
n = len(res[0])
def summary(k):
    pts = statistics.mean(x[0] for x in res[k]); gd = statistics.mean(x[1] for x in res[k]); win = statistics.mean(x[2] for x in res[k])
    return pts, gd, win
base = summary(0)
print(f"matches (paired, same random future): {n}")
for k, name in ((0, 'no momentum'), (0.12, '+12% for 10 min (good call)'), (-0.12, '-12% for 10 min (poor call)')):
    pts, gd, win = summary(k)
    d = [a[0] - b[0] for a, b in zip(res[k], res[0])]
    se = statistics.pstdev(d) / (len(d) ** 0.5) if k else 0
    print(f"{name:30s} win {win:5.1%}  points {pts:.3f} ({pts-base[0]:+.3f} ± {1.96*se:.3f})  goal diff {gd:+.3f} ({gd-base[1]:+.3f})")
