"""Measure team ratings before setting the division cut points (v6-C7d, chunk 7c Part 2).

    python -m tools.verification.divisions_measure backend/db/football.db [samples]

A team's rating is the existing squad_strength(): the mean overall of its best XI (best goalkeeper + best 10 outfield
players). Two populations are measured:
  * bot squads: every real club the league can draw as a bot (backend.divisions.club_ratings);
  * user squads: a sample of valid 16-player squads (backend.divisions.sample_user_squads: random affordable picks,
    spending the budget evenly, stars first; buying by rating per million is left out, see there).
It prints the distribution, plain quintiles (equal sizes, gap not checked), the most balanced cut points on a 0.5 grid
whose every neighbour gap is at least DIVISION_GAP + 0.1, and the configured cut points (config.DIVISION_CUTS) on both
populations, on the bots alone and on the user squads alone.
"""
import sqlite3
import statistics
import sys

from backend import config
from backend import divisions as D


def split(values, cuts):
    """cuts: [(letter, lowest rating)] from A down to E (E's lowest is 0)."""
    groups = {letter: [] for letter, _ in cuts}
    for v in values:
        groups[next(letter for letter, low in cuts if v >= low)].append(v)
    return groups


def search(values, min_gap):
    """Cut points on a 0.5 grid (60-80) with every neighbour gap >= min_gap, choosing the most even sizes
    (smallest sum of squared differences from an equal fifth)."""
    grid = [x / 2 for x in range(120, 161)]
    share = len(values) / 5
    best, best_score = None, None
    for a in grid:
        for b in (g for g in grid if g < a):
            for c in (g for g in grid if g < b):
                for d in (g for g in grid if g < c):
                    cuts = [("A", a), ("B", b), ("C", c), ("D", d), ("E", 0.0)]
                    groups = split(values, cuts)
                    if any(not g for g in groups.values()):
                        continue
                    means = [statistics.mean(groups[k]) for k, _ in cuts]
                    if any(means[i] - means[i + 1] < min_gap for i in range(4)):
                        continue
                    score = sum((len(g) - share) ** 2 for g in groups.values())
                    if best_score is None or score < best_score:
                        best, best_score = cuts, score
    return best


def report(title, values, cuts):
    groups = split(values, cuts)
    print(f"\n{title}")
    means = []
    for letter, low in cuts:
        g = groups[letter]
        m = statistics.mean(g) if g else float("nan")
        means.append(m)
        print(f"  Division {letter}  from {low:5.1f}: {len(g):4d} teams, average {m:5.2f}"
              + (f", range {min(g):.1f}-{max(g):.1f}" if g else ""))
    gaps = [round(means[i] - means[i + 1], 2) for i in range(len(means) - 1)]
    print("  gaps between neighbours (A-B, B-C, C-D, D-E):", gaps)
    return gaps


def main():
    db = sys.argv[1] if len(sys.argv) > 1 else str(config.DB_PATH)
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 600
    conn = sqlite3.connect(db)
    clubs = sorted(D.club_ratings(conn).values())
    users = sorted(D.sample_user_squads(conn, n))
    both = sorted(clubs + users)
    for name, vals in (("bot squads (real clubs)", clubs), ("user squads (sample)", users), ("both", both)):
        q = statistics.quantiles(vals, n=10)
        print(f"{name}: {len(vals)} teams, mean {statistics.mean(vals):.2f}, sd {statistics.pstdev(vals):.2f}, "
              f"min {vals[0]:.1f}, max {vals[-1]:.1f}, deciles {[round(x, 1) for x in q]}")
    quint = statistics.quantiles(both, n=5)
    plain = [("A", round(quint[3], 1)), ("B", round(quint[2], 1)), ("C", round(quint[1], 1)), ("D", round(quint[0], 1)),
             ("E", 0.0)]
    report("Plain quintiles of both populations (equal sizes, gaps not checked)", both, plain)
    best = search(both, config.DIVISION_GAP + 0.1)
    report(f"Most balanced cut points on a 0.5 grid with every gap >= {config.DIVISION_GAP} + 0.1 margin", both, best)
    configured = list(config.DIVISION_CUTS)
    report("Configured cut points (config.DIVISION_CUTS), both populations", both, configured)
    report("Configured cut points, bot squads only (what a league draws its bots from)", clubs, configured)
    report("Configured cut points, user squads only", users, configured)


if __name__ == "__main__":
    main()
