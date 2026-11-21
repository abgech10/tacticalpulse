"""Accounts, squad building, lineups and leagues (through the real API, on a temporary database)."""
import itertools
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from backend import config
from backend.db.seed_from_csv import seed_database
from backend.main import create_app
from backend.services.league_service import double_round_robin
from backend.services.pricing import initial_price
from backend.services.squad_service import SQUAD_RULES


class Upgrade(unittest.TestCase):
    """A database from the previous version (schema 2) must be upgraded without losing anything."""

    def test_schema_2_database_is_upgraded_in_place(self):
        import sqlite3
        from backend.db.database import migrate, schema_version
        from backend.services.league_service import LeagueService
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "old.db"
            seed_database(config.PLAYERS_CSV, db)
            app = create_app(db_path=db, auto_seed=False)
            c = app.test_client()
            c.post("/api/auth/register", json={"username": "olduser", "password": "secret1", "club_name": "Old FC"})
            ApiCase.fill_squad(self, c)
            c.post("/api/league/join", json={})
            c.post("/api/league/start", json={})
            while (nf := c.get("/api/league").get_json()["next_fixture"]):
                c.post(f"/api/fixtures/{nf['id']}/play", json={})
            # turn it back into a version-2 file: old one-membership index, no honours table
            conn = sqlite3.connect(db)
            conn.executescript("DROP TABLE season_records; DROP INDEX IF EXISTS idx_member_user_any;"
                               "CREATE UNIQUE INDEX idx_member_user ON league_members(user_id) WHERE user_id IS NOT NULL;"
                               "UPDATE meta SET value = '2' WHERE key = 'schema_version';")
            conn.commit()
            conn.close()

            upgraded = create_app(db_path=db, auto_seed=True)          # what run.py does
            conn = sqlite3.connect(db)
            from backend.db.database import SCHEMA_VERSION
            self.assertEqual(schema_version(conn), SCHEMA_VERSION)          # 2 -> 3 -> 4 in one start
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM squad_players").fetchone()[0], 16)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fixtures WHERE status = 'played'").fetchone()[0], 56)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM season_records").fetchone()[0], 1)   # backfilled
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name = 'idx_member_user'").fetchone())
            conn.close()
            c2 = upgraded.test_client()
            self.assertEqual(c2.post("/api/auth/login", json={"username": "olduser", "password": "secret1"}).status_code, 200)
            self.assertEqual(c2.post("/api/league/new-season", json={}).status_code, 200)
            self.assertEqual(migrate(db), [])                            # running it again changes nothing


class UpgradeToTactics(unittest.TestCase):
    """Sprint 5: a version-3 database (with an account and a finished season) is upgraded to 4 in place."""

    def test_schema_3_database_is_upgraded_without_losing_anything(self):
        import json
        import sqlite3
        from backend.db.database import V4_COLUMNS, schema_version
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v3.db"
            seed_database(config.PLAYERS_CSV, db)
            app = create_app(db_path=db, auto_seed=False)
            c = app.test_client()
            c.post("/api/auth/register", json={"username": "v3user", "password": "secret1", "club_name": "Three FC"})
            ApiCase.fill_squad(self, c)
            c.post("/api/league/join", json={})
            c.post("/api/league/start", json={})
            while (nf := c.get("/api/league").get_json()["next_fixture"]):
                c.post(f"/api/fixtures/{nf['id']}/play", json={})
            # turn it into a real version-3 file: no v4 columns, no v4 tables
            conn = sqlite3.connect(db)
            conn.executescript("DROP TABLE live_matches; DROP TABLE tactical_decisions; DROP INDEX IF EXISTS idx_decisions_lookup;")
            for table, cols in V4_COLUMNS.items():
                for name, _ in cols:
                    conn.execute(f"ALTER TABLE {table} DROP COLUMN {name}")
            conn.execute("DELETE FROM meta WHERE key = 'fit_thresholds'")
            conn.execute("UPDATE meta SET value = '3' WHERE key = 'schema_version'")
            conn.commit()
            before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("users", "squad_players", "fixtures", "season_records", "notifications", "players")}
            conn.close()

            upgraded = create_app(db_path=db, auto_seed=True)             # what run.py does
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            from backend.db.database import SCHEMA_VERSION
            self.assertEqual(schema_version(conn), SCHEMA_VERSION)          # 3 -> 4 -> 5 in one start
            for table, count in before.items():
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], count, table)
            filled = conn.execute("SELECT COUNT(*) FROM players WHERE ath_score IS NOT NULL AND attrs IS NOT NULL").fetchone()[0]
            self.assertEqual(filled, before["players"])
            matched = conn.execute("SELECT COUNT(*) FROM players WHERE sofifa_id IS NOT NULL").fetchone()[0]
            self.assertGreater(matched / before["players"], 0.99)           # matched back to the CSV
            self.assertIn("ath_score", json.loads(conn.execute("SELECT value FROM meta WHERE key='fit_thresholds'").fetchone()[0]))
            for table in ("live_matches", "tactical_decisions"):
                self.assertIsNotNone(conn.execute("SELECT name FROM sqlite_master WHERE name = ?", (table,)).fetchone())
            conn.close()
            c2 = upgraded.test_client()
            self.assertEqual(c2.post("/api/auth/login", json={"username": "v3user", "password": "secret1"}).status_code, 200)
            self.assertEqual(c2.get("/api/achievements").get_json()["summary"]["seasons"], 1)


class Pricing(unittest.TestCase):
    def test_range_and_order(self):
        self.assertEqual(initial_price(40, 0), 4.0)                      # floor
        self.assertEqual(initial_price(99, 500_000_000), 14.0)          # ceiling
        self.assertGreater(initial_price(85, 30_000_000), initial_price(75, 30_000_000))   # ability matters most
        self.assertGreater(initial_price(75, 30_000_000), initial_price(75, 1_000_000))    # market value too


class RoundRobin(unittest.TestCase):
    def test_double_round_robin_properties(self):
        ids = list(range(1, 9))
        fixtures = double_round_robin(ids)
        self.assertEqual(len(fixtures), 8 * 7)                           # 28 pairs, twice
        self.assertEqual({md for md, _, _ in fixtures}, set(range(1, 15)))
        for md in range(1, 15):
            teams = [t for f in fixtures if f[0] == md for t in f[1:]]
            self.assertEqual(sorted(teams), ids)                         # everybody plays once per matchday
        pairs = Counter((h, a) for _, h, a in fixtures)
        for a, b in itertools.combinations(ids, 2):
            self.assertEqual((pairs[(a, b)], pairs[(b, a)]), (1, 1))     # once at each ground
        home = Counter(h for _, h, _ in fixtures)
        self.assertTrue(all(home[t] == 7 for t in ids))                  # 7 home, 7 away

    def test_odd_number_of_teams_gets_a_bye(self):
        fixtures = double_round_robin([1, 2, 3, 4, 5])
        self.assertEqual(len(fixtures), 5 * 4)
        self.assertEqual(Counter(t for f in fixtures for t in f[1:])[3], 8)


class ApiCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "test.db"
        seed_database(config.PLAYERS_CSV, cls.db_path)
        cls.app = create_app(db_path=cls.db_path, auto_seed=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    _n = itertools.count(1)

    def new_manager(self, remember=True):
        client = self.app.test_client()
        name = f"mgr{next(self._n)}"
        r = client.post("/api/auth/register", json={"username": name, "password": "secret1",
                                                    "club_name": f"{name} FC", "remember": remember})
        self.assertEqual(r.status_code, 201, r.get_json())
        return client, name

    def fill_squad(self, client):
        """Cheapest valid squad: always possible within the budget."""
        for role, n in SQUAD_RULES.items():
            bought, offset = 0, 0
            while bought < n:
                players = client.get(f"/api/players?role={role}&sort=price_asc&limit=40&offset={offset}").get_json()
                for p in players:
                    if bought == n:
                        break
                    if client.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                        bought += 1
                offset += 40
        squad = client.get("/api/squad").get_json()
        self.assertTrue(squad["complete"], squad["counts"])
        return squad


class Accounts(ApiCase):
    def test_register_login_logout(self):
        client, name = self.new_manager()
        me = client.get("/api/auth/me").get_json()
        self.assertEqual(me["user"]["username"], name)
        self.assertEqual(me["user"]["budget"], 100.0)
        self.assertEqual(client.post("/api/auth/logout", json={}).status_code, 200)
        self.assertIsNone(client.get("/api/auth/me").get_json()["user"])
        self.assertEqual(client.get("/api/squad").status_code, 401)
        r = client.post("/api/auth/login", json={"username": name.upper(), "password": "secret1"})   # case-insensitive
        self.assertEqual(r.status_code, 200)

    def test_wrong_password_and_duplicates(self):
        client, name = self.new_manager()
        other = self.app.test_client()
        self.assertEqual(other.post("/api/auth/login", json={"username": name, "password": "nope!!"}).status_code, 401)
        self.assertEqual(other.post("/api/auth/register", json={"username": name, "password": "secret1",
                                                                  "club_name": "X FC"}).status_code, 409)

    def test_validation(self):
        c = self.app.test_client()
        for bad in ({"username": "a", "password": "secret1", "club_name": "OK FC"},
                    {"username": "valid_name", "password": "123", "club_name": "OK FC"},
                    {"username": "valid_name2", "password": "secret1", "club_name": "X"},
                    {"username": "bad name!", "password": "secret1", "club_name": "OK FC"}):
            self.assertEqual(c.post("/api/auth/register", json=bad).status_code, 400, bad)

    def test_passwords_are_hashed(self):
        _, name = self.new_manager()
        from backend.db.database import connect
        conn = connect(self.db_path)
        stored = conn.execute("SELECT password_hash FROM users WHERE username = ?", (name,)).fetchone()[0]
        conn.close()
        self.assertNotIn("secret1", stored)

    def test_remember_me_sets_a_lasting_cookie(self):
        client, _ = self.new_manager(remember=True)
        r = client.post("/api/auth/login", json={"username": client.get("/api/auth/me").get_json()["user"]["username"],
                                                  "password": "secret1", "remember": True})
        self.assertIn("Expires=", r.headers.get("Set-Cookie", ""))
        r = client.post("/api/auth/login", json={"username": client.get("/api/auth/me").get_json()["user"]["username"],
                                                  "password": "secret1", "remember": False})
        self.assertNotIn("Expires=", r.headers.get("Set-Cookie", ""))

    def test_changes_need_json(self):
        client, _ = self.new_manager()
        self.assertEqual(client.post("/api/squad/buy", data={"player_id": 1}).status_code, 415)


class Squad(ApiCase):
    def test_rules(self):
        client, _ = self.new_manager()
        gks = client.get("/api/players?role=Goalkeeper&sort=price_asc&limit=5").get_json()
        for p in gks[:2]:
            self.assertEqual(client.post("/api/squad/buy", json={"player_id": p["id"]}).status_code, 200)
        third = client.post("/api/squad/buy", json={"player_id": gks[2]["id"]})
        self.assertEqual(third.status_code, 409)                        # only 2 goalkeepers
        again = client.post("/api/squad/buy", json={"player_id": gks[0]["id"]})
        self.assertEqual(again.status_code, 409)                        # already owned
        squad = client.get("/api/squad").get_json()
        self.assertAlmostEqual(squad["budget_left"], round(100 - gks[0]["price"] - gks[1]["price"], 1))
        client.post("/api/squad/sell", json={"player_id": gks[0]["id"]})
        self.assertEqual(client.get("/api/squad").get_json()["counts"]["Goalkeeper"], 1)

    def test_three_per_club(self):
        client, _ = self.new_manager()
        barca = [p for p in client.get("/api/players?club=FC%20Barcelona&sort=price_asc&limit=40").get_json()]
        codes = [client.post("/api/squad/buy", json={"player_id": p["id"]}).status_code for p in barca[:6]]
        self.assertEqual(codes.count(200), 3)

    def test_budget_guard_keeps_the_squad_finishable(self):
        client, _ = self.new_manager()
        stars = client.get("/api/players?sort=price_desc&limit=20").get_json()
        for p in stars:
            client.post("/api/squad/buy", json={"player_id": p["id"]})
        squad = client.get("/api/squad").get_json()
        left = 16 - len(squad["players"])
        self.assertGreaterEqual(squad["budget_left"] + 1e-9, left * 4.0)

    def test_lineup_validation(self):
        client, _ = self.new_manager()
        self.fill_squad(client)
        lu = client.get("/api/lineup").get_json()
        self.assertEqual((lu["formation"], len(lu["starter_ids"]), lu["saved"]), ("4-3-3", 11, False))
        bad = client.put("/api/lineup", json={"formation": "3-4-3", "starter_ids": lu["starter_ids"]})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(client.put("/api/lineup", json={"formation": "4-3-3", "starter_ids": lu["starter_ids"][:10]}).status_code, 400)
        ok = client.put("/api/lineup", json={"formation": "3-5-2"}).get_json()
        self.assertEqual((ok["formation"], ok["saved"]), ("3-5-2", True))


class Leagues(ApiCase):
    def test_full_season_with_two_managers(self):
        a, _ = self.new_manager()
        b, _ = self.new_manager()
        self.fill_squad(a)
        self.fill_squad(b)
        self.assertEqual(a.post("/api/league/join", json={}).status_code, 200)
        view = b.post("/api/league/join", json={}).get_json()
        self.assertEqual(len(view["members"]), 2)                       # same tier -> same league
        self.assertEqual(a.post("/api/league/join", json={}).status_code, 409)
        self.assertEqual(a.post("/api/squad/sell", json={"player_id": a.get("/api/squad").get_json()["players"][0]["id"]}).status_code, 409)

        view = a.post("/api/league/start", json={}).get_json()
        self.assertEqual(view["league"]["status"], "active")
        self.assertEqual(len(view["members"]), 8)
        self.assertEqual(sum(m["is_bot"] for m in view["members"]), 6)
        self.assertEqual(len(view["fixtures"]), 56)
        self.assertEqual(b.post("/api/league/start", json={}).status_code, 409)

        # cannot skip ahead, cannot play other people's matches
        later = [f for f in view["fixtures"] if f["matchday"] == 2 and view["my_member_id"] in (f["home_member_id"], f["away_member_id"])][0]
        self.assertEqual(a.post(f"/api/fixtures/{later['id']}/play", json={}).status_code, 409)
        theirs = [f for f in view["fixtures"] if view["my_member_id"] not in (f["home_member_id"], f["away_member_id"])][0]
        self.assertEqual(a.post(f"/api/fixtures/{theirs['id']}/play", json={}).status_code, 403)

        for _ in range(14):
            for client in (a, b):
                nf = client.get("/api/league").get_json()["next_fixture"]
                if nf:
                    r = client.post(f"/api/fixtures/{nf['id']}/play", json={})
                    self.assertIn(r.status_code, (200, 409), r.get_json())   # 409: the other manager played our shared match
        view = a.get("/api/league").get_json()
        self.assertEqual(view["league"]["status"], "finished")
        self.assertTrue(all(f["status"] == "played" for f in view["fixtures"]))
        table = view["standings"]
        self.assertTrue(all(r["p"] == 14 for r in table))
        self.assertEqual(sum(r["w"] for r in table), sum(r["l"] for r in table))
        self.assertEqual(sum(r["gf"] for r in table), sum(r["ga"] for r in table))
        self.assertEqual(sum(r["pts"] for r in table), sum(3 * r["w"] + r["d"] for r in table))
        self.assertEqual([r["pts"] for r in table], sorted((r["pts"] for r in table), reverse=True))

        # notifications: a result for every one of a's 14 matches, then the season summary
        notes = a.get("/api/notifications").get_json()
        self.assertEqual(sum(n["kind"] == "result" for n in notes), 14)
        self.assertTrue(notes[0]["text"].startswith(("Season over!", "Champions!")))   # "Champions!" when a finishes 1st
        self.assertGreater(a.get("/api/auth/me").get_json()["unread"], 0)
        a.post("/api/notifications/read", json={})
        self.assertEqual(a.get("/api/auth/me").get_json()["unread"], 0)

        # replays: members only
        played = view["fixtures"][0]["id"]
        self.assertEqual(a.get(f"/api/fixtures/{played}").status_code, 200)
        outsider, _ = self.new_manager()
        self.assertEqual(outsider.get(f"/api/fixtures/{played}").status_code, 403)

    def play_season(self, client):
        for _ in range(20):
            nf = client.get("/api/league").get_json()["next_fixture"]
            if not nf:
                break
            client.post(f"/api/fixtures/{nf['id']}/play", json={})
        return client.get("/api/league").get_json()

    def test_season_end_records_honours_and_a_new_season_can_start(self):
        a, _ = self.new_manager()
        self.fill_squad(a)
        a.post("/api/league/join", json={})
        a.post("/api/league/start", json={})
        self.assertEqual(a.post("/api/league/new-season", json={}).status_code, 409)      # season still running
        first = self.play_season(a)
        self.assertEqual(first["league"]["status"], "finished")

        rec = first["my_record"]
        me = [r for r in first["standings"] if r["member_id"] == first["my_member_id"]][0]
        self.assertEqual((rec["position"], rec["points"], rec["won"], rec["lost"]), (me["position"], me["pts"], me["w"], me["l"]))
        self.assertEqual(rec["champion"], int(me["position"] == 1))

        honours = a.get("/api/achievements").get_json()
        self.assertEqual(honours["summary"]["seasons"], 1)
        self.assertEqual(honours["summary"]["played"], 14)
        earned = {b["id"] for b in honours["badges"] if b["earned"]}
        self.assertIn("debut", earned)
        self.assertEqual("champion" in earned, me["position"] == 1)
        self.assertEqual("podium" in earned, me["position"] <= 3)

        squad = a.get("/api/squad").get_json()
        self.assertFalse(squad["locked"])                                              # transfer window between seasons
        old_fixture = first["fixtures"][0]["id"]

        second = a.post("/api/league/new-season", json={}).get_json()
        self.assertEqual(second["league"]["status"], "open")
        self.assertNotEqual(second["league"]["id"], first["league"]["id"])
        self.assertTrue(a.get("/api/squad").get_json()["locked"])
        self.assertEqual(a.post("/api/league/new-season", json={}).status_code, 409)
        self.assertEqual(a.get(f"/api/fixtures/{old_fixture}").status_code, 200)       # old replays still open

        a.post("/api/league/start", json={})
        self.play_season(a)
        honours = a.get("/api/achievements").get_json()
        self.assertEqual(honours["summary"]["seasons"], 2)
        self.assertEqual(len(honours["seasons"]), 2)
        self.assertEqual(honours["seasons"][0]["league_id"], second["league"]["id"])   # newest first

    def test_new_season_needs_a_first_league(self):
        client, _ = self.new_manager()
        self.assertEqual(client.post("/api/league/new-season", json={}).status_code, 409)

    def test_incomplete_squad_cannot_join(self):
        client, _ = self.new_manager()
        self.assertEqual(client.post("/api/league/join", json={}).status_code, 409)
        self.assertIsNone(client.get("/api/league").get_json()["league"])


if __name__ == "__main__":
    unittest.main()
