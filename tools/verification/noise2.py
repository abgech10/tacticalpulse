"""v6-A2 verdict noise: adaptive verdicts (100-300 replays) vs a 600-replay reference.
Runs in chunks (each fits in a few minutes) that append JSON lines to a results file, then summarises:
  python -m tools.verification.noise2 noise synthetic 0 15 /tmp/n.jsonl     # states 0-14 of that kind
  python -m tools.verification.noise2 keep club 0 30 /tmp/k.jsonl           # is "keep as is" the best option?
  python -m tools.verification.noise2 summary /tmp/n.jsonl /tmp/k.jsonl
States come from synthetic squads (as noise.py) and from real club squads in the database."""
import json
import random, statistics, sys, time
sys.path.insert(0, '.')
from backend import coaching as C
from backend import engine as E
from backend import config
from backend.db.database import connect, fit_thresholds
from backend.services.match_service import MatchService
from backend.tactics import STYLE_TACTICS
from tests.test_tactics import xi, bench

def synthetic(seed):
    r = random.Random(seed)
    h = {"name": "H", "formation": r.choice(["4-3-3", "4-4-2", "4-5-1", "3-5-2"]), "starters": xi(rb_ath=r.randint(40, 85), attackers_ath=r.randint(50, 85)), "bench": bench()}
    a = {"name": "A", "formation": "4-3-3", "starters": xi(attackers_ath=r.randint(55, 90)), "bench": bench()}
    return E.build_match(h, a, "balanced", seed=seed, home_tactics={"pressing": r.choice(["low", "medium", "high"])},
                         away_tactics=STYLE_TACTICS[r.choice(list(STYLE_TACTICS))])

conn = connect(config.DB_PATH); svc = MatchService(conn); th = fit_thresholds(conn)
clubs = [t for t in svc.list_teams() if t["league"] in ("English Premier League", "Spain Primera Division")]
def club(seed):
    r = random.Random(seed)
    a, b = r.sample(clubs, 2)
    h = svc.build_team(a["id"], r.choice(["4-3-3", "4-4-2", "3-5-2"])); w = svc.build_team(b["id"], "4-3-3")
    return E.build_match(h, w, {"rating": 8, "patience": True}, seed=seed, fit_thresholds=th,
                         away_tactics=STYLE_TACTICS[r.choice(list(STYLE_TACTICS))])



def nth_states(maker, start, count, offset):
    out, seed = [], offset
    while len(out) < start + count:
        seed += 1
        m = maker(seed)
        if C.next_pause(m, "home", []) is not None:
            out.append(m)
    return out[start:]


def noise_chunk(kind, start, count, path):
    maker, off = (synthetic, 0) if kind == "synthetic" else (club, 1000)
    with open(path, "a") as fh:
        for m in nth_states(maker, start, count, off):
            opts = C.options_for(m, "home")
            t = time.time(); C.evaluate(m, "home", opts, chosen=opts[1]["id"], resolve_best=True); latency = time.time() - t
            t = time.time(); C.evaluate(m, "home", opts, chosen=opts[1]["id"], resolve_best=False); latency_b = time.time() - t
            cache = {}
            ref = C.evaluate(m, "home", opts, runs=600, cache=cache)
            rows = []
            for o in opts:
                ad = C.evaluate(m, "home", opts, chosen=o["id"], cache=cache, resolve_best=True)
                bd = C.evaluate(m, "home", opts, chosen=o["id"], cache=cache, resolve_best=False)
                rows.append({"option": o["id"], "adaptive": C.verdict(ad, o["id"])["call"], "reference": C.verdict(ref, o["id"])["call"],
                             "runs": ad["runs"], "adaptive_best": ad["best"],
                             "b_call": C.verdict(bd, o["id"])["call"], "b_runs": bd["runs"], "b_best": bd["best"],
                             "ref_gap": ref["options"][o["id"]]["gap"], "ref_se": ref["options"][o["id"]]["gap_se"]})
            spread = max(v["value"] for v in ref["options"].values()) - min(v["value"] for v in ref["options"].values())
            fh.write(json.dumps({"kind": kind, "latency": latency, "latency_b": latency_b, "ref_best": ref["best"],
                                 "rows": rows, "spread": spread}) + "\n")


def keep_chunk(kind, start, count, path):
    maker, off = (synthetic, 5000) if kind == "synthetic" else (club, 7000)
    with open(path, "a") as fh:
        for m in nth_states(maker, start, count, off):
            ev = C.evaluate(m, "home", C.options_for(m, "home"))
            fh.write(json.dumps({"kind": kind, "keep_best": ev["best"] == "keep", "best": ev["best"]}) + "\n")


def summary(noise_path, keep_path):
    states = [json.loads(l) for l in open(noise_path)]
    rows = [r for s in states for r in s["rows"]]
    agree = sum(r["adaptive"] == r["reference"] for r in rows)
    flips = sum({r["adaptive"], r["reference"]} == {"good", "poor"} for r in rows)
    best = sum(s["rows"][0]["adaptive_best"] == s["ref_best"] for s in states)
    lat = sorted(s["latency"] for s in states)
    runs = [r["runs"] for r in rows]
    kinds = {k: sum(s["kind"] == k for s in states) for k in ("synthetic", "club")}
    # tolerant best agreement: the adaptive best is statistically tied with the reference best (gap within 2 SE)
    def tied(s, best_key):
        r = next(r for r in s["rows"] if r["option"] == s["rows"][0][best_key])
        return r["ref_gap"] <= 2 * r["ref_se"]
    print(f"states: {len(states)} ({kinds['synthetic']} synthetic, {kinds['club']} real club squads), {len(rows)} verdicts")
    print(f"verdict agreement with the 600-replay reference: {agree}/{len(rows)} = {agree / len(rows):.1%}")
    print(f"good<->poor flips: {flips}/{len(rows)} = {flips / len(rows):.1%}")
    print(f"best option agrees with the reference: {best}/{len(states)} = {best / len(states):.1%}; "
          f"same or statistically tied (within 2 SE at 600 replays): {sum(tied(s, 'adaptive_best') for s in states)}/{len(states)}")
    if "b_call" in states[0]["rows"][0]:
        b_rows = [r for s in states for r in s["rows"]]
        b_agree = sum(r["b_call"] == r["reference"] for r in b_rows)
        b_best = sum(s["rows"][0]["b_best"] == s["ref_best"] for s in states)
        b_lat = sorted(s["latency_b"] for s in states)
        print(f"  without the best-vs-runner-up rule: verdict agreement {b_agree / len(b_rows):.1%}, flips "
              f"{sum({r['b_call'], r['reference']} == {'good', 'poor'} for r in b_rows)}, best {b_best}/{len(states)} "
              f"(tied or same {sum(tied(s, 'b_best') for s in states)}/{len(states)}), replays median {statistics.median(r['b_runs'] for r in b_rows)}, "
              f"time median {statistics.median(b_lat):.2f}s p95 {b_lat[int(0.95 * (len(b_lat) - 1))]:.2f}s")
    print(f"replays per option: median {statistics.median(runs)}, at the 300 cap {sum(r == 300 for r in runs) / len(runs):.0%}")
    print(f"decision time (adaptive, fresh): median {statistics.median(lat):.2f}s, 95th percentile {lat[int(0.95 * (len(lat) - 1))]:.2f}s, max {lat[-1]:.2f}s")
    print(f"true spread best-worst option (600 replays): median {statistics.median(s['spread'] for s in states):.3f}")
    for kind in ("synthetic", "club"):
        sub = [r for s in states if s["kind"] == kind for r in s["rows"]]
        if sub:
            print(f"   {kind}: agreement {sum(r['adaptive'] == r['reference'] for r in sub) / len(sub):.1%} over {len(sub)} verdicts")
    if keep_path:
        keeps = [json.loads(l) for l in open(keep_path)]
        k = sum(x["keep_best"] for x in keeps)
        print(f"'keep as is' is the best option in {k}/{len(keeps)} states = {k / len(keeps):.0%}")


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "summary":
        summary(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
    else:
        (noise_chunk if mode == "noise" else keep_chunk)(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])
