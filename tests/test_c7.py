"""v6-C7: start screen, messages in three groups, season analysis, the email adapter and opt-in, schema 9, app shell."""
import itertools
import json
import logging
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import config
from backend.services import messages as msg

FRONT = Path(__file__).resolve().parents[1] / "frontend"


class WithApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "c7.db"
        seed_database(config.PLAYERS_CSV, cls.db)
        cls.app = create_app(db_path=cls.db, auto_seed=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    _n = itertools.count(1)

    def client(self, squad=False, league=False):
        from backend.services.squad_service import SQUAD_RULES
        c = self.app.test_client()
        name = f"c7user{next(self._n)}"
        r = c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
        self.assertIn(r.status_code, (200, 201))
        c.user_id = r.get_json()["user"]["id"]
        if squad or league:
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

    def sql(self, query, *args):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(query, args).fetchall()
        finally:
            conn.close()

    def play_season(self, c):
        while True:
            nf = c.get("/api/league").get_json().get("next_fixture")
            if not nf:
                return
            self.assertEqual(c.post(f"/api/fixtures/{nf['id']}/play", json={}).status_code, 200)


# ------------------------------------------------------------------------------------------------- Part 1
class StartScreen(WithApp):
    def test_logged_out_request_shows_the_start_page(self):
        c = self.app.test_client()
        for path in ("/", "/index.html"):
            r = c.get(path)
            html = r.get_data(as_text=True)
            self.assertEqual(r.status_code, 200)
            self.assertIn('data-page="start"', html)
            self.assertIn('href="login.html#register"', html)          # Sign up
            self.assertIn('href="login.html#login"', html)             # Log in
            self.assertIn("Build a squad", html)
            self.assertIn("no-store", r.headers["Cache-Control"])     # one address, two pages: never cached

    def test_a_cookie_for_a_missing_account_gets_the_start_page(self):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["user_id"] = 987654
        self.assertIn('data-page="start"', c.get("/").get_data(as_text=True))


# ------------------------------------------------------------------------------------------------- Part 2
class Messages(WithApp):
    def seed_messages(self, c):
        conn = sqlite3.connect(self.db)
        rows = [("result", "You won 2-0 against A (matchday 1).", "simulation.html?fixture=1"),
                ("result", "You lost 0-1 against B (matchday 2).", "simulation.html?fixture=2"),
                ("live", "Your live match against C is paused at 60' (0-0) and waits for your decision.",
                 "live.html?fixture=3&minute=60"),
                ("season", "Season over! A are champions. You finished 3rd.", "league.html"),
                ("championship", "Cup is over: B are champions. You finished 2nd.", "championships.html?id=9")]
        conn.executemany("INSERT INTO notifications(user_id, kind, text, link) VALUES (?, ?, ?, ?)",
                         [(c.user_id, *r) for r in rows])
        conn.commit()
        conn.close()

    def test_each_group_filters_correctly(self):
        c = self.client()
        self.seed_messages(c)                                       # plus the welcome message from sign-up
        kinds = {g: {m["kind"] for m in c.get(f"/api/messages?group={g}").get_json()["messages"]}
                 for g in ("matches", "live", "news")}
        self.assertEqual(kinds, {"matches": {"result"}, "live": {"live"}, "news": {"season", "championship", "welcome"}})
        everything = c.get("/api/messages").get_json()
        self.assertEqual(len(everything["messages"]), 6)
        self.assertEqual({m["id"]: m["group"] for m in everything["messages"]},
                         {m["id"]: msg.group_of(m["kind"]) for m in everything["messages"]})
        links = {m["kind"]: m["link"] for m in everything["messages"]}
        self.assertTrue(links["result"].startswith("simulation.html?fixture="))      # a match report
        self.assertTrue(links["live"].startswith("live.html?fixture="))              # the live pause
        self.assertEqual(links["season"], "league.html")                            # the league page
        self.assertEqual(c.get("/api/messages?group=other").status_code, 400)

    def test_unread_count_drops_after_opening_one(self):
        c = self.client()
        self.seed_messages(c)
        before = {g["id"]: g for g in c.get("/api/messages").get_json()["groups"]}
        self.assertEqual({k: v["unread"] for k, v in before.items()}, {"matches": 2, "live": 1, "news": 3})
        self.assertEqual(c.get("/api/auth/me").get_json()["unread"], 6)
        first = c.get("/api/messages?group=matches").get_json()["messages"][0]
        r = c.post(f"/api/messages/{first['id']}/read", json={})
        self.assertEqual(r.status_code, 200)
        after = {g["id"]: g["unread"] for g in r.get_json()["groups"]}
        self.assertEqual(after, {"matches": 1, "live": 1, "news": 3})
        self.assertEqual(c.get("/api/auth/me").get_json()["unread"], 5)
        again = c.get("/api/messages?group=matches").get_json()["messages"]
        self.assertTrue(next(m for m in again if m["id"] == first["id"])["is_read"])
        other = self.client()                                       # someone else's message cannot be opened
        self.assertEqual(other.post(f"/api/messages/{again[1]['id']}/read", json={}).status_code, 404)
        r = c.post("/api/messages/read", json={"group": "news"})
        self.assertEqual({g["id"]: g["unread"] for g in r.get_json()["groups"]}, {"matches": 1, "live": 1, "news": 0})

    def test_a_live_pause_is_a_live_message_until_answered(self):
        c = self.client(league=True)
        nf = c.get("/api/league").get_json()["next_fixture"]
        state = c.post(f"/api/fixtures/{nf['id']}/live/start", json={}).get_json()
        self.assertEqual(state["status"], "paused")
        live = c.get("/api/messages?group=live").get_json()
        self.assertEqual(len(live["messages"]), 1)
        first = live["messages"][0]
        self.assertEqual(first["link"], f"live.html?fixture={nf['id']}&minute={state['pause']['minute']}")
        self.assertFalse(first["is_read"])
        c.get(f"/api/fixtures/{nf['id']}/live")                    # a refresh does not add a second one
        self.assertEqual(len(c.get("/api/messages?group=live").get_json()["messages"]), 1)
        while state["status"] == "paused":                          # answer every pause with "keep as is"
            state = c.post(f"/api/fixtures/{nf['id']}/live/decide",
                           json={"option_id": "keep", "minute": state["pause"]["minute"]}).get_json()
            live = c.get("/api/messages?group=live").get_json()
            unread = [m for m in live["messages"] if not m["is_read"]]
            self.assertEqual(len(unread), 1 if state["status"] == "paused" else 0)
        self.assertEqual(state["status"], "finished")
        self.assertEqual(live["messages"], [])          # v6-C8b Part 0: a finished match's pauses leave the Live group
        matches = c.get("/api/messages?group=matches").get_json()["messages"]
        self.assertTrue(matches[0]["link"].endswith(f"fixture={nf['id']}"))      # the result is a Matches message


# ------------------------------------------------------------------------------------------------- Part 3
class Analysis(WithApp):
    def test_no_season_yet(self):
        c = self.client()
        empty = c.get("/api/analysis/season").get_json()
        self.assertEqual((empty["seasons"], empty["season"], empty["matches"]), ([], None, []))
        c2 = self.client(league=True)
        started = c2.get("/api/analysis/season").get_json()
        self.assertIsNotNone(started["season"])
        self.assertEqual(started["matches"], [])                   # joined and started, nothing played yet

    def test_running_table_matches_the_standings_for_a_finished_season(self):
        from backend.services.league_service import LeagueService
        from backend.standings_engine import rank
        c = self.client(squad=True)
        c.put("/api/lineup", json={"formation": "4-3-3", "tactics": {"defensive_line": "high", "pressing": "high"}})
        c.post("/api/league/join", json={})
        c.post("/api/league/start", json={})
        self.play_season(c)
        view = c.get("/api/analysis/season").get_json()
        self.assertEqual(view["season"]["status"], "finished")
        matches = view["matches"]
        self.assertEqual([m["matchday"] for m in matches], list(range(1, view["season"]["matchdays"] + 1)))
        last, standing = matches[-1], view["standing"]
        self.assertEqual((last["position_after"], last["points_after"], last["goals_for_total"], last["goals_against_total"]),
                         (standing["position"], standing["pts"], standing["gf"], standing["ga"]))
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        svc = LeagueService(conn)
        table = svc.standings(view["season"]["id"])
        mine = next(r for r in table if r["user_id"] == c.user_id)
        self.assertEqual((mine["position"], mine["pts"], mine["w"], mine["d"], mine["l"]),
                         (standing["position"], standing["pts"], standing["w"], standing["d"], standing["l"]))
        # every matchday: the same ranking as the league table, run on the matches played up to that day
        teams = [{"id": m["id"], "member_id": m["id"], "name": m["display_name"]} for m in svc.members(view["season"]["id"])]
        played = conn.execute("SELECT * FROM fixtures WHERE league_id = ? AND status = 'played'", (view["season"]["id"],)).fetchall()
        me = conn.execute("SELECT id FROM league_members WHERE league_id = ? AND user_id = ?",
                          (view["season"]["id"], c.user_id)).fetchone()[0]
        points = 0
        for m in matches:
            upto = [(f["home_member_id"], f["away_member_id"], f["home_score"], f["away_score"]) for f in played if f["matchday"] <= m["matchday"]]
            row = next(r for r in rank(teams, upto, svc.rules_for(view["season"]["id"])) if r["member_id"] == me)
            self.assertEqual((m["position_after"], m["points_after"]), (row["position"], row["pts"]))
            points += {"W": 3, "D": 1, "L": 0}[m["outcome"]]
            self.assertEqual(m["points_after"], points)             # running totals
        conn.close()
        self.assertIn("high line", matches[0]["tactics"])          # from the decision log (tactics at kickoff)
        self.assertEqual(matches[0]["formation"], "4-3-3")
        self.assertEqual(c.get(f"/api/analysis/season?league_id={view['season']['id']}").get_json()["matches"], matches)
        self.assertEqual(self.client().get(f"/api/analysis/season?league_id={view['season']['id']}").status_code, 404)


# ------------------------------------------------------------------------------------------------- Part 4


# ------------------------------------------------------------------------------------------------- schema 9


# ------------------------------------------------------------------------------------------------- app shell
class AppShell(unittest.TestCase):
    def pages(self):
        return sorted(FRONT.glob("*.html"))

    def test_one_spacing_scale_in_the_stylesheets(self):
        css = {n: (FRONT / "css" / n).read_text(encoding="utf-8") for n in ("style.css", "simulation.css", "manager.css")}
        for step, px in zip(range(1, 7), (4, 8, 12, 16, 24, 32)):
            self.assertIn(f"--space-{step}: {px}px;", css["style.css"])
        decl = re.compile(r"(?<![\w-])(?:padding|margin|gap|row-gap|column-gap)(?:-[a-z-]+)?\s*:\s*([^;}]+)")
        for name, text in css.items():
            for value in decl.findall(text):
                for token in value.split():
                    with self.subTest(sheet=name, value=value):
                        self.assertRegex(token, r"^(0|auto|var\(--space-[1-6]\)|calc\(-1 \* var\(--space-[1-6]\)\)|!important)$")
        for page in self.pages():
            for style in re.findall(r'style="([^"]*)"', page.read_text(encoding="utf-8")):
                for value in decl.findall(style):
                    for token in value.split():
                        self.assertRegex(token, r"^(0|auto|var\(--space-[1-6]\))$", f"{page.name}: {style}")

    def test_focus_ring_and_reduced_motion(self):
        style = (FRONT / "css" / "style.css").read_text(encoding="utf-8")
        self.assertRegex(style, r":focus-visible\{\s*outline:2px solid var\(--brand\) !important;")
        reduced = style[style.index("@media (prefers-reduced-motion: reduce)"):]
        self.assertIn("scroll-behavior:auto", reduced)
        self.assertIn(".mg-toast{ transition:none !important; }", reduced)
        for script in sorted((FRONT / "js").glob("*.js")):              # a script asking for "smooth" would override it
            for call in re.findall(r'behavior:\s*[^,}]*"smooth"[^,}]*', script.read_text(encoding="utf-8")):
                self.assertIn("REDUCED", call, script.name)
        for brand in ("--bg: #2b4158;", "--brand: #f9c23c;", "--brand-ink: #111;", "--card: #fff;",
                      "--nav-gradient: linear-gradient(90deg, #0f1012 0%, #3a3f46 100%);",
                      "--shadow: 0 6px 18px rgba(0, 0, 0, 0.12);"):
            self.assertIn(brand, style)                              # the brand tokens are unchanged


if __name__ == "__main__":
    unittest.main()
