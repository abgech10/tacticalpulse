"""Chunk 5A: standings engine, scheduler, custom championships, double submission, migration 5 -> 6."""
import json
import random
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from backend import config
from backend.db.seed_from_csv import seed_database
from backend.main import create_app
from backend.scheduler import ScheduleError, round_robin, validate
from backend.services.squad_service import SQUAD_RULES
from backend.standings_engine import LEAGUE_RULES, normalize_rules, rank


def teams(*names):
    return [{"id": i, "name": n} for i, n in enumerate(names)]


def order(table):
    return [r["name"] for r in table]


class Standings(unittest.TestCase):
    """Hand-computed cases (the expected orders were worked out on paper, not copied from the code)."""

    def test_two_way_tie_goal_difference(self):
        A, B, C = range(3)
        # A: W 2-0 v C, D 1-1 v B -> 4 pts, GD +2 ; B: W 1-0 v C, D v A -> 4 pts, GD +1
        ms = [(A, C, 2, 0), (B, C, 1, 0), (A, B, 1, 1)]
        self.assertEqual(order(rank(teams("A", "B", "C"), ms, {})), ["A", "B", "C"])

    def test_three_way_tie_decided_by_head_to_head(self):
        A, B, C, D, E = range(5)
        # A, B, C on 6 points. Mini-table: A 6 (beat B and C), B 3, C 0. C has the best goal difference (+8).
        ms = [(A, B, 1, 0), (A, C, 1, 0), (B, C, 1, 0), (D, A, 1, 0), (B, D, 1, 0), (E, A, 1, 0), (E, B, 1, 0),
              (C, D, 5, 0), (C, E, 5, 0), (D, E, 0, 0)]
        t = teams("A", "B", "C", "D", "E")
        self.assertEqual(order(rank(t, ms, {"tiebreakers": ["h2h_points", "goal_difference"]})), ["E", "A", "B", "C", "D"])
        # default order (goal difference first): C on +8, then A and B level on GD 0 and goals 2 -> head-to-head: A
        self.assertEqual(order(rank(t, ms, {})), ["E", "C", "A", "B", "D"])

    def test_head_to_head_tied_falls_through(self):
        A, B, C, D = range(4)
        # A beat B, B beat C, C beat A (all 1-0): head-to-head points and goal difference all equal.
        # Each also beat D: A 3-0, B 2-0, C 1-0 -> overall goal difference decides: A +3, B +2, C +1.
        ms = [(A, B, 1, 0), (B, C, 1, 0), (C, A, 1, 0), (A, D, 3, 0), (B, D, 2, 0), (C, D, 1, 0)]
        rules = {"tiebreakers": ["h2h_points", "h2h_goal_difference", "goal_difference"]}
        self.assertEqual(order(rank(teams("A", "B", "C", "D"), ms, rules)), ["A", "B", "C", "D"])

    def test_sub_tie_reapplies_head_to_head_among_the_remaining_teams(self):
        A, B, C, Y = range(4)
        # A, B, C all on 12 points. Among the three, A has 12 head-to-head points, B and C 3 each.
        # B v C only: 1-0 and 0-3 -> C is ahead of B on head-to-head goal difference (+2 v -2).
        # Using the three-team mini-table instead would put B ahead (B -4, C -8): the usual mistake.
        ms = [(A, B, 1, 0), (A, B, 1, 0), (A, C, 5, 0), (A, C, 5, 0), (B, C, 1, 0), (C, B, 3, 0),
              (B, Y, 1, 0), (B, Y, 1, 0), (B, Y, 1, 0), (C, Y, 1, 0), (C, Y, 1, 0), (C, Y, 1, 0)]
        rules = {"tiebreakers": ["h2h_points", "h2h_goal_difference", "goal_difference"]}
        table = rank(teams("A", "B", "C", "Y"), ms, rules)
        self.assertEqual(order(table), ["A", "C", "B", "Y"])
        self.assertEqual([r["pts"] for r in table[:3]], [12, 12, 12])

    def test_custom_points_and_wins(self):
        A, B, C, D = range(4)
        # 2/1/0: D win + draw = 3; A win + loss = 2; B two draws = 2; C loss + draw = 1.
        # A and B tie on 2: goal difference 0 each, goals scored A 1 v B 0 -> A above B.
        ms = [(A, C, 1, 0), (D, A, 1, 0), (B, C, 0, 0), (B, D, 0, 0)]
        t = rank(teams("A", "B", "C", "D"), ms, {"points": (2, 1, 0)})
        self.assertEqual([(r["name"], r["pts"]) for r in t], [("D", 3), ("A", 2), ("B", 2), ("C", 1)])
        # 3/1/0 changes the gaps but not here the order: D 4, A 3, B 2, C 1
        self.assertEqual([r["pts"] for r in rank(teams("A", "B", "C", "D"), ms, {"points": (3, 1, 0)})], [4, 3, 2, 1])
        # wins as the only tie-breaker: A (1 win) above B (0 wins)
        self.assertEqual(order(rank(teams("A", "B", "C", "D"), ms, {"points": (2, 1, 0), "tiebreakers": ["wins"]})), ["D", "A", "B", "C"])

    def test_league_rules_rank_exactly_as_before(self):
        rnd = random.Random(1)
        for _ in range(200):
            names = [f"Club {c}" for c in "HCAFDGBE"]
            ms = [(h, a, rnd.randint(0, 3), rnd.randint(0, 3)) for h in range(8) for a in range(8) if h != a and rnd.random() < 0.6]
            got = order(rank(teams(*names), ms, LEAGUE_RULES))
            stats = {i: [0, 0, 0] for i in range(8)}             # pts, gd, gf - the old sort
            for h, a, hg, ag in ms:
                for me, mine, theirs in ((h, hg, ag), (a, ag, hg)):
                    stats[me][0] += 3 if mine > theirs else 1 if mine == theirs else 0
                    stats[me][1] += mine - theirs
                    stats[me][2] += mine
            old = sorted(range(8), key=lambda i: (-stats[i][0], -stats[i][1], -stats[i][2], names[i].lower()))
            self.assertEqual(got, [names[i] for i in old])

    def test_rules_validation(self):
        for bad in ({"points": (1, 2, 0)}, {"points": (0, 0, 0)}, {"tiebreakers": ["luck"]},
                    {"tiebreakers": ["wins", "wins"]}, {"points": (3, 1)}):
            with self.assertRaises(ValueError):
                normalize_rules(bad)
        self.assertEqual(normalize_rules({"tiebreakers": ["name", "wins"]})["tiebreakers"], ["wins", "name"])


class Scheduler(unittest.TestCase):
    def test_every_size_and_both_formats_validate(self):
        for n in range(4, 21):
            for legs in (1, 2):
                for seed in range(3):
                    ids = list(range(50, 50 + n))
                    report = validate(round_robin(ids, legs, seed), ids, legs)
                    self.assertEqual(report["matchdays"], (n - 1 if n % 2 == 0 else n) * legs)

    def test_deterministic_and_seed_dependent(self):
        ids = list(range(1, 11))
        self.assertEqual(round_robin(ids, 2, 9), round_robin(ids, 2, 9))
        self.assertNotEqual(round_robin(ids, 2, 9), round_robin(ids, 2, 10))

    def test_twenty_clubs_is_fast(self):
        t = time.perf_counter()
        f = round_robin(list(range(1, 21)), 2, 3)
        self.assertLess(time.perf_counter() - t, 0.5)
        self.assertEqual(len(f), 380)

    def test_broken_schedules_are_rejected(self):
        ids = list(range(1, 7))
        good = round_robin(ids, 2, 1)
        twice = [good[0]] + good[:-1]                            # a pair twice, another missing
        with self.assertRaises(ScheduleError):
            validate(twice, ids, 2)
        not_mirrored = list(good)
        md, h, a = not_mirrored[-1]
        not_mirrored[-1] = (md, a, h)
        with self.assertRaises(ScheduleError):
            validate(not_mirrored, ids, 2)
        team = 1                                                 # force 3 home games in a row for team 1
        streak = [(md, h, a) if team not in (h, a) or md > 3 else (md, team, a if h == team else h) for md, h, a in good]
        with self.assertRaises(ScheduleError):
            validate(streak, ids, 2)


def coach(app, name):
    c = app.test_client()
    c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
    for role, n in SQUAD_RULES.items():
        have, off = 0, 0
        while have < n:
            for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                    have += 1
            off += 40
    return c


class WithDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "t.db"
        seed_database(config.PLAYERS_CSV, cls.db)
        cls.app = create_app(db_path=cls.db, auto_seed=False)
        cls.pl = [t["id"] for t in cls.app.test_client().get("/api/teams?league=English Premier League").get_json()]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def sql(self, q, *args):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(q, args).fetchall()
        finally:
            conn.close()


class DoubleSubmission(WithDb):
    def clone(self, client):
        other = self.app.test_client()
        other.set_cookie("session", client.get_cookie("session").value)
        return other

    def hammer(self, client, url, body, n=10):
        codes = []
        def go():
            codes.append(self.clone(client).post(url, json=body).status_code)
        threads = [threading.Thread(target=go) for _ in range(n)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        return codes

    def test_ten_play_requests_on_one_fixture_store_one_result(self):
        c = coach(self.app, "doublefix")
        c.post("/api/league/join", json={})
        nf = c.post("/api/league/start", json={}).get_json()["next_fixture"]
        codes = self.hammer(c, f"/api/fixtures/{nf['id']}/play", {})
        self.assertNotIn(500, codes)
        self.assertEqual(set(codes), {200})                                  # the others get the stored result
        self.assertEqual(self.sql("SELECT COUNT(*) FROM notifications WHERE kind = 'result' AND link = ?",
                                  f"simulation.html?fixture={nf['id']}")[0][0], 1)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM tactical_decisions WHERE fixture_id = ? AND phase = 'pre'", nf["id"])[0][0], 1)


class UpgradeToChampionships(unittest.TestCase):
    def test_v5_database_is_upgraded_and_keeps_everything(self):
        from backend.db.database import SCHEMA_VERSION, schema_version
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v5.db"
            seed_database(config.PLAYERS_CSV, db)
            app = create_app(db_path=db, auto_seed=False)
            c = coach(app, "v5coach")
            c.post("/api/league/join", json={})
            c.post("/api/league/start", json={})
            while (nf := c.get("/api/league").get_json()["next_fixture"]):
                c.post(f"/api/fixtures/{nf['id']}/play", json={})
            conn = sqlite3.connect(db)                                # back to a real version-5 file
            conn.executescript("DROP TABLE championships; ALTER TABLE fantasy_leagues DROP COLUMN kind;"
                               "UPDATE meta SET value = '5' WHERE key = 'schema_version';")
            conn.commit()
            before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("users", "squad_players", "fantasy_leagues", "fixtures", "season_records", "notifications")}
            conn.close()
            upgraded = create_app(db_path=db, auto_seed=True)
            conn = sqlite3.connect(db)
            self.assertEqual(schema_version(conn), SCHEMA_VERSION)
            for table, n in before.items():
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], n, table)
            self.assertEqual({r[0] for r in conn.execute("SELECT kind FROM fantasy_leagues")}, {"league"})
            conn.close()
            c2 = upgraded.test_client()
            self.assertEqual(c2.post("/api/auth/login", json={"username": "v5coach", "password": "secret1"}).status_code, 200)
            self.assertEqual(c2.get("/api/achievements").get_json()["summary"]["seasons"], 1)
            self.assertEqual(c2.get("/api/league").get_json()["league"]["status"], "finished")


if __name__ == "__main__":
    unittest.main()
