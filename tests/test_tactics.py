"""Sprint 5 slice 1: tactics that count (effects, matchups, slots, engine, API, visible gap)."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend import config
from backend import engine as E
from backend import formation as F
from backend.tactics import (FIT_SHARES, POOR_FIT_EXTRA_MISTAKES, STYLE_FORMATION, Tactics, bot_style,
                             compute_effects, opponent_style, style_tactics)


def player(name, role, pos, ath=60, tech=60, d=60, rating=7.0):
    return {"name": name, "role": role, "positions": pos, "rating": rating, "ath_score": ath, "tech_score": tech,
            "def_score": d, "age": 25, "stamina": 8.0, "shirt_number": 1}


def xi(lb_ath=60, rb_ath=60, attackers_ath=60):
    return ([player("GK", "Goalkeeper", "GK"), player("LB", "Defender", "LB", ath=lb_ath),
             player("RB", "Defender", "RB", ath=rb_ath), player("CB1", "Defender", "CB", d=80),
             player("CB2", "Defender", "CB", d=78)]
            + [player(f"M{i}", "Midfielder", "CM") for i in range(3)]
            + [player("LW", "Attacker", "LW", ath=attackers_ath), player("ST", "Attacker", "ST", ath=attackers_ath),
               player("RW", "Attacker", "RW", ath=attackers_ath)])


def bench():
    return [player(f"B{i}", r, p) for i, (r, p) in enumerate([("Goalkeeper", "GK"), ("Defender", "CB"),
                                                               ("Midfielder", "CM"), ("Attacker", "ST")])]


class Effects(unittest.TestCase):
    def test_neutral_changes_nothing(self):
        e = compute_effects(Tactics(), "4-3-3", F.assign("4-3-3", xi()))
        self.assertEqual((e.chance_mult, e.resistance_mult, e.foul_mult, e.possession), (1.0, 1.0, 1.0, 0.0))
        self.assertEqual(set(e.lane_weight.values()), {1.0})
        self.assertEqual(set(e.exposure.values()), {0.0})
        self.assertEqual(e.lines, [])

    def test_fit_scales_benefit_and_risk(self):
        t = Tactics(fullback_right="overlapping")
        good = compute_effects(t, "4-3-3", F.assign("4-3-3", xi(rb_ath=85)))
        poor = compute_effects(t, "4-3-3", F.assign("4-3-3", xi(rb_ath=45)))
        self.assertGreater(good.lane_weight["R"], poor.lane_weight["R"])          # more benefit when it fits
        self.assertLess(good.exposure["R"], poor.exposure["R"])                   # less risk when it fits
        self.assertAlmostEqual(good.exposure["R"] / poor.exposure["R"], FIT_SHARES["good"][1] / FIT_SHARES["poor"][1])
        self.assertEqual(poor.mistakes["R"], POOR_FIT_EXTRA_MISTAKES)
        self.assertEqual(good.mistakes["R"], 0.0)
        self.assertIn("fit: Poor", poor.lines[0]["text"])
        self.assertIn("fit: Good", good.lines[0]["text"])

    def test_matchups_change_the_bet(self):
        t = Tactics(fullback_left="overlapping")
        base = compute_effects(t, "4-3-3", F.assign("4-3-3", xi(lb_ath=85)), opp_style="balanced")
        vs_bus = compute_effects(t, "4-3-3", F.assign("4-3-3", xi(lb_ath=85)), opp_style="park_the_bus")
        vs_counter = compute_effects(t, "4-3-3", F.assign("4-3-3", xi(lb_ath=85)), opp_style="counter_attack")
        self.assertGreater(vs_bus.lane_weight["L"], base.lane_weight["L"])
        self.assertGreater(vs_counter.exposure["L"], base.exposure["L"])
        self.assertTrue(vs_counter.lines[0]["why"])

    def test_back_four_only(self):
        t = Tactics(fullback_left="overlapping", fullback_right="inverted", cb_style="stopper")
        three = compute_effects(t, "3-5-2", F.assign("3-5-2", xi()))
        self.assertEqual(three.lines, [])
        four = compute_effects(t, "4-3-3", F.assign("4-3-3", xi()))
        self.assertEqual(len(four.lines), 3)

    def test_styles(self):
        self.assertEqual(opponent_style(Tactics(defensive_line="low", pressing="low")), "park_the_bus")
        self.assertEqual(opponent_style(Tactics(pressing="high")), "high_press")
        self.assertEqual(opponent_style(Tactics(fullback_left="overlapping")), "wing_play")
        self.assertEqual(opponent_style(Tactics(cb_style="ball_playing")), "possession")
        self.assertEqual(opponent_style(Tactics(), attackers_pace=85), "counter_attack")
        self.assertEqual(opponent_style(Tactics(), attackers_pace=60), "balanced")
        for team_id in range(1, 30):
            style = bot_style(team_id)
            self.assertEqual(bot_style(team_id), style)                          # deterministic
            t = style_tactics(style, STYLE_FORMATION[style])
            self.assertEqual(opponent_style(t), style)                           # the engine sees the same style


class Slots(unittest.TestCase):
    def test_every_formation_has_eleven_slots_and_lanes(self):
        for f in config.FORMATIONS:
            s = F.slots(f)
            self.assertEqual(len(s), 11, f)
            self.assertEqual(sum(x["role"] == "Goalkeeper" for x in s), 1)
            self.assertEqual({x["lane"] for x in s}, {"L", "C", "R"})

    def test_players_go_to_their_listed_positions(self):
        players = xi()
        players[1], players[2] = players[2], players[1]          # order must not matter
        assigned = {a["slot"]: a["player"]["name"] for a in F.assign("4-3-3", players)}
        self.assertEqual((assigned["LB"], assigned["RB"], assigned["LW"], assigned["RW"]), ("LB", "RB", "LW", "RW"))


class Engine(unittest.TestCase):
    def teams(self, rb_ath=60, attackers_ath=60):
        mk = lambda n, ath: {"name": n, "formation": "4-3-3", "starters": xi(rb_ath=ath, attackers_ath=attackers_ath),
                             "bench": bench()}
        return mk("H", rb_ath), mk("A", 60)

    def test_neutral_tactics_never_produce_counters(self):
        h, a = self.teams()
        for seed in range(1, 41):
            r = E.simulate_match(h, a, "balanced", seed=seed)
            self.assertFalse([e for e in r["events"] if e["type"] == "COUNTER" or e.get("tactic")])
            self.assertEqual(r["tactics_impact"], {"home": [], "away": []})

    def test_exposed_flank_invites_counters_and_is_named_in_the_report(self):
        h, a = self.teams(rb_ath=45)
        a["starters"] = xi(attackers_ath=88)                                       # pacey opponents
        bold = Tactics(fullback_right="overlapping", defensive_line="high")
        counters = 0
        texts = []
        for seed in range(1, 41):
            r = E.simulate_match(h, a, "balanced", seed=seed, home_tactics=bold)
            counters += sum(1 for e in r["events"] if e["type"] == "COUNTER" and e.get("exposed") == "home")
            texts += [l["text"] for l in r["tactics_impact"]["home"]]
        self.assertGreater(counters, 20)
        self.assertTrue(any("counter-attack" in t for t in texts))
        self.assertTrue(any("Overlapping (right)" in t for t in texts))

    def test_same_seed_two_setups_give_different_matches(self):
        h, a = self.teams()
        differ = 0
        for seed in range(1, 21):
            r1 = E.simulate_match(h, a, "balanced", seed=seed)
            r2 = E.simulate_match(h, a, "balanced", seed=seed, home_tactics=Tactics(pressing="high", defensive_line="high"))
            differ += r1["events"] != r2["events"]
        self.assertEqual(differ, 20)

    def test_tactics_and_styles_are_in_the_result(self):
        h, a = self.teams()
        r = E.simulate_match(h, a, "balanced", seed=3, home_tactics={"pressing": "high"})
        self.assertEqual(r["tactics"]["home"]["pressing"], "high")
        self.assertEqual(r["styles"]["home"], "high_press")


class WithDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "t.db"
        seed_database(config.PLAYERS_CSV, cls.db)
        cls.app = create_app(db_path=cls.db, auto_seed=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


class VisibleGap(WithDatabase):
    """Slice-1 sanity check: a clearly good and a clearly bad setup differ visibly but not absurdly."""

    def test_good_vs_bad_setup_on_a_real_squad(self):
        from backend.db.database import connect, fit_thresholds
        from backend.services.match_service import MatchService
        conn = connect(self.db)
        svc = MatchService(conn)
        th = fit_thresholds(conn)
        ids = {t["name"]: t["id"] for t in svc.list_teams()}
        me, opp = svc.build_team(ids["Everton"], "4-3-3"), svc.build_team(ids["Leicester City"], "4-3-3")
        conn.close()
        rival = style_tactics("counter_attack", "4-3-3")
        good = Tactics(fullback_left="stay_back_three", fullback_right="stay_back_three", defensive_line="low", pressing="low")
        bad = Tactics(fullback_left="overlapping", fullback_right="overlapping", defensive_line="high")
        def wins(t):
            return sum(E.simulate_match(me, opp, {"rating": 8, "patience": True}, seed=s, home_tactics=t,
                                        away_tactics=rival, fit_thresholds=th)["winner"] == "home" for s in range(1, 601)) / 6
        # v6-A balancing (counter risk no longer compounds) brought this gap from ~23 to ~8-9 points;
        # 600 seeds keep the check stable (300 seeds gave 6 to 11 depending on the seed set).
        gap = wins(good) - wins(bad)
        self.assertGreaterEqual(gap, 5, gap)
        self.assertLessEqual(gap, 25, gap)


class Api(WithDatabase):
    def manager(self):
        from backend.services.squad_service import SQUAD_RULES
        c = self.app.test_client()
        import itertools
        name = f"tacuser{next(Api._n)}"
        c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
        for role, n in SQUAD_RULES.items():
            have, off = 0, 0
            while have < n:
                for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                    if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                        have += 1
                off += 40
        c.post("/api/league/join", json={})
        c.post("/api/league/start", json={})
        return c

    import itertools as _it
    _n = _it.count(1)

    def test_preview_scout_save_play_snapshot(self):
        c = self.manager()
        nf = c.get("/api/league").get_json()["next_fixture"]
        pv = c.post("/api/tactics/preview", json={"formation": "4-3-3",
                                                   "tactics": {"fullback_left": "overlapping", "pressing": "high"}}).get_json()
        self.assertEqual(len(pv["slots"]), 11)
        self.assertEqual(len(pv["lines"]), 2)
        lb = [s for s in pv["slots"] if s["slot"] == "LB"][0]
        self.assertIn(lb["fit"], ("good", "ok", "poor"))
        self.assertTrue(lb["reason"].startswith("Sprint"))
        self.assertIsNotNone(pv["opponent"])
        self.assertEqual(set(pv["advantage"]), {"L", "C", "R"})
        three = c.post("/api/tactics/preview", json={"formation": "3-5-2", "tactics": {"fullback_left": "overlapping"}}).get_json()
        self.assertFalse(three["back_four"])
        self.assertEqual(three["tactics"]["fullback_left"], "default")
        self.assertEqual(c.post("/api/tactics/preview", json={"formation": "4-3-3", "tactics": {"pressing": "max"}}).status_code, 400)

        sc = c.get(f"/api/fixtures/{nf['id']}/scout").get_json()
        self.assertIn(sc["style"], ("park_the_bus", "high_press", "possession", "wing_play", "counter_attack", "balanced"))
        self.assertTrue(sc["notes"] and sc["tip"])

        saved = c.put("/api/lineup", json={"formation": "4-3-3", "tactics": {"fullback_left": "overlapping", "defensive_line": "high"}}).get_json()
        self.assertEqual(saved["tactics"]["fullback_left"], "overlapping")
        again = c.put("/api/lineup", json={"formation": "4-3-3"}).get_json()            # XI change keeps tactics
        self.assertEqual(again["tactics"]["defensive_line"], "high")
        self.assertEqual(c.put("/api/lineup", json={"formation": "4-3-3", "tactics": {"pressing": "max"}}).status_code, 400)

        res = c.post(f"/api/fixtures/{nf['id']}/play", json={}).get_json()
        side = nf["venue"]
        self.assertEqual(res["tactics"][side]["fullback_left"], "overlapping")
        self.assertIn("tactics_impact", res)
        conn = sqlite3.connect(self.db)
        snap = conn.execute("SELECT home_tactics, away_tactics FROM fixtures WHERE id = ?", (nf["id"],)).fetchone()
        conn.close()
        self.assertIn("overlapping", snap[0 if side == "home" else 1])
        replay = c.get(f"/api/fixtures/{nf['id']}").get_json()
        self.assertEqual(replay["tactics"][side]["defensive_line"], "high")

    def test_scout_is_members_only(self):
        a = self.manager()
        nf = a.get("/api/league").get_json()["next_fixture"]
        b = self.manager()
        if b.get("/api/league").get_json()["league"]["id"] != a.get("/api/league").get_json()["league"]["id"]:
            self.assertEqual(b.get(f"/api/fixtures/{nf['id']}/scout").status_code, 403)


if __name__ == "__main__":
    unittest.main()
