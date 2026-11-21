import random, statistics, sys, time
sys.path.insert(0, '.')
from backend import coaching as C
from backend import engine as E
from tests.test_tactics import xi, bench

def mk(seed):
    r = random.Random(seed)
    h = {"name": "H", "formation": r.choice(["4-3-3", "4-4-2", "4-5-1"]), "starters": xi(rb_ath=r.randint(40, 85), attackers_ath=r.randint(50, 85)), "bench": bench()}
    a = {"name": "A", "formation": "4-3-3", "starters": xi(attackers_ath=r.randint(55, 90)), "bench": bench()}
    return E.build_match(h, a, r.choice(["balanced", "high_press", "counter", "park_the_bus"]) if False else "balanced", seed=seed)

T0 = time.time()
rows = []
for seed in range(1, 200):
    if time.time() - T0 > 420 or len(rows) >= 28: break
    m = mk(seed)
    p = C.next_pause(m, "home", [])
    if p is None: continue
    opts = C.options_for(m, "home")
    if len(opts) < 2: continue
    lo = C.evaluate(m, "home", opts, runs=C.EVAL_RUNS)
    hi = C.evaluate(m, "home", opts, runs=300)
    rows.append((seed, p["minute"], len(opts), lo, hi))

agree_best = sum(lo["best"] == hi["best"] for *_, lo, hi in rows)
call_agree = tot = 0
flip_good_poor = 0
per_option_gap = []
for seed, minute, n, lo, hi in rows:
    for o in lo["options"]:
        tot += 1
        a, b = C.verdict(lo, o)["call"], C.verdict(hi, o)["call"]
        call_agree += a == b
        flip_good_poor += {a, b} == {"good", "poor"}
        per_option_gap.append(abs(lo["options"][o]["value"] - hi["options"][o]["value"]))
print(f"states tested: {len(rows)}  options per state: {statistics.mean(r[2] for r in rows):.1f}  pause minutes: {sorted(set(r[1] for r in rows))}")
print(f"best option at 40 runs equals best at 300 runs: {agree_best}/{len(rows)}")
print(f"verdict (good/fair/poor) at 40 runs equals verdict at 300 runs: {call_agree}/{tot} = {call_agree/tot:.0%}")
print(f"verdict flips between good and poor: {flip_good_poor}/{tot}")
print(f"mean |value(40) - value(300)|: {statistics.mean(per_option_gap):.3f}   max: {max(per_option_gap):.3f}")
# how often is 'keep as is' the best, and how large are the true differences between options?
keep_best = sum(hi["best"] == "keep" for *_, hi in rows)
spreads = [max(v["value"] for v in hi["options"].values()) - min(v["value"] for v in hi["options"].values()) for *_, hi in rows]
print(f"'keep' is truly best (300 runs): {keep_best}/{len(rows)}   spread best-worst option: mean {statistics.mean(spreads):.3f}, median {statistics.median(spreads):.3f}")
