"""v6-C2: tactical roles (Part A) and the drag-and-drop lineup's slot order (Part B).

Part A: roles belong to a line, collisions are warned about on the card and named in the report, momentum only moves
when the choice mattered (A4), no option is the best call in more than 25% of the standard test states (A3), and the
engine stays deterministic. Part B: the XI in slot order is checked again by the server and round-trips through save
and load in the existing starter_ids column.
"""
import itertools
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend import coaching as C
from backend import config
from backend import engine as E
from backend import formation as F
from backend.tactics import Tactics, compute_effects
from tests.test_tactics import bench, xi

# a winger who passes well and dribbles badly (attributes as in players.attrs)
PASSER = {"short_passing": 90, "vision": 85, "ball_control": 70, "dribbling": 40, "agility": 50,
          "acceleration": 50, "crossing": 55}


def home(lw_attrs=None, formation="4-3-3"):
    starters = xi()
    if lw_attrs is not None:
        starters[8] = {**starters[8], "attrs": dict(lw_attrs)}               # index 8 = LW in tests.test_tactics.xi
    return {"name": "H", "formation": formation, "starters": starters, "bench": bench()}


def away():
    return {"name": "A", "formation": "4-3-3", "starters": xi(attackers_ath=70), "bench": bench()}


# ------------------------------------------------------------------------------------------------------- Part A
class RolesBelongToALine(unittest.TestCase):
    def test_a_role_outside_its_line_is_refused(self):
        with self.assertRaises(ValueError) as ctx:
            Tactics(winger_left="overlapping")                               # a full-back role on a winger
        self.assertIn("left full-back role (defence), not a left winger role (attack)", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            Tactics(striker="build_up")                                      # a centre-back role on the 9
        self.assertIn("not a striker role (attack)", str(ctx.exception))
        with self.assertRaises(ValueError):
            Tactics(cam_role="dribble")                                      # a winger role on the 10
        with self.assertRaises(ValueError):
            Tactics.from_dict({"dm_passing": "false_nine"})
        Tactics(winger_left="dribble", striker="false_nine", cam_role="free_roam")   # each in its own line: fine

    def test_roles_without_a_player_for_them_go_back_to_default(self):
        t = Tactics(winger_left="dribble", winger_right_width="wide", cam_role="third_midfielder")
        self.assertEqual(t.for_formation("5-3-2").winger_left, "default")    # 5-3-2 has no wingers
        self.assertEqual(t.for_formation("4-3-3").cam_role, "default")       # third midfielder: 4-5-1/3-5-2/4-4-2
        self.assertEqual(t.for_formation("4-5-1").cam_role, "third_midfielder")


class OptionsNotCommands(unittest.TestCase):
    def actions(self, style, seeds=range(1, 401)):                         # ~1 attack a match down his lane
        tried = {a: [0, 0] for a in ("dribble", "cross", "pass")}           # attempts, failures
        for s in seeds:
            r = E.simulate_match(home(PASSER), away(), "balanced", seed=s, home_tactics=Tactics(winger_left=style))
            for e in r["events"]:
                if e.get("team") == "home" and e.get("lane") == "L" and e.get("action"):
                    tried[e["action"]][0] += 1
                    tried[e["action"]][1] += not e["action_ok"]
        return tried

    def test_a_good_passer_told_to_dribble_fails_more_often(self):
        dribble, passing = self.actions("dribble"), self.actions("accurate_pass")
        fail = lambda t, a: t[a][1] / t[a][0]
        self.assertGreater(dribble["dribble"][0], dribble["pass"][0])        # he tries the instruction most...
        self.assertGreater(dribble["pass"][0], 0)                            # ...but still plays to his strength
        self.assertGreater(fail(dribble, "dribble"), fail(passing, "pass") + 0.15)

    def test_neutral_winger_draws_nothing_new(self):
        r = E.simulate_match(home(PASSER), away(), "balanced", seed=4)
        self.assertFalse([e for e in r["events"] if e.get("action")])
        self.assertEqual(r["events"], E.simulate_match(home(), away(), "balanced", seed=4)["events"])


class Collisions(unittest.TestCase):
    CLASH = Tactics(fullback_left="overlapping", winger_left_width="wide")

    def test_collision_is_flagged_by_the_effects_the_card_uses(self):
        eff = compute_effects(self.CLASH, "4-3-3", F.assign("4-3-3", xi()))
        self.assertEqual([w["id"] for w in eff.warnings], ["overlap_wide"])
        self.assertIn("share the left lane", eff.warnings[0]["text"])
        self.assertGreater(eff.turnovers["L"], 0)
        combo = compute_effects(Tactics(cb_distribution="build_up", dm_passing="retain"), "4-3-3", F.assign("4-3-3", xi()))
        self.assertEqual(combo.warnings, [])                                 # a synergy is not a warning
        self.assertEqual([i["id"] for i in combo.interactions], ["buildup_retain"])
        self.assertEqual(compute_effects(Tactics(), "4-3-3", F.assign("4-3-3", xi())).interactions, [])

    def test_report_names_the_interaction(self):
        clash_events, named = 0, []
        for seed in range(1, 21):
            r = E.simulate_match(home(), away(), "balanced", seed=seed, home_tactics=self.CLASH)
            clash_events += sum(1 for e in r["events"] if e.get("tactic") == "clash_overlap_wide_left")
            named += [l for l in r["tactics_impact"]["home"] if l.get("interaction") == "overlap_wide"]
        self.assertEqual(len(named), 20)                                     # in every report
        self.assertTrue(named[0]["text"].startswith("Role clash: Overlapping left-back and a wide left winger"))
        self.assertEqual(named[0]["kind"], "risk")
        self.assertGreater(clash_events, 0)                                  # and it happened on the pitch


class MomentumOnlyWhenItMattered(unittest.TestCase):
    """A4: near-equal options give no momentum; a clear good or poor call still does."""

    @staticmethod
    def ev(values, se=0.03):
        best = max(values, key=values.get)
        o = lambda k, v: {"label": k.upper(), "expected_points": v, "value": v, "win": .5, "goal_diff": 0.0,
                          "two_plus_counters": 0, "gap": round(values[best] - v, 6), "gap_se": 0.0 if k == best else se}
        return {"runs": 300, "best": best, "options": {k: o(k, v) for k, v in values.items()}}

    def test_near_equal_options_give_no_momentum(self):
        near = self.ev({"a": 2.00, "b": 1.97, "c": 1.94})                     # every option within 0.10
        for choice in ("a", "b"):
            v = C.verdict(near, choice)
            self.assertEqual(v["call"], "good")
            self.assertEqual(v["momentum"], 0.0)
            self.assertIn("options were close", v["message"])

    def test_a_clear_good_call_earns_momentum_and_a_clear_poor_call_the_penalty(self):
        clear = self.ev({"a": 2.00, "b": 1.50, "c": 1.95})
        self.assertEqual(C.verdict(clear, "a")["momentum"], E.MOMENTUM_STRENGTH)         # beat the worst by 0.50
        self.assertEqual(C.verdict(clear, "c")["momentum"], E.MOMENTUM_STRENGTH)         # good, and it mattered
        poor = C.verdict(clear, "b")
        self.assertEqual(poor["call"], "poor")
        self.assertEqual(poor["momentum"], -E.MOMENTUM_STRENGTH)
        self.assertIn("Heads drop", poor["message"])

    def test_threshold_is_the_gap_to_the_option_that_was_not_chosen(self):
        just_over = self.ev({"a": 2.00, "b": 1.89})                          # best beats the other by 0.11
        just_under = self.ev({"a": 2.00, "b": 1.91})                         # by 0.09
        self.assertGreater(C.MOMENTUM_MIN_GAP, 0.09)
        self.assertLess(C.MOMENTUM_MIN_GAP, 0.11)
        self.assertNotEqual(C.verdict(just_over, "a")["momentum"], 0.0)
        self.assertEqual(C.verdict(just_under, "a")["momentum"], 0.0)

    def test_switches_still_work(self):
        clear = self.ev({"a": 2.00, "b": 1.50})
        saved = E.DECISION_MOMENTUM_ENABLED
        E.DECISION_MOMENTUM_ENABLED = False
        try:
            self.assertEqual(C.verdict(clear, "a")["momentum"], 0.0)
            self.assertIn("switched off", C.verdict(clear, "a")["message"])
        finally:
            E.DECISION_MOMENTUM_ENABLED = saved
        m = E.build_match(home(), away(), "balanced", seed=3)
        m.run_until(60)
        m.apply_decision(60, "home", {"momentum": 9.0})
        self.assertEqual(m.momentum_at(m.home, 61), E.MOMENTUM_MAX)
        self.assertEqual(m.momentum_at(m.home, 61 + E.MOMENTUM_MINUTES), 0)


class Determinism(unittest.TestCase):
    def test_same_seed_and_decisions_give_the_same_match_with_roles(self):
        t = Tactics(fullback_left="underlapping", winger_left="dribble", winger_left_width="narrow",
                    striker="false_nine", cb_distribution="build_up", dm_passing="retain", cam_role="free_roam")
        kw = dict(seed=31, home_tactics=t, decisions=[{"minute": 60, "side": "home", "change": {
            "tactics": {"fullback_right": "overlapping", "winger_right": "early_cross", "winger_right_width": "wide"},
            "momentum": E.MOMENTUM_STRENGTH}}])
        first = E.simulate_match(home(PASSER), away(), "balanced", **kw)
        self.assertEqual(first, E.simulate_match(home(PASSER), away(), "balanced", **kw))
        self.assertNotEqual(first["events"], E.simulate_match(home(PASSER), away(), "balanced", seed=31)["events"])


# ------------------------------------------------------------------------------------------- with a database
class WithDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "c2.db"
        seed_database(config.PLAYERS_CSV, cls.db)
        cls.app = create_app(db_path=cls.db, auto_seed=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    _n = itertools.count(1)

    def manager(self, league=False):
        from backend.services.squad_service import SQUAD_RULES
        c = self.app.test_client()
        name = f"c2user{next(self._n)}"
        c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
        for role, n in SQUAD_RULES.items():
            have, off = 0, 0
            while have < n:
                for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                    if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                        have += 1
                off += 40
        if league:
            c.post("/api/league/join", json={})
            c.post("/api/league/start", json={})
        return c

    @staticmethod
    def order(client, formation="4-3-3", **extra):
        """Player ids in slot order, as the pitch shows them (the preview places them)."""
        pv = client.post("/api/tactics/preview", json={"formation": formation, "tactics": {}, **extra}).get_json()
        return [s["player_id"] for s in sorted(pv["slots"], key=lambda s: s["index"])], pv


class CardAndReport(WithDb):
    def test_role_outside_its_line_is_refused_by_the_api(self):
        c = self.manager()
        r = c.post("/api/tactics/preview", json={"formation": "4-3-3", "tactics": {"cam_role": "dribble"}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("not a creative midfielder (10) role", r.get_json()["error"])
        self.assertEqual(c.put("/api/lineup", json={"formation": "4-3-3", "tactics": {"striker": "overlapping"}}).status_code, 400)

    def test_collision_warning_on_the_card_and_in_the_report(self):
        c = self.manager(league=True)
        clash = {"fullback_left": "overlapping", "winger_left_width": "wide"}
        pv = c.post("/api/tactics/preview", json={"formation": "4-3-3", "tactics": clash}).get_json()
        self.assertEqual([w["id"] for w in pv["warnings"]], ["overlap_wide"])
        self.assertIn("share the left lane", pv["warnings"][0]["text"])
        lw = [s for s in pv["slots"] if s["slot"] == "LW"][0]
        self.assertEqual(lw["job"], "wide")                                  # each slot shows its role
        self.assertTrue(lw["job_label"])
        c.put("/api/lineup", json={"formation": "4-3-3", "tactics": clash})
        nf = c.get("/api/league").get_json()["next_fixture"]
        res = c.post(f"/api/fixtures/{nf['id']}/play", json={}).get_json()
        named = [l for l in res["tactics_impact"][nf["venue"]] if l.get("interaction") == "overlap_wide"]
        self.assertEqual(len(named), 1)
        self.assertTrue(named[0]["text"].startswith("Role clash:"))


class BalanceLab(WithDb):
    def test_lab_reports_role_shares_and_none_is_above_the_cap(self):
        """The first 12 + 12 of the standard test states, with the lab's own adaptive evaluation (about a minute).
        Measured: largest share 4 of 24 (17%); with the v6-C6d stopper it was 14 of 24 (58%). The full set (110 states,
        about 5 minutes) is `python -m backend.tactics_lab --runs 0 --pairs 0 --roles 55`."""
        from backend import tactics_lab as lab
        r = lab.role_shares(per_kind=12, db_path=self.db)
        self.assertEqual(r["states"], 24)
        self.assertAlmostEqual(sum(r["shares"].values()), 1.0)
        self.assertEqual({k: sum(v.values()) for k, v in r["by_kind"].items()}, {"synthetic": 12, "club": 12})
        self.assertLessEqual(r["max_share"], lab.ROLE_SHARE_MAX, r["shares"])
        self.assertLessEqual(r["shares"].get("stopper centre-backs", 0), lab.ROLE_SHARE_MAX)
        self.assertTrue(r["ok"])
        self.assertLess(r["best_call_earns_momentum"], 1.0)                  # A4: close calls earn nothing


class RoleAttributesUpgrade(unittest.TestCase):
    """A database built before v6-C2 gets the role attributes at start-up, keeps everything else, and its schema is not
    touched (the fill is data only, not a migration step)."""

    def test_old_attrs_are_extended_in_place(self):
        from backend.db.database import SCHEMA_VERSION, schema_version
        from backend.main import create_app
        from backend.db.seed_from_csv import seed_database
        from backend.services.attributes import ROLE_ATTRIBUTES
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "old.db"
            seed_database(config.PLAYERS_CSV, db)
            c = create_app(db_path=db, auto_seed=False).test_client()
            c.post("/api/auth/register", json={"username": "olduser", "password": "secret1", "club_name": "Old FC"})
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            expected = {}
            for row in conn.execute("SELECT id, attrs FROM players WHERE attrs IS NOT NULL").fetchall():
                attrs = json.loads(row["attrs"])
                if len(expected) < 3:
                    expected[row["id"]] = {k: attrs[k] for k in ROLE_ATTRIBUTES}
                conn.execute("UPDATE players SET attrs = ? WHERE id = ?",
                             (json.dumps({k: v for k, v in attrs.items() if k not in ROLE_ATTRIBUTES}), row["id"]))
            th = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'fit_thresholds'").fetchone()[0])
            th.pop("roles", None)
            conn.execute("UPDATE meta SET value = ? WHERE key = 'fit_thresholds'", (json.dumps(th),))
            conn.commit()
            objects = lambda cn: [tuple(r) for r in cn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")]
            schema_before = objects(conn)
            conn.close()

            create_app(db_path=db, auto_seed=True)                           # what run.py does
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            for pid, want in expected.items():
                attrs = json.loads(conn.execute("SELECT attrs FROM players WHERE id = ?", (pid,)).fetchone()[0])
                self.assertEqual({k: attrs[k] for k in ROLE_ATTRIBUTES}, want)
            self.assertIn("roles", json.loads(conn.execute("SELECT value FROM meta WHERE key = 'fit_thresholds'").fetchone()[0]))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
            self.assertEqual(schema_version(conn), SCHEMA_VERSION)
            self.assertEqual(objects(conn), schema_before)                     # data only: no table or column added
            conn.close()
            from backend.db.database import connect, ensure_role_attributes
            conn = connect(db)
            self.assertIsNone(ensure_role_attributes(conn))                   # running it again changes nothing
            conn.close()


# ------------------------------------------------------------------------------------------------------- Part B
class SlotOrder(WithDb):
    def test_swap_within_a_line_is_saved_and_round_trips(self):
        c = self.manager(league=True)
        order, pv = self.order(c)
        swapped = list(order)
        swapped[1], swapped[4] = swapped[4], swapped[1]                      # LB <-> RB (both defenders)
        saved = c.put("/api/lineup", json={"formation": "4-3-3", "starter_ids": swapped, "slot_order": True})
        self.assertEqual(saved.status_code, 200, saved.get_json())
        self.assertEqual(saved.get_json()["starter_ids"], swapped)
        self.assertTrue(saved.get_json()["slot_order"])
        loaded = c.get("/api/lineup").get_json()                             # load: same order, same flag
        self.assertEqual((loaded["starter_ids"], loaded["slot_order"]), (swapped, True))
        again, pv2 = self.order(c, starter_ids=loaded["starter_ids"], slot_order=True)
        self.assertEqual(again, swapped)                                     # the pitch shows the chosen spots
        lb = [s for s in pv2["slots"] if s["slot"] == "LB"][0]
        self.assertEqual((lb["player_id"], lb["slot_name"]), (swapped[1], "Left back"))

        # stored in the existing column, as {"slots": [...]}; the engine plays everyone where he was put
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        uid = c.get("/api/auth/me").get_json()["user"]["id"]
        stored = conn.execute("SELECT starter_ids FROM lineups WHERE user_id = ?", (uid,)).fetchone()[0]
        self.assertEqual(json.loads(stored), {"slots": swapped})
        from backend.services.league_service import LeagueService
        member = conn.execute("SELECT * FROM league_members WHERE user_id = ?", (uid,)).fetchone()
        team, _ = LeagueService(conn).engine_side(member, 1)
        slot_of = {p["id"]: p["slot"] for p in team["starters"]}
        self.assertEqual([slot_of[i] for i in swapped], [s["slot"] for s in F.slots("4-3-3")])
        conn.close()

    def test_swap_across_lines_is_refused_and_the_old_lineup_kept(self):
        c = self.manager()
        order, _ = self.order(c)
        c.put("/api/lineup", json={"formation": "4-3-3", "starter_ids": order, "slot_order": True})
        before = c.get("/api/lineup").get_json()
        broken = list(order)
        broken[1], broken[5] = broken[5], broken[1]                          # a midfielder into the LB spot
        r = c.put("/api/lineup", json={"formation": "4-3-3", "starter_ids": broken, "slot_order": True})
        self.assertEqual(r.status_code, 400)
        self.assertIn("is a midfielder and cannot take the LB spot", r.get_json()["error"])
        after = c.get("/api/lineup").get_json()
        self.assertEqual((after["starter_ids"], after["slot_order"]), (before["starter_ids"], before["slot_order"]))
        self.assertEqual(c.post("/api/tactics/preview", json={"formation": "4-3-3", "tactics": {}, "starter_ids": broken,
                                                               "slot_order": True}).status_code, 400)
        # validate_lineup still decides the counts first
        r = c.put("/api/lineup", json={"formation": "4-3-3", "starter_ids": order[:10], "slot_order": True})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Pick exactly 11", r.get_json()["error"])

    def test_plain_list_keeps_the_automatic_placement(self):
        c = self.manager()
        order, _ = self.order(c)
        mixed = list(reversed(order))                                        # any order: a plain list has no slots
        r = c.put("/api/lineup", json={"formation": "4-3-3", "starter_ids": mixed})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()["slot_order"])
        placed, _ = self.order(c, starter_ids=mixed)
        self.assertEqual(placed, order)                                      # the server places them as before
        uid = c.get("/api/auth/me").get_json()["user"]["id"]
        conn = sqlite3.connect(self.db)
        self.assertEqual(json.loads(conn.execute("SELECT starter_ids FROM lineups WHERE user_id = ?", (uid,)).fetchone()[0]),
                         mixed)                                              # stored as before: a JSON list
        conn.close()
        auto = c.put("/api/lineup", json={"formation": "4-3-3", "starter_ids": None, "slot_order": True}).get_json()
        self.assertFalse(auto["slot_order"])                                 # the automatic XI has no slot order


if __name__ == "__main__":
    unittest.main()
