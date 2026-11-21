"""Chunk 5B: season projection (Monte Carlo), background jobs, idempotency, cancel, cache, migration 6 -> 7."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from backend import config
from backend import engine as E
from backend import projection as P
from backend.db.seed_from_csv import seed_database
from backend.main import create_app
from tests.test_championships import coach
from tests.test_tactics import bench, xi

T = lambda *names: [{"id": i, "name": n} for i, n in enumerate(names)]


def certain(score):
    return [score] * 10                       # a pairing whose sample is always the same score


class FastPath(unittest.TestCase):
    def test_same_scores_as_the_full_engine(self):
        h = {"name": "H", "formation": "4-3-3", "starters": xi(rb_ath=50, attackers_ath=75), "bench": bench()}
        a = {"name": "A", "formation": "4-4-2", "starters": xi(attackers_ath=80), "bench": bench()}
        H, A = E.prepare_teams(h, a)
        for seed in range(1, 121):
            full = E.simulate_match(h, a, "balanced", seed, home_tactics={"pressing": "high"})["score"]
            self.assertEqual(E.simulate_score(H, A, "balanced", seed, home_tactics={"pressing": "high"}), (full["home"], full["away"]))
        self.assertTrue(all(p.goals == 0 and not p.on_pitch for p in H.starters + A.starters))   # inputs untouched


class Projection(unittest.TestCase):
    def test_no_remaining_fixtures_equals_the_real_table(self):
        A, B, C, D, E_ = range(5)
        played = [(A, B, 2, 0), (C, D, 1, 1), (E_, A, 0, 3), (B, C, 0, 1), (D, E_, 2, 2)]
        res = P.project(T("A", "B", "C", "D", "E"), played, [], {}, {}, runs=500, bottom_m=1)
        self.assertEqual(res["runs"], 1)
        by = {t["name"]: t for t in res["teams"]}
        self.assertEqual(by["A"]["title"]["p"], 1.0)
        self.assertEqual(sum(t["title"]["p"] for t in res["teams"]), 1.0)
        for t in res["teams"]:
            self.assertEqual(t["expected_position"], t["position_now"])
            self.assertEqual(t["expected_points"], t["points_now"])
        last = max(res["teams"], key=lambda t: t["position_now"])
        self.assertEqual(last["bottom"]["p"], 1.0)

    def test_mathematically_decided_champion_and_relegation(self):
        A, B, C, D = range(4)
        # A has 12 points, nobody else more than 4, one round left (max 3 more): A is champion.
        # D has 0 points and can reach 3; C already has 4: D is relegated (bottom 1) whatever happens.
        played = [(A, B, 1, 0), (A, C, 1, 0), (A, D, 1, 0), (B, A, 0, 1), (B, C, 1, 1), (C, D, 1, 0), (D, B, 0, 2)]
        remaining = [(C, A), (D, B)]
        samples = {(C, A): [(0, 0), (2, 1), (0, 3)], (D, B): [(1, 0), (0, 0), (0, 1)]}
        res = P.project(T("A", "B", "C", "D"), played, remaining, samples, {}, runs=1000, seed=3, bottom_m=1)
        by = {t["name"]: t for t in res["teams"]}
        self.assertEqual(by["A"]["title"]["p"], 1.0)
        self.assertGreater(by["A"]["title"]["lo"], 0.99)
        self.assertEqual(by["D"]["bottom"]["p"], 1.0)

    def test_title_chances_sum_to_one_and_seeds(self):
        ids = list(range(6))
        played = [(0, 1, 1, 0), (2, 3, 2, 2), (4, 5, 0, 1)]
        remaining = [(h, a) for h in ids for a in ids if h != a and (h, a) not in {(0, 1), (2, 3), (4, 5)}]
        samples = {pair: [(i % 3, (i * 7) % 3) for i in range(20)] for pair in remaining}
        teams = T(*"ABCDEF")
        one = P.project(teams, played, remaining, samples, {}, runs=800, seed=11)
        self.assertAlmostEqual(sum(t["title"]["p"] for t in one["teams"]), 1.0, places=3)
        self.assertEqual(one, P.project(teams, played, remaining, samples, {}, runs=800, seed=11))
        other = P.project(teams, played, remaining, samples, {}, runs=800, seed=12)
        diff = [abs(a["title"]["p"] - b["title"]["p"]) for a, b in zip(sorted(one["teams"], key=lambda t: t["id"]),
                                                                    sorted(other["teams"], key=lambda t: t["id"]))]
        self.assertGreater(max(diff), 0)              # a different seed changes the numbers...
        self.assertLess(max(diff), 0.08)              # ...only slightly

    def test_custom_points_and_tie_breakers_decide_the_title(self):
        A, B, C, D = range(4)
        # B beats A 1-0, A beats C 5-0, A and B both draw with D. Points (3/1/0): A 4, B 4, D 2, C 0.
        # Goal difference: A +4, B +1 -> A wins on goal difference; B won the head-to-head -> B wins on that.
        played = [(B, A, 1, 0), (A, C, 5, 0), (A, D, 0, 0), (B, D, 0, 0)]
        teams = T("A", "B", "C", "D")
        champ = lambda r: next(t["name"] for t in r["teams"] if t["title"]["p"] == 1.0)
        gd_first = P.project(teams, played, [], {}, {"tiebreakers": ["goal_difference", "h2h_points"]})
        h2h_first = P.project(teams, played, [], {}, {"tiebreakers": ["h2h_points", "goal_difference"]})
        self.assertEqual((champ(gd_first), champ(h2h_first)), ("A", "B"))
        # the championship's points are used in the simulated tables: 2/1/0 gives A and B 3 each, 3/1/0 gives 4
        pts = lambda r: {t["name"]: t["expected_points"] for t in r["teams"]}
        self.assertEqual(pts(P.project(teams, played, [], {}, {"points": (2, 1, 0)}))["A"], 3)
        self.assertEqual(pts(gd_first)["A"], 4)

    def test_wilson(self):
        lo, hi = P.wilson(500, 1000)
        self.assertAlmostEqual(lo, 0.469, places=3)
        self.assertAlmostEqual(hi, 0.531, places=3)
        self.assertEqual(P.wilson(0, 1000)[0], 0.0)
        self.assertLess(P.wilson(0, 1000)[1], 0.004)


if __name__ == "__main__":
    unittest.main()
