"""Database seeding, lineup building and API tests (uses the real players_21.csv)."""
import os
import random
import tempfile
import unittest
from pathlib import Path

from backend import config
from backend.db.database import connect
from backend.db.seed_from_csv import role_from_positions, seed_database
from backend.main import create_app
from backend.services.lineup import build_lineup, parse_formation
from backend.services.match_service import MatchService


def squad_player(name, role, rating, number=1):
    return {"name": name, "age": 25, "nationality": "X", "role": role, "rating": rating, "stamina": 7.0,
            "aggression": False, "injury_prone": False, "conduct": True, "shirt_number": number}


class Roles(unittest.TestCase):
    def test_first_listed_position_decides_the_role(self):
        self.assertEqual(role_from_positions("GK"), "Goalkeeper")
        self.assertEqual(role_from_positions("LWB, LB"), "Defender")      # the old substring rule said Attacker
        self.assertEqual(role_from_positions("RWB"), "Defender")
        self.assertEqual(role_from_positions("CAM, RW, ST"), "Midfielder")
        self.assertEqual(role_from_positions("RW, CF, ST"), "Attacker")
        self.assertEqual(role_from_positions("CDM, CB"), "Midfielder")


class LineupBuilder(unittest.TestCase):
    def full_squad(self):
        squad, n = [], 1
        for role, count in (("Goalkeeper", 3), ("Defender", 8), ("Midfielder", 8), ("Attacker", 5)):
            for i in range(count):
                squad.append(squad_player(f"{role[:3]}{i}", role, 9.0 - i * 0.3, n))
                n += 1
        return squad

    def test_formation_counts_and_order(self):
        for text in ("4-4-2", "4-3-3", "3-5-2", "5-3-2", "4-5-1", "3-4-3"):
            f = parse_formation(text)
            lineup = build_lineup(self.full_squad(), f)
            roles = [p["role"] for p in lineup["starters"]]
            self.assertEqual(len(roles), 11)
            self.assertEqual(roles[0], "Goalkeeper")
            self.assertEqual((roles.count("Defender"), roles.count("Midfielder"), roles.count("Attacker")), f)
            attackers = [p for p in lineup["starters"] if p["role"] == "Attacker"]
            self.assertEqual(attackers[0]["rating"], max(p["rating"] for p in attackers))   # best first

    def test_bench_has_a_goalkeeper_and_each_role(self):
        lineup = build_lineup(self.full_squad(), (4, 3, 3))
        self.assertEqual(len(lineup["bench"]), 7)
        self.assertEqual({p["role"] for p in lineup["bench"]}, {"Goalkeeper", "Defender", "Midfielder", "Attacker"})
        names = {p["name"] for p in lineup["starters"]}
        self.assertTrue(all(p["name"] not in names for p in lineup["bench"]))

    def test_short_squad_is_filled_with_out_of_position_players(self):
        squad = [squad_player("GK", "Goalkeeper", 7)] + \
                [squad_player(f"D{i}", "Defender", 7) for i in range(5)] + \
                [squad_player(f"M{i}", "Midfielder", 8) for i in range(6)] + \
                [squad_player("A0", "Attacker", 6)]
        lineup = build_lineup(squad, (4, 3, 3))                  # only 1 natural attacker for 3 slots
        roles = [p["role"] for p in lineup["starters"]]
        self.assertEqual((roles.count("Defender"), roles.count("Midfielder"), roles.count("Attacker")), (4, 3, 3))
        self.assertEqual(len(lineup["notes"]), 2)
        self.assertEqual(len({p["name"] for p in lineup["starters"]}), 11)

    def test_no_goalkeeper_is_an_error(self):
        squad = [squad_player(f"P{i}", "Defender", 7) for i in range(14)]
        with self.assertRaises(ValueError):
            build_lineup(squad, (4, 4, 2))

    def test_bad_formations_are_rejected(self):
        for bad in ("4-4-3", "4-4", "a-b-c"):
            with self.assertRaises(ValueError):
                parse_formation(bad)


class WithDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "test.db"
        cls.summary = seed_database(config.PLAYERS_CSV, cls.db_path)
        cls.app = create_app(db_path=cls.db_path, auto_seed=False)
        cls.client = cls.app.test_client()
        cls.teams = cls.client.get("/api/teams").get_json()
        cls.ids = {t["name"]: t["id"] for t in cls.teams}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


class Seeding(WithDatabase):
    def test_counts(self):
        self.assertTrue(self.summary["seeded"])
        self.assertEqual((self.summary["teams"], self.summary["referees"]), (681, 10))
        self.assertGreater(self.summary["players"], 18000)

    def test_second_seed_is_a_no_op(self):
        self.assertFalse(seed_database(config.PLAYERS_CSV, self.db_path)["seeded"])

    def test_values_are_converted_to_engine_scale(self):
        conn = connect(self.db_path)
        try:
            lo, hi = conn.execute("SELECT MIN(stamina), MAX(stamina) FROM players").fetchone()
            self.assertTrue(0 <= lo and hi <= 10 and hi > 9)                 # stamina was 0-100 in the CSV
            self.assertEqual(conn.execute("SELECT MAX(rating) FROM players").fetchone()[0], 9.3)   # best player in the file is 93 overall
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM players WHERE injury_prone=1").fetchone()[0] > 500, True)
            roles = {r[0] for r in conn.execute("SELECT DISTINCT role FROM players")}
            self.assertEqual(roles, {"Goalkeeper", "Defender", "Midfielder", "Attacker"})
            self.assertEqual(conn.execute("SELECT rating FROM coaches c JOIN teams t ON t.id=c.team_id "
                                          "WHERE t.name='Manchester City'").fetchone()[0], 10)
        finally:
            conn.close()

    def test_every_club_can_field_every_formation(self):
        conn = connect(self.db_path)
        try:
            svc = MatchService(conn)
            for t in self.teams:
                for f in config.FORMATIONS:
                    team = svc.build_team(t["id"], f)
                    self.assertEqual(len(team["starters"]), 11, (t["name"], f))
                    self.assertEqual(team["starters"][0]["role"], "Goalkeeper")
                    self.assertTrue(any(p["role"] == "Goalkeeper" for p in team["bench"]), (t["name"], f))
        finally:
            conn.close()


class Api(WithDatabase):
    def test_meta_and_teams(self):
        meta = self.client.get("/api/meta").get_json()
        self.assertEqual(len(meta["referees"]), 10)
        self.assertIn("4-3-3", meta["formations"])
        self.assertEqual(len(self.teams), 681)
        found = self.client.get("/api/teams?q=real madrid").get_json()
        self.assertTrue(any(t["name"] == "Real Madrid" for t in found))

    def test_lineup_preview(self):
        r = self.client.get(f"/api/teams/{self.ids['Real Madrid']}/lineup?formation=4-3-3")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(len(data["starters"]), 11)
        self.assertEqual(data["formation"], [4, 3, 3])
        self.assertEqual(self.client.get("/api/teams/1/lineup?formation=9-9-9").status_code, 400)
        self.assertEqual(self.client.get("/api/teams/999999/lineup").status_code, 404)


class CalibrationRegression(WithDatabase):
    """Guards the calibrated profile: if a code change breaks realism, this fails."""

    def test_calibrated_profile_stays_realistic(self):
        from backend.calibration import build_fixtures, build_mismatches, measure
        from backend.engine import CALIBRATED
        m = measure(CALIBRATED, build_fixtures(200, seed=5, db_path=self.db_path),
                    build_mismatches(1, db_path=self.db_path))
        self.assertTrue(2.2 <= m["goals"] <= 3.3, m["goals"])
        self.assertTrue(18 <= m["fouls"] <= 27, m["fouls"])
        self.assertTrue(3.0 <= m["yellow_cards"] <= 5.0, m["yellow_cards"])
        self.assertLess(m["red_cards"], 0.4)
        self.assertTrue(0.6 <= m["favourite_win_rate"] <= 0.85, m["favourite_win_rate"])
        self.assertLess(m["top_scorer_share"], 0.9)        # goals are not all scored by one player


if __name__ == "__main__":
    unittest.main()
