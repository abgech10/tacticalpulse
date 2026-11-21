"""v6-C7d. Step 1: the "Change a player" substitution limit (the C7b bug). Steps 2 and 3 have their own test files."""
import unittest
from unittest import mock

from backend import coaching as C
from backend import engine as E
from tests.test_c7 import WithApp
from tests.test_tactics import bench, player, xi


def paused(seed=7, home_bench=None):
    home = {"name": "H", "formation": "4-3-3", "starters": xi(), "bench": bench() if home_bench is None else home_bench}
    away = {"name": "A", "formation": "4-3-3", "starters": xi(), "bench": bench()}
    m = E.build_match(home, away, "balanced", seed=seed)
    pause = C.next_pause(m, "home", [])
    assert pause is not None
    return m, pause


class SubstitutionLimit(unittest.TestCase):
    def test_open_at_0_2_and_4_closed_at_5_with_the_reason_and_a_sixth_refused(self):
        m, p = paused(home_bench=bench() + [player("B4", "Defender", "CB"), player("B5", "Midfielder", "CM")])
        pairs = [("CB1", "B1"), ("CB2", "B4"), ("M0", "B2"), ("M1", "B5"), ("ST", "B3")]
        seen = {}
        for used, (out, inn) in enumerate(pairs):
            seen[used] = C.change_picker(m, "home")
            m.apply_decision(p["minute"], "home", C.change_option(m, "home", out, inn)["change"])
        for used in (0, 2, 4):
            self.assertEqual((seen[used]["available"], seen[used]["used"], seen[used]["reason"]), (True, used, None))
        closed = C.change_picker(m, "home")
        self.assertEqual((closed["available"], closed["used"], closed["limit"]), (False, 5, 5))
        with self.assertRaisesRegex(ValueError, "^All 5 substitutions are used.$"):
            C.change_option(m, "home", "GK", "B0")                       # the sixth, though the pair itself is legal
        with self.assertRaisesRegex(ValueError, "No substitutions left"):    # and the engine refuses it too
            m.apply_decision(p["minute"], "home", {"substitution": {"out": "GK", "in": "B0"}})
        self.assertEqual(m.home.substitution_count, 5)

    def test_an_empty_bench_below_five_no_longer_closes_the_option(self):
        """The old build also closed it when the bench was used up (here at 2 of 5): only the limit closes it now."""
        m, p = paused(home_bench=[player("B1", "Defender", "CB"), player("B2", "Midfielder", "CM")])
        for out, inn in (("CB1", "B1"), ("M0", "B2")):
            m.apply_decision(p["minute"], "home", C.change_option(m, "home", out, inn)["change"])
        picker = C.change_picker(m, "home")
        self.assertEqual((picker["available"], picker["used"], picker["reason"]), (True, 2, None))
        self.assertEqual([(o["name"], o["available"], o["status"]) for o in picker["on"]],
                         [("CB1", False, "already used"), ("M0", False, "already used")])
        with self.assertRaisesRegex(ValueError, "^CB1 has already been taken off and cannot come back on.$"):
            C.change_option(m, "home", "LB", "CB1")                     # the pair is refused, with its reason

    def test_no_player_of_the_line_below_five_keeps_the_option_open(self):
        m, p = paused(home_bench=[player("B0", "Goalkeeper", "GK"), player("B9", "Goalkeeper", "GK")])
        m.send_off(next(x for x in m.home.starters if x.name == "GK"), p["minute"])
        picker = C.change_picker(m, "home")                              # only keepers on the bench, no keeper on
        self.assertEqual((picker["available"], picker["used"]), (True, 0))


class SubstitutionLimitLive(WithApp):
    def test_the_pause_offers_the_option_at_0_2_and_4_and_closes_it_at_5(self):
        from backend.services.live_service import LiveService
        c = self.client(league=True)
        fid = c.get("/api/league").get_json()["next_fixture"]["id"]
        s = c.post(f"/api/fixtures/{fid}/live/start", json={}).get_json()
        self.assertEqual(s["status"], "paused")
        real = LiveService._rebuild
        for used in (0, 2, 4, 5):
            def forced(svc, row, used=used):              # the engine state after `used` substitutions
                match_, pause, decisions = real(svc, row)
                C.team_of(match_, row["side"]).substitution_count = used
                return match_, pause, decisions
            with mock.patch.object(LiveService, "_rebuild", forced):
                ch = c.get(f"/api/fixtures/{fid}/live").get_json()["pause"]["change"]
                self.assertEqual((ch["available"], ch["used"]), (used < 5, used))
                if used == 5:
                    self.assertEqual(ch["reason"], "All 5 substitutions are used.")
                    o = next(x for x in ch["off"] if x["role"] == "Goalkeeper")
                    r = c.post(f"/api/fixtures/{fid}/live/decide", json={
                        "option_id": "change", "minute": s["pause"]["minute"], "change": {"out": o["name"], "in": o["name"]}})
                    self.assertEqual((r.status_code, r.get_json()["error"]), (400, "All 5 substitutions are used."))
        self.assertEqual(c.get(f"/api/fixtures/{fid}/live").get_json()["decisions"], [])


if __name__ == "__main__":
    unittest.main()
