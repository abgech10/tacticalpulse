"""v6 slice A: live coaching, decision evaluator (Layer 2), momentum, decision log, upgrade to schema 5."""
import itertools
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend import coaching as C
from backend import config
from backend import engine as E
from backend.tactics import Tactics
from tests.test_tactics import bench, xi


def teams(rb_ath=60):
    return ({"name": "H", "formation": "4-3-3", "starters": xi(rb_ath=rb_ath), "bench": bench()},
            {"name": "A", "formation": "4-3-3", "starters": xi(attackers_ath=85), "bench": bench()})


def match(seed=5, **kw):
    h, a = teams()
    return E.build_match(h, a, "balanced", seed=seed, **kw)


class Pauses(unittest.TestCase):
    def test_pause_points_and_rules(self):
        seen_conceded = False
        for seed in range(1, 30):
            m, decisions = match(seed), []
            while (p := C.next_pause(m, "home", decisions)) is not None:
                self.assertTrue(p["minute"] in C.PAUSE_MINUTES or p["reason"] == "conceded")
                if decisions:
                    self.assertGreaterEqual(p["minute"] - decisions[-1]["minute"], C.MIN_PROMPT_GAP)
                seen_conceded |= p["reason"] == "conceded"
                decisions.append({"minute": p["minute"]})
                m.apply_decision(p["minute"], "home", {})
            self.assertLessEqual(len(decisions), C.MAX_PROMPTS)
            self.assertTrue(m.finished)
        self.assertTrue(seen_conceded)

    def test_options_are_legal_and_deterministic(self):
        m = match(7)
        C.next_pause(m, "home", [])
        a, b = C.options_for(m, "home"), C.options_for(m, "home")
        self.assertEqual(a, b)
        self.assertEqual(a[0]["id"], "keep")
        self.assertEqual(len(a), 1 + C.OPTIONS_SHOWN)                     # "Keep as is" + 3 distinct changes (v6-A2)
        self.assertEqual(len({json_key(o) for o in a}), len(a))
        for o in a:
            self.assertIn("preview", o)
            if "tactics" in o["change"]:
                Tactics.from_dict(o["change"]["tactics"])           # valid tactics
        three = E.build_match({"name": "H", "formation": "3-5-2", "starters": xi(), "bench": bench()},
                              teams()[1], "balanced", seed=7)
        C.next_pause(three, "home", [])
        for o in C.options_for(three, "home"):
            t = o["change"].get("tactics", {})
            self.assertEqual(t.get("fullback_left", "default"), "default")   # no full-back roles in a back three


def json_key(o):
    import json as _json
    return _json.dumps(o["change"], sort_keys=True)


class Evaluator(unittest.TestCase):
    def test_evaluation_never_touches_the_real_future(self):
        m1, m2 = match(11), match(11)
        p = C.next_pause(m1, "home", [])
        C.next_pause(m2, "home", [])
        C.evaluate(m1, "home", C.options_for(m1, "home"), runs=10)       # judging must not consume m1's RNG
        m1.apply_decision(p["minute"], "home", {})
        m2.apply_decision(p["minute"], "home", {})
        m1.run_until(90)
        m2.run_until(90)
        self.assertEqual(m1.result(), m2.result())

    def test_same_state_same_verdict(self):
        def judge():
            m = match(12)
            C.next_pause(m, "home", [])
            ev = C.evaluate(m, "home", C.options_for(m, "home"), runs=12)
            return ev, C.verdict(ev, "keep")
        self.assertEqual(judge(), judge())

    def test_verdict_thresholds(self):
        # gap = distance to the best option's value, gap_se = standard error of the paired difference (v6-A2)
        o = lambda label, v, win, gd, c, gap, se: {"label": label, "expected_points": v, "value": v, "win": win,
                                                  "goal_diff": gd, "two_plus_counters": c, "gap": gap, "gap_se": se}
        ev = {"runs": 300, "best": "a", "options": {
            "a": o("A", 2.0, .6, 1.0, 0, 0.0, 0.0),
            "b": o("B", 1.95, .58, .9, 0, 0.05, 0.04),          # within the good margin and not significant -> good
            "c": o("C", 1.8, .5, .5, 0, 0.20, 0.04),            # between the margins -> fair
            "d": o("D", 1.2, .3, -.5, .5, 0.80, 0.05),          # clearly past the poor margin -> poor
            "e": o("E", 1.68, .4, 0, 0, 0.32, 0.05),            # past the poor margin but within one SE -> fair
            "f": o("F", 1.92, .55, .8, 0, 0.08, 0.02)}}         # inside the good margin but significantly worse -> fair
        self.assertEqual(C.verdict(ev, "a")["call"], "good")
        self.assertEqual(C.verdict(ev, "b")["call"], "good")
        self.assertIn("practically as good as the best option", C.verdict(ev, "b")["reason"])
        self.assertEqual(C.verdict(ev, "c")["call"], "fair")
        self.assertEqual(C.verdict(ev, "e")["call"], "fair")
        self.assertEqual(C.verdict(ev, "f")["call"], "fair")
        poor = C.verdict(ev, "d")
        self.assertEqual(poor["call"], "poor")
        self.assertLess(poor["momentum"], 0)
        self.assertIn("counter-attacks", poor["reason"])


class Momentum(unittest.TestCase):
    def test_momentum_is_timed_capped_and_switchable(self):
        m = match(3)
        m.run_until(40)
        m.apply_decision(40, "home", {"momentum": 5.0})                   # capped
        self.assertEqual(m.momentum_at(m.home, 41), E.MOMENTUM_MAX)
        self.assertEqual(m.momentum_at(m.home, 40 + E.MOMENTUM_MINUTES), E.MOMENTUM_MAX)
        self.assertEqual(m.momentum_at(m.home, 41 + E.MOMENTUM_MINUTES), 0)
        self.assertEqual(m.momentum_at(m.away, 41), 0)

    def test_momentum_lifts_attacks_in_its_window(self):
        def attacks(mom):
            n = 0
            for seed in range(1, 121):
                m = match(seed)
                m.run_until(60)
                m.apply_decision(60, "home", {"momentum": mom} if mom else {})
                m.run_until(90)
                n += sum(1 for e in m.events if e.get("team") == "home" and e["type"] in ("ASSIST", "ASSIST_FAIL")
                         and 61 <= e["minute"] <= 70)
            return n
        self.assertGreater(attacks(E.MOMENTUM_MAX), attacks(0))

    def test_live_with_keep_everywhere_equals_instant_when_momentum_is_off(self):
        saved = E.DECISION_MOMENTUM_ENABLED
        E.DECISION_MOMENTUM_ENABLED = False
        try:
            h, a = teams()
            instant = E.simulate_match(h, a, "balanced", seed=21)
            m, decisions = match(21), []
            while (p := C.next_pause(m, "home", decisions)) is not None:
                decisions.append({"minute": p["minute"]})
                m.apply_decision(p["minute"], "home", {"momentum": E.MOMENTUM_MAX})   # ignored when off
            self.assertEqual(m.result(), instant)
        finally:
            E.DECISION_MOMENTUM_ENABLED = saved


class LiveApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "live.db"
        seed_database(config.PLAYERS_CSV, cls.db)
        cls.app = create_app(db_path=cls.db, auto_seed=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    _n = itertools.count(1)

    def manager(self, start=True):
        from backend.services.squad_service import SQUAD_RULES
        c = self.app.test_client()
        name = f"livecoach{next(self._n)}"
        c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
        for role, n in SQUAD_RULES.items():
            have, off = 0, 0
            while have < n:
                for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                    if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                        have += 1
                off += 40
        c.post("/api/league/join", json={})
        if start:
            c.post("/api/league/start", json={})
        return c

    def test_full_live_match(self):
        c = self.manager()
        nf = c.get("/api/league").get_json()["next_fixture"]
        s = c.post(f"/api/fixtures/{nf['id']}/live/start", json={}).get_json()
        self.assertEqual(s["status"], "paused")
        self.assertTrue(all(e["minute"] <= s["minute"] for e in s["events"]))          # nothing from the future
        self.assertEqual(c.get(f"/api/fixtures/{nf['id']}/live").get_json(), s)       # refresh resumes exactly
        self.assertEqual(c.post(f"/api/fixtures/{nf['id']}/play", json={}).status_code, 409)
        self.assertTrue(c.get("/api/league").get_json()["next_fixture"]["live"])
        self.assertEqual(c.post(f"/api/fixtures/{nf['id']}/live/decide", json={"option_id": "nope"}).status_code, 400)
        other = self.manager(start=False)
        self.assertEqual(other.get(f"/api/fixtures/{nf['id']}/live").status_code, 403)
        while s["status"] == "paused":
            s = c.post(f"/api/fixtures/{nf['id']}/live/decide", json={"option_id": s["pause"]["options"][-1]["id"]}).get_json()
            self.assertIn(s["verdict"]["call"], ("good", "fair", "poor"))
        self.assertEqual(s["status"], "finished")
        self.assertEqual(c.post(f"/api/fixtures/{nf['id']}/live/decide", json={"option_id": "keep"}).status_code, 409)
        stored = c.get(f"/api/fixtures/{nf['id']}").get_json()
        self.assertEqual(stored["score"], s["report"]["score"])
        self.assertEqual(len(stored["decisions"]), len(s["decisions"]))
        self.assertTrue(all(r["p"] == 1 for r in c.get("/api/league").get_json()["standings"]))
        conn = sqlite3.connect(self.db)
        rows = conn.execute("SELECT phase, evaluation, momentum, outcome FROM tactical_decisions WHERE fixture_id = ?",
                            (nf["id"],)).fetchall()
        conn.close()
        live_rows = [r for r in rows if r[0] == "live"]
        self.assertEqual(len(live_rows), len(s["decisions"]))
        self.assertTrue(all(C.EVAL_RUNS_MIN <= json.loads(r[1])["runs"] <= C.EVAL_RUNS_MAX for r in live_rows))
        self.assertEqual(sum(r[0] == "pre" for r in rows), 1)
        self.assertTrue(all(r[3] in ("W", "D", "L") for r in rows))

    def test_abandoned_live_match_finishes_itself(self):
        c = self.manager()
        nf = c.get("/api/league").get_json()["next_fixture"]
        c.post(f"/api/fixtures/{nf['id']}/live/start", json={})
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE live_matches SET updated_at = '2000-01-01 00:00:00' WHERE fixture_id = ?", (nf["id"],))
        conn.commit()
        conn.close()
        s = c.get(f"/api/fixtures/{nf['id']}/live").get_json()
        self.assertIn(s["status"], ("abandoned", "finished"))
        self.assertTrue(all(d["call"] == "auto" for d in s["decisions"]))
        self.assertEqual(c.get(f"/api/fixtures/{nf['id']}").status_code, 200)


class UpgradeToLive(unittest.TestCase):
    def test_schema_4_database_is_upgraded_without_losing_anything(self):
        from backend.db.database import SCHEMA_VERSION, V5_COLUMNS, schema_version
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v4.db"
            seed_database(config.PLAYERS_CSV, db)
            app = create_app(db_path=db, auto_seed=False)
            c = app.test_client()
            c.post("/api/auth/register", json={"username": "v4coach", "password": "secret1", "club_name": "Four FC"})
            LiveApi.manager.__wrapped__ if False else None
            from backend.services.squad_service import SQUAD_RULES
            for role, n in SQUAD_RULES.items():
                have, off = 0, 0
                while have < n:
                    for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                        if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                            have += 1
                    off += 40
            c.post("/api/league/join", json={})
            c.post("/api/league/start", json={})
            while (nf := c.get("/api/league").get_json()["next_fixture"]):
                c.post(f"/api/fixtures/{nf['id']}/play", json={})
            conn = sqlite3.connect(db)
            for table, cols in V5_COLUMNS.items():
                for name, _ in cols:
                    conn.execute(f"ALTER TABLE {table} DROP COLUMN {name}")
            conn.execute("UPDATE meta SET value = '4' WHERE key = 'schema_version'")
            conn.commit()
            before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("users", "squad_players", "fixtures", "season_records", "tactical_decisions")}
            conn.close()
            upgraded = create_app(db_path=db, auto_seed=True)
            conn = sqlite3.connect(db)
            self.assertEqual(schema_version(conn), SCHEMA_VERSION)
            for table, count in before.items():
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], count, table)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(tactical_decisions)")}
            self.assertTrue({"evaluation", "momentum"} <= cols)
            conn.close()
            c2 = upgraded.test_client()
            self.assertEqual(c2.post("/api/auth/login", json={"username": "v4coach", "password": "secret1"}).status_code, 200)
            self.assertEqual(c2.get("/api/achievements").get_json()["summary"]["seasons"], 1)


if __name__ == "__main__":
    unittest.main()


class BalanceRegression(unittest.TestCase):
    """Loose guard for the balance lab: tactics swing results, but within sane bounds (holdout seeds)."""

    def test_swing_stays_bounded(self):
        from backend import tactics_lab as L
        from backend.db.seed_from_csv import seed_database
        from backend.tactics import STYLE_FORMATION, style_tactics
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "lab.db"
            seed_database(config.PLAYERS_CSV, db)
            squads, opponents, th = L.load(db)
            me = squads["Everton"]
            grid = [Tactics(defensive_line=line, pressing=press) for line in ("low", "medium", "high")
                    for press in ("low", "medium", "high")] + [Tactics(fullback_left="overlapping", fullback_right="overlapping")]
            for style in ("counter_attack", "park_the_bus"):
                theirs = style_tactics(style, STYLE_FORMATION[style])
                rates = {t: L.win_rate(me, opponents[style], t, theirs, th, 40) for t in grid}
                best, worst = max(rates, key=rates.get), min(rates, key=rates.get)
                hold = lambda t: L.win_rate(me, opponents[style], t, theirs, th, 40, first_seed=10_001)
                neutral = hold(Tactics())
                self.assertLessEqual(hold(best) - neutral, 25, style)
                self.assertLessEqual(neutral - hold(worst), 25, style)
