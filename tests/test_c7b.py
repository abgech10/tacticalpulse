"""v6-C7b: the shortlist note on the row (Part A) and the coach's own substitution, "Change a player" (Part B)."""
import json
import threading
import unittest
from unittest import mock

from backend import coaching as C
from backend import engine as E
from tests import test_recruitment as recruitment_base
from tests.test_c7 import WithApp
from tests.test_live import match
from tests.test_recruitment_6b import Db as RecruitmentDb
from tests.test_tactics import bench, player, xi


def setUpModule():
    recruitment_base.setUpModule()           # the full-size synthetic recruitment fixture, as in the 6B tests


def tearDownModule():
    recruitment_base.tearDownModule()


# ------------------------------------------------------------------------------------------------- Part A
class ShortlistNote(RecruitmentDb):
    def test_the_row_and_the_card_share_one_note(self):
        c = self.fresh("c7bnote")
        pid = self.scored_player("Defender", 4.0)
        self.assertEqual(c.post("/api/recruitment/shortlist", json={"player_id": pid, "note": "first look"}).status_code, 201)
        # the row's Save sends exactly this request; the row then shows the note as stored
        r = c.put(f"/api/recruitment/shortlist/{pid}", json={"note": "  strong in the air  "})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(next(i for i in r.get_json()["items"] if i["player_id"] == pid)["note"], "strong in the air")
        self.assertEqual(self.get(c, f"/api/recruitment/players/{pid}")["shortlist"]["note"], "strong in the air")  # the card
        # saved from the card ("Save note", the same route), read back by the row
        self.assertEqual(c.put(f"/api/recruitment/shortlist/{pid}", json={"note": "line one\nline two"}).status_code, 200)
        items = self.get(c, "/api/recruitment/shortlist")["items"]
        self.assertEqual(next(i for i in items if i["player_id"] == pid)["note"], "line one\nline two")
        self.assertEqual(self.get(c, f"/api/recruitment/players/{pid}")["shortlist"]["note"], "line one\nline two")

    def test_a_note_over_200_characters_is_refused(self):
        c = self.fresh("c7blong")
        pid = self.scored_player("Midfielder", 4.0)
        c.post("/api/recruitment/shortlist", json={"player_id": pid})
        self.assertEqual(c.put(f"/api/recruitment/shortlist/{pid}", json={"note": "x" * 200}).status_code, 200)
        r = c.put(f"/api/recruitment/shortlist/{pid}", json={"note": "y" * 201})
        self.assertEqual(r.status_code, 400)
        self.assertIn("200 characters", r.get_json()["error"])
        self.assertEqual(self.get(c, f"/api/recruitment/players/{pid}")["shortlist"]["note"], "x" * 200)   # unchanged


# ------------------------------------------------------------------------------------------------- Part B, engine level
def paused(seed=7, extra_bench=()):
    """A match stopped at its first pause; the home side has the test bench (B0 GK, B1 D, B2 M, B3 A) plus extras."""
    home = {"name": "H", "formation": "4-3-3", "starters": xi(), "bench": bench() + list(extra_bench)}
    away = {"name": "A", "formation": "4-3-3", "starters": xi(), "bench": bench()}
    m = E.build_match(home, away, "balanced", seed=seed)
    pause = C.next_pause(m, "home", [])
    assert pause is not None
    return m, pause


def change(m, out, inn):
    return C.change_option(m, "home", out, inn)


class ChangeRules(unittest.TestCase):
    def test_same_line_only(self):
        m, _ = paused()
        for out, inn in (("CB1", "B1"), ("M0", "B2"), ("ST", "B3"), ("GK", "B0")):
            opt = change(m, out, inn)
            self.assertEqual(opt["id"], "change")
            self.assertEqual(opt["change"], {"substitution": {"out": out, "in": inn}})
            self.assertEqual(opt["label"], f"Change: {inn} on for {out}")
        with self.assertRaisesRegex(ValueError, r"^Same line only: CB1 is a defender, so bring on a defender\. "
                                                r"B2 is a midfielder\.$"):
            change(m, "CB1", "B2")                                        # a defender for a midfielder
        for out, inn in (("GK", "B1"), ("CB1", "B0")):
            with self.assertRaisesRegex(ValueError, "A goalkeeper can only be swapped for a goalkeeper"):
                change(m, out, inn)

    def test_the_preview_shows_the_rating_change_and_the_line(self):
        m, _ = paused(extra_bench=[player("B4", "Defender", "CB", rating=7.6)])
        opt = change(m, "LB", "B4")
        self.assertEqual(opt["preview"], "Defender: 70 -> 76 rating (+6); B4 plays in defence, at left back.")
        self.assertEqual(change(m, "GK", "B0")["preview"], "Goalkeeper: 70 -> 70 rating (+0); B0 plays in goal.")

    def test_a_player_already_off_cannot_go_off_or_come_back(self):
        m, p = paused()
        m.apply_decision(p["minute"], "home", change(m, "CB1", "B1")["change"])     # applied by the engine's substitute()
        self.assertEqual(m.home.substitution_count, 1)
        with self.assertRaisesRegex(ValueError, "^CB1 has already been taken off.$"):
            change(m, "CB1", "B2")
        with self.assertRaisesRegex(ValueError, "^CB1 has already been taken off and cannot come back on.$"):
            change(m, "LB", "CB1")
        with self.assertRaisesRegex(ValueError, "^B1 is already on the pitch.$"):
            change(m, "LB", "B1")
        with self.assertRaisesRegex(ValueError, "^B2 is on the bench, not on the pitch.$"):
            change(m, "B2", "B3")
        picker = C.change_picker(m, "home")
        self.assertNotIn("CB1", [o["name"] for o in picker["off"]])
        self.assertIn({"name": "CB1", "available": False, "status": "already used"},
                      [{k: o[k] for k in ("name", "available", "status")} for o in picker["on"]])

    def test_an_injured_player_is_refused(self):
        m, p = paused()
        rb = next(x for x in m.home.starters if x.name == "RB")
        m._injure(p["minute"], rb, m.home)              # the engine's own injury: B1 comes on, RB goes to the bench injured
        self.assertTrue(rb.injured)
        with self.assertRaisesRegex(ValueError, "^RB is injured and cannot come on.$"):
            change(m, "LB", "RB")
        with self.assertRaisesRegex(ValueError, "^RB is injured and already off the pitch.$"):
            change(m, "RB", "B1")
        self.assertEqual(next(o for o in C.change_picker(m, "home")["on"] if o["name"] == "RB")["status"], "injured")

    def test_a_sent_off_player_can_never_be_taken_off_or_brought_on(self):
        m, p = paused()
        m.send_off(next(x for x in m.home.starters if x.name == "M0"), p["minute"])
        for out, inn in (("M0", "B2"), ("M1", "M0")):
            with self.assertRaisesRegex(ValueError, "^M0 was sent off: a sent-off player can never be taken off or brought on.$"):
                change(m, out, inn)
        picker = C.change_picker(m, "home")
        self.assertNotIn("M0", [o["name"] for o in picker["off"] + picker["on"]])

    def test_five_substitutions_then_the_option_is_greyed_out_and_a_sixth_is_refused(self):
        m, p = paused(extra_bench=[player("B4", "Defender", "CB"), player("B5", "Midfielder", "CM")])
        pairs = [("CB1", "B1"), ("CB2", "B4"), ("M0", "B2"), ("M1", "B5"), ("ST", "B3")]
        for i, (out, inn) in enumerate(pairs):
            picker = C.change_picker(m, "home")
            self.assertEqual((picker["available"], picker["used"]), (True, i))
            m.apply_decision(p["minute"], "home", change(m, out, inn)["change"])
        picker = C.change_picker(m, "home")
        self.assertEqual((picker["available"], picker["reason"], picker["used"], picker["limit"]),
                         (False, "All 5 substitutions are used.", 5, 5))
        with self.assertRaisesRegex(ValueError, "^All 5 substitutions are used.$"):
            change(m, "GK", "B0")                                         # a legal pair otherwise
        with self.assertRaisesRegex(ValueError, "No substitutions left"):    # and the engine refuses a sixth too
            m.apply_decision(p["minute"], "home", {"substitution": {"out": "GK", "in": "B0"}})
        self.assertEqual(m.home.substitution_count, 5)

    def test_the_change_is_judged_like_any_other_option(self):
        m, _ = paused()
        opt = change(m, "CB1", "B1")
        twin = dict(opt, id="twin", label="Same change, another id")       # an option with the very same change
        options = C.options_for(m, "home") + [opt, twin]
        evaluation = C.evaluate(m, "home", options, runs=30)
        mine, other = evaluation["options"]["change"], evaluation["options"]["twin"]
        self.assertEqual((mine["value"], mine["win"]), (other["value"], other["win"]))   # replayed exactly like the others
        v, w = C.verdict(evaluation, "change"), C.verdict(evaluation, "twin")
        self.assertEqual((v["call"], v["momentum"], v["gap"]), (w["call"], w["momentum"], w["gap"]))
        self.assertIn(v["call"], ("good", "fair", "poor"))
        self.assertIn(v["momentum"], (E.MOMENTUM_STRENGTH, 0.0, -E.MOMENTUM_STRENGTH))
        self.assertTrue(v["reason"].startswith("Change: B1 on for CB1 won "))

    def test_same_seed_and_decisions_give_the_same_match(self):
        home = {"name": "H", "formation": "4-3-3", "starters": xi(), "bench": bench()}
        away = {"name": "A", "formation": "4-3-3", "starters": xi(), "bench": bench()}
        decisions = [{"minute": 60, "side": "home", "change": {"substitution": {"out": "M0", "in": "B2"}, "momentum": 0.05}}]
        first = E.simulate_match(home, away, "balanced", seed=21, decisions=decisions)
        self.assertEqual(first, E.simulate_match(home, away, "balanced", seed=21, decisions=decisions))
        self.assertTrue(any(e.get("decision") and e.get("player_in") == "B2" for e in first["events"]))

    def test_the_tactics_impact_line(self):
        m, p = paused()
        opt = change(m, "M0", "B2")
        decision = {"minute": p["minute"], "side": "home", "option_id": "change", "change": opt["change"],
                    "players": opt["players"]}
        m.apply_decision(p["minute"], "home", opt["change"])
        m.run_until(90)
        lines = C.change_impact(m, "home", [decision, {"minute": 75, "side": "home", "option_id": "keep", "change": {}}])
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["tag"], "coach_change")
        self.assertTrue(lines[0]["text"].startswith(f"Coach's change, {p['minute']}': B2 on for M0 (midfielder, rating 70 -> 70). "
                                                    "From then on: "))
        self.assertIn(f"B2 played {90 - p['minute']} minutes", lines[0]["text"])


# ------------------------------------------------------------------------------------------------- Part B, live API
class LiveChange(WithApp):
    def live(self):
        c = self.client(league=True)
        fid = c.get("/api/league").get_json()["next_fixture"]["id"]
        s = c.post(f"/api/fixtures/{fid}/live/start", json={}).get_json()
        self.assertEqual(s["status"], "paused")
        return c, fid, s

    # The live match's seed is random (as in the game), and the engine's own injuries and substitutions can use bench
    # players before the first pause, so the pairs are taken from what the picker offers at that pause.
    def pick(self, s, test, prefer=("Defender", "Midfielder")):
        ch = s["pause"]["change"]
        pairs = [(o, p) for o in ch["off"] for p in ch["on"] if p["available"] and test(o, p)]
        self.assertTrue(pairs, "no such pair at this pause")
        o, p = min(pairs, key=lambda x: (x[0]["role"] != prefer[0], x[1]["role"] != prefer[1]))
        return {"out": o["name"], "in": p["name"]}

    def same_line(self, s):                            # a defender for a defender whenever the bench has one
        return self.pick(s, lambda o, p: o["role"] == p["role"], ("Defender", "Defender"))

    def other_line(self, s):                           # e.g. a defender for a midfielder
        return self.pick(s, lambda o, p: o["role"] != p["role"] and "Goalkeeper" not in (o["role"], p["role"]))

    def keeper_for_outfielder(self, s):
        return self.pick(s, lambda o, p: o["role"] == "Goalkeeper" and p["role"] != "Goalkeeper", ("Goalkeeper", "Defender"))

    @staticmethod
    def decide(c, fid, s, body):
        return c.post(f"/api/fixtures/{fid}/live/decide", json={"minute": s["pause"]["minute"], **body})

    def log_rows(self, fid):
        return self.sql("SELECT minute, option_chosen, options_offered, followed_assistant, evaluation, momentum "
                        "FROM tactical_decisions WHERE fixture_id = ? AND phase = 'live' ORDER BY minute", fid)

    def test_the_pause_offers_change_a_player(self):
        c, fid, s = self.live()
        ch = s["pause"]["change"]
        self.assertTrue(ch["available"])
        self.assertIsNone(ch["reason"])
        self.assertEqual(ch["limit"], 5)
        self.assertTrue(1 <= len(ch["off"]) <= 11)
        for p in ch["off"]:
            self.assertIn(p["role"], ("Goalkeeper", "Defender", "Midfielder", "Attacker"))
            self.assertTrue(p["slot_name"])
        self.assertTrue(all(p["status"] == "bench" for p in ch["on"] if p["available"]))
        ids = [o["id"] for o in s["pause"]["options"]]
        self.assertEqual(ids[0], "keep")
        self.assertNotIn("change", ids)                                  # the assistant's options are unchanged
        for o in s["pause"]["options"]:
            if o["id"] == "sub":
                self.assertTrue(o["label"].startswith("Fresh legs: "))   # the automatic option stays as it was

    def test_a_defender_for_a_defender_is_judged_stored_and_applied(self):
        c, fid, s = self.live()
        pair = self.same_line(s)
        r = self.decide(c, fid, s, {"option_id": "change", "change": pair})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        v = body["verdict"]
        self.assertIn(v["call"], ("good", "fair", "poor"))
        self.assertEqual(v["label"], f"Change: {pair['in']} on for {pair['out']}")
        self.assertEqual(v["change"]["substitution"], pair)
        self.assertEqual((v["players"]["out"]["name"], v["players"]["in"]["name"]), (pair["out"], pair["in"]))
        self.assertTrue(v["message"] and v["reason"].startswith(v["label"]))
        rows = self.log_rows(fid)
        self.assertEqual(len(rows), 1)
        minute, chosen, offered, followed, evaluation, momentum = rows[0]
        self.assertEqual((minute, chosen, followed), (s["pause"]["minute"], "change", 0))
        self.assertIn({"id": "change", "label": v["label"], "change": {"substitution": pair}}, json.loads(offered))
        again = C.verdict(json.loads(evaluation), "change")             # the evaluator's verdict, as for every option
        self.assertEqual((again["call"], again["momentum"], again["reason"]), (v["call"], v["momentum"], v["reason"]))
        self.assertEqual(momentum, v["momentum"])
        subs = [e for e in body["events"] if e["type"] == "SUBSTITUTION" and e.get("decision")]
        self.assertEqual([(e["minute"], e["player_out"], e["player_in"]) for e in subs],
                         [(s["pause"]["minute"], pair["out"], pair["in"])])
        if body["status"] == "paused":                                   # the next pause knows he is off
            ch = body["pause"]["change"]
            self.assertNotIn(pair["out"], [p["name"] for p in ch["off"]])
            self.assertEqual(next(p for p in ch["on"] if p["name"] == pair["out"])["status"], "already used")
            self.assertGreaterEqual(ch["used"], s["pause"]["change"]["used"] + 1)   # the engine may add its own
            r = c.post(f"/api/fixtures/{fid}/live/decide", json={"minute": body["pause"]["minute"], "option_id": "change",
                                                                    "change": {"out": pair["out"], "in": pair["in"]}})
            self.assertEqual(r.status_code, 400)
            self.assertEqual(r.get_json()["error"], f"{pair['out']} has already been taken off.")

    def test_a_defender_for_a_midfielder_is_refused_and_nothing_changes(self):
        c, fid, s = self.live()
        refused = (({"option_id": "change", "change": self.other_line(s)}, "Same line only: "),
                   ({"option_id": "change", "change": self.keeper_for_outfielder(s)},
                    "A goalkeeper can only be swapped for a goalkeeper."),
                   ({"option_id": "change"}, "Choose a player to take off and a player to bring on"),
                   ({"option_id": "change", "change": {"out": "Nobody Here", "in": "Nor Here"}}, "Nobody Here is not in your team."))
        for body, message in refused:
            r = self.decide(c, fid, s, body)
            self.assertEqual(r.status_code, 400, body)
            self.assertTrue(r.get_json()["error"].startswith(message), r.get_json()["error"])
        after = c.get(f"/api/fixtures/{fid}/live").get_json()
        self.assertEqual((after["status"], after["pause"]["minute"], after["decisions"]), ("paused", s["pause"]["minute"], []))
        self.assertEqual(after["events"], s["events"])
        self.assertEqual(self.log_rows(fid), [])

    def test_a_second_press_returns_the_stored_verdict_and_writes_one_row(self):
        c, fid, s = self.live()
        pair = self.same_line(s)
        first = self.decide(c, fid, s, {"option_id": "change", "change": pair})
        second = self.decide(c, fid, s, {"option_id": "change", "change": dict(pair)})
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(second.get_json()["verdict"], first.get_json()["verdict"])
        other = {"out": pair["out"], "in": pair["out"]}                  # another pair for the same pause
        self.assertEqual(self.decide(c, fid, s, {"option_id": "change", "change": other}).status_code, 409)
        self.assertEqual(self.decide(c, fid, s, {"option_id": "keep"}).status_code, 409)
        self.assertEqual(len(self.log_rows(fid)), 1)
        self.assertEqual(len(c.get(f"/api/fixtures/{fid}/live").get_json()["decisions"]), 1)

    def test_ten_identical_changes_at_once_give_one_row(self):
        """The compare-and-swap path (requests that read the same state before either is saved), not only a late one."""
        c, fid, s = self.live()
        pair = self.same_line(s)
        statuses, verdicts = [], []

        def go():
            tab = self.app.test_client()                  # another tab of the same manager
            tab.set_cookie("session", c.get_cookie("session").value)
            r = tab.post(f"/api/fixtures/{fid}/live/decide",
                         json={"option_id": "change", "minute": s["pause"]["minute"], "change": pair})
            statuses.append(r.status_code)
            verdicts.append(json.dumps((r.get_json() or {}).get("verdict"), sort_keys=True))
        threads = [threading.Thread(target=go) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(statuses, [200] * 10)
        self.assertEqual(len(set(verdicts)), 1)
        self.assertEqual(len(self.log_rows(fid)), 1)

    def test_the_report_lists_the_change(self):
        c, fid, s = self.live()
        pair = self.same_line(s)
        body = self.decide(c, fid, s, {"option_id": "change", "change": pair}).get_json()
        while body["status"] == "paused":
            body = self.decide(c, fid, body, {"option_id": "keep"}).get_json()
        report = body["report"]
        label = f"Change: {pair['in']} on for {pair['out']}"
        self.assertIn(label, [d["label"] for d in report["decisions"]])
        lines = [l for l in report["tactics_impact"][body["side"]] if l["tag"] == "coach_change"]
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0]["text"].startswith(f"Coach's change, {s['pause']['minute']}': {pair['in']} on for {pair['out']}"))
        stored = json.loads(self.sql("SELECT result_json FROM fixtures WHERE id = ?", fid)[0][0])   # what the replay page reads
        self.assertEqual(stored["tactics_impact"][body["side"]], report["tactics_impact"][body["side"]])
        self.assertIn(label, [d["label"] for d in stored["decisions"]])
        season = c.get("/api/analysis/season").get_json()                 # and the Analysis page's live calls
        match_row = next(m for m in season["matches"] if m["fixture_id"] == fid)
        self.assertIn(label, [call["label"] for call in match_row["live"]])

    def test_after_five_substitutions_the_option_is_greyed_out(self):
        from backend.services.live_service import LiveService
        real = LiveService._rebuild

        def five_used(svc, row):                       # the engine state after five changes (the rule itself is tested
            match_, pause, decisions = real(svc, row)  # with five real substitutions in ChangeRules)
            C.team_of(match_, row["side"]).substitution_count = 5
            return match_, pause, decisions

        c, fid, s = self.live()
        with mock.patch.object(LiveService, "_rebuild", five_used):
            st = c.get(f"/api/fixtures/{fid}/live").get_json()
            ch = st["pause"]["change"]
            self.assertEqual((ch["available"], ch["reason"], ch["used"]), (False, "All 5 substitutions are used.", 5))
            r = self.decide(c, fid, st, {"option_id": "change", "change": self.same_line(s)})
            self.assertEqual((r.status_code, r.get_json()["error"]), (400, "All 5 substitutions are used."))
        self.assertEqual(self.log_rows(fid), [])


if __name__ == "__main__":
    unittest.main()
