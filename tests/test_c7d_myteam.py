"""v6-C7d, Step 3 (chunk 7d): My Team as home, the Simulate button, the Simulation page and email sending removed."""
import importlib
import random
import re
import sqlite3
import unittest
from pathlib import Path

from backend import config
from tests.test_c7 import WithApp
from tests.test_data_and_api import WithDatabase

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"
NAV = ["index.html", "squad.html", "league.html", "recruitment.html", "analysis.html", "lifescore.html", "articles.html",
       "message.html", "login.html"]                       # Home ... Messages, then Account (Sign in until signed in)
NAV_LABELS = ["Home", "My Team", "League", "Recruitment", "Analysis", "Live Score", "Articles", "Messages"]


class MyTeamApp(WithApp):
    def team(self, league=False):
        """A made team: complete squad and a saved lineup (and optionally a started league)."""
        c = self.client(squad=True)
        self.assertEqual(c.put("/api/lineup", json={"formation": "4-3-3"}).status_code, 200)
        if league:
            c.post("/api/league/join", json={})
            c.post("/api/league/start", json={})
        return c


# ------------------------------------------------------------------------------------------------- Part 1
class SimulationPageGone(MyTeamApp):
    def test_simulation_html_is_not_found_and_no_page_links_to_it(self):
        c = self.client()
        r = c.get("/simulation.html")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Not found", r.get_data(as_text=True))
        self.assertEqual(c.get("/js/simulation.js").status_code, 404)
        self.assertFalse((FRONT / "simulation.html").exists() or (FRONT / "js" / "simulation.js").exists())
        for path in sorted(FRONT.glob("*.html")) + sorted((FRONT / "js").glob("*.js")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertNotIn("simulation.html", text)
                self.assertNotIn("championships.html", text)
                self.assertNotIn(">Simulation<", text)
                self.assertNotIn("Start Simulation", text)
        self.assertTrue((FRONT / "css" / "simulation.css").exists())    # still used by other pages, classes unchanged
        self.assertIn('href="css/simulation.css"', (FRONT / "squad.html").read_text(encoding="utf-8"))

    def test_match_links_open_the_report_page(self):
        c = self.team(league=True)
        nf = c.get("/api/league").get_json()["next_fixture"]
        c.post(f"/api/fixtures/{nf['id']}/play", json={})
        result = next(m for m in c.get("/api/messages?group=matches").get_json()["messages"] if m["kind"] == "result")
        self.assertEqual(result["link"], f"simulation.html?fixture={nf['id']}")          # the stored form, unchanged
        self.assertEqual(result["href"], f"match.html?fixture={nf['id']}")               # what the pages open
        note = next(n for n in c.get("/api/notifications").get_json() if n["kind"] == "result")
        self.assertEqual(note["href"], f"match.html?fixture={nf['id']}")
        self.assertEqual(c.get("/api/analysis/season").get_json()["matches"][0]["report"], f"match.html?fixture={nf['id']}")
        self.assertEqual(c.get("/match.html").status_code, 200)
        self.assertEqual(c.get(f"/api/fixtures/{nf['id']}").status_code, 200)            # the report's data
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO notifications(user_id, kind, text, link) VALUES (?, 'championship', 'Cup is over.', "
                     "'championships.html?id=3')", (c.user_id,))
        conn.commit()
        conn.close()
        old = next(m for m in c.get("/api/messages?group=news").get_json()["messages"] if m["kind"] == "championship")
        self.assertIsNone(old["href"])                                    # kept, opens nothing (the page is gone)


# ------------------------------------------------------------------------------------------------- Part 2
class HomeRouting(MyTeamApp):
    def landing(self, c, path="/"):
        r = c.get(path)
        self.assertIn("no-store", r.headers["Cache-Control"])
        return (r.status_code, r.headers.get("Location"))

    def test_logged_out_start_page_is_unchanged(self):
        c = self.app.test_client()
        for path in ("/", "/index.html"):
            r = c.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertIn('data-page="start"', r.get_data(as_text=True))

    def test_no_team_goes_to_my_team(self):
        c = self.client()                                                  # nothing bought
        self.assertEqual(self.landing(c), (302, "/squad.html"))
        self.assertEqual(self.landing(c, "/index.html"), (302, "/squad.html"))
        c = self.client(squad=True)                                        # complete squad, no saved lineup
        self.assertEqual(self.landing(c), (302, "/squad.html"))

    def test_a_team_in_a_league_goes_straight_to_the_next_match(self):
        c = self.team(league=True)
        nf = c.get("/api/league").get_json()["next_fixture"]
        self.assertEqual(self.landing(c), (302, f"/live.html?fixture={nf['id']}"))
        c.post(f"/api/fixtures/{nf['id']}/play", json={})                  # played: the next one
        nf2 = c.get("/api/league").get_json()["next_fixture"]
        self.assertEqual(self.landing(c, "/index.html"), (302, f"/live.html?fixture={nf2['id']}"))
        self.assertEqual(c.get("/live.html").status_code, 200)

    def test_a_team_with_no_fixture_due_sees_my_team(self):
        c = self.team()
        self.assertEqual(self.landing(c), (302, "/squad.html"))           # not in a league
        c.post("/api/league/join", json={})
        self.assertEqual(self.landing(c), (302, "/squad.html"))           # league not started: nothing due
        c.post("/api/league/start", json={})
        self.play_season(c)
        self.assertIsNone(c.get("/api/league").get_json()["next_fixture"])
        c.put("/api/lineup", json={"formation": "4-3-3"})                  # (growth may have retired nobody; keep it made)
        self.assertEqual(self.landing(c), (302, "/squad.html"))           # season over: nothing due
        status = c.get("/api/matches/simulate").get_json()
        self.assertIn("start the next season", status["league_note"])


class Simulate(MyTeamApp):
    def test_disabled_with_the_reason_until_the_team_is_made(self):
        reason = "Build your team first: a complete squad and a saved lineup"
        for c in (self.client(), self.client(squad=True)):                 # no squad; complete squad but no lineup
            st = c.get("/api/matches/simulate").get_json()
            self.assertEqual((st["team_made"], st["available"], st["reason"]), (False, False, reason))
            r = c.post("/api/matches/simulate", json={})
            self.assertEqual((r.status_code, r.get_json()["error"]), (409, reason))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM friendlies"), [(0,)])
        html = (FRONT / "squad.html").read_text(encoding="utf-8")
        self.assertRegex(html, r'<button id="simulate-btn"[^>]*disabled')   # the button starts disabled
        self.assertLess(html.index('aria-label="Squad summary"'), html.index('id="simulate-btn"'))  # below the summary

    def test_with_a_fixture_due_it_plays_my_league_match_live(self):
        c = self.team(league=True)
        nf = c.get("/api/league").get_json()["next_fixture"]
        st = c.get("/api/matches/simulate").get_json()
        self.assertEqual((st["available"], st["next"]["kind"], st["next"]["fixture_id"]), (True, "league", nf["id"]))
        r = c.post("/api/matches/simulate", json={})
        self.assertEqual(r.status_code, 200)
        press = r.get_json()
        self.assertEqual((press["kind"], press["fixture_id"], press["link"]), ("league", nf["id"], f"live.html?fixture={nf['id']}"))
        self.assertEqual(press["state"]["status"], "paused")                # the live pauses work as before
        self.assertEqual(self.sql("SELECT seed, user_id FROM live_matches WHERE fixture_id = ?", nf["id"]), [(press["seed"], c.user_id)])
        again = c.post("/api/matches/simulate", json={}).get_json()          # pressing again resumes the same match
        self.assertEqual((again["fixture_id"], again["seed"]), (nf["id"], press["seed"]))
        state = press["state"]
        while state["status"] == "paused":
            state = c.post(f"/api/fixtures/{nf['id']}/live/decide", json={"option_id": "keep",
                                                                        "minute": state["pause"]["minute"]}).get_json()
        self.assertEqual(state["status"], "finished")
        report = c.get(f"/api/fixtures/{nf['id']}").get_json()              # the match report
        self.assertEqual(report["score"], state["report"]["score"])
        self.assertEqual(self.sql("SELECT seed FROM fixtures WHERE id = ?", nf["id"]), [(press["seed"],)])   # stored

    def test_without_a_fixture_it_plays_a_friendly_against_a_bot_of_my_division_with_a_new_seed_each_press(self):
        from backend import divisions as D
        c = self.team()
        st = c.get("/api/matches/simulate").get_json()
        self.assertEqual((st["available"], st["next"]["kind"], st["next"]["division"]), (True, "friendly", "E"))
        presses = [c.post("/api/matches/simulate", json={}).get_json() for _ in range(3)]
        self.assertTrue(all(p["kind"] == "friendly" for p in presses))
        self.assertEqual(len({p["seed"] for p in presses}), 3)               # a fresh seed every press
        conn = sqlite3.connect(self.db)
        ratings = D.club_ratings(conn)
        conn.close()
        for p in presses:
            row = self.sql("SELECT seed, bot_team_id, source, user_id FROM friendlies WHERE id = ?", p["friendly_id"])[0]
            self.assertEqual((row[0], row[2], row[3]), (p["seed"], "simulate", c.user_id))   # the seed is stored with it
            self.assertTrue(D.in_band(ratings[row[1]], "E"))                  # a bot of my own division
            self.assertEqual(c.get(f"/api/friendlies/{p['friendly_id']}").get_json()["seed"], p["seed"])
            self.assertEqual(p["link"], f"match.html?friendly={p['friendly_id']}")

    def test_the_user_chooses_nothing_and_two_clubs_are_refused_with_400(self):
        c = self.team()
        ids = [r[0] for r in self.sql("SELECT id FROM teams ORDER BY id LIMIT 2")]
        for body in ({"home_team_id": ids[0], "away_team_id": ids[1]}, {"home_team_id": ids[0]}, {"seed": 42},
                     {"referee_id": 1}, {"engine": "java"}, {"home_formation": "4-4-2"}, {"bot_team_id": ids[0]}):
            with self.subTest(body=body):
                r = c.post("/api/matches/simulate", json=body)
                self.assertEqual(r.status_code, 400)
                self.assertIn("your own team against a bot", r.get_json()["error"])
        out = self.app.test_client()                                        # signed out: refused as well
        self.assertEqual(out.post("/api/matches/simulate", json={"home_team_id": ids[0], "away_team_id": ids[1]}).status_code, 400)
        self.assertEqual(out.post("/api/matches/simulate", json={}).status_code, 401)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM matches"), [(0,)])  # nothing was played or stored
        self.assertEqual(self.sql("SELECT COUNT(*) FROM friendlies WHERE user_id = ?", c.user_id), [(0,)])


# ------------------------------------------------------------------------------------------------- Part 4
class EmailRemoved(MyTeamApp):
    def test_the_email_endpoint_returns_404_and_email_py_is_gone(self):
        c = self.client()
        self.assertEqual(c.put("/api/account/email", json={"address": "x@example.com", "placed": True}).status_code, 404)
        self.assertEqual(c.get("/api/account/email").status_code, 404)
        self.assertFalse((ROOT / "backend" / "services" / "email.py").exists())
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("backend.services.email")
        for path in [ROOT / "README.md", ROOT / "run.py", ROOT / "requirements.txt", ROOT / "backend" / "config.py",
                     ROOT / "tools" / "verification" / "README.txt"]:
            with self.subTest(file=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("TFA_EMAIL_BACKEND", text)
                self.assertNotIn("TFA_SMTP_", text)
        self.assertIsNotNone(self.sql("SELECT 1 FROM sqlite_master WHERE name = 'email_settings'"))  # kept, unused


class Account(MyTeamApp):
    def test_account_shows_the_club_details_and_signs_out(self):
        c = self.team()
        acc = c.get("/api/account").get_json()
        me = c.get("/api/auth/me").get_json()["user"]
        self.assertEqual((acc["user"]["username"], acc["user"]["club_name"]), (me["username"], me["club_name"]))
        self.assertIn("budget", acc["user"])
        self.assertTrue(acc["user"]["created_at"])
        self.assertNotIn("email", acc)
        self.assertEqual((acc["profile"]["division_by_rating"], acc["profile"]["titles_text"]), ("E", "No division titles yet"))
        html = (FRONT / "account.html").read_text(encoding="utf-8")
        for gone in ("ac-email", "Email address", "Save email settings"):
            self.assertNotIn(gone, html)
        for kept in ('id="ac-username"', 'id="ac-club"', 'id="ac-budget"', 'id="ac-since"', 'id="ac-signout"'):
            self.assertIn(kept, html)
        self.assertEqual(c.post("/api/auth/logout", json={}).status_code, 200)
        self.assertIsNone(c.get("/api/auth/me").get_json()["user"])
        self.assertEqual(c.get("/api/account").status_code, 401)
        self.assertIn('data-page="start"', c.get("/").get_data(as_text=True))


# ------------------------------------------------------------------------------------------------- Part 5
class AppShell(unittest.TestCase):
    """Replaces test_c7.AppShell.test_every_page_has_the_same_shell_and_the_build_tag (the navbar changed)."""

    def test_every_page_has_the_new_navbar_and_the_build_tag(self):
        self.assertEqual(config.BUILD, "v6-C8c")                    # v6-C8c: the build named in the brief
        pages = sorted(FRONT.glob("*.html"))
        self.assertEqual([p.name for p in pages], ["account.html", "analysis.html", "articles.html", "index.html", "league.html",
                                                   "lifescore.html", "live.html", "login.html", "match.html", "message.html",
                                                   "recruitment.html", "squad.html", "start.html"])
        for page in pages:
            html = page.read_text(encoding="utf-8")
            with self.subTest(page=page.name):
                self.assertIn(f'<p class="build-tag">Build {config.BUILD}</p>', html)
                nav = re.search(r'<nav class="navbar".*?</nav>', html, re.S).group(0)
                self.assertEqual(re.findall(r'<li><a href="([^"]+)"', nav), NAV)
                self.assertEqual(re.findall(r'<li><a href="[^"]+"[^>]*>([^<]+)</a>', nav)[:8], NAV_LABELS)
                self.assertIn('id="nav-account"', nav)                     # Account (Sign in when signed out)
                self.assertLessEqual(nav.count('aria-current="page"'), 1)
                self.assertIn('aria-controls="nav-links"', nav)
                self.assertIn('class="skip-link" href="#main"', html)
                self.assertIn('id="main"', html)
                self.assertIn('src="js/main.js"', html)


# ------------------------------------------------------------------------------------------------- engine coverage
class EngineStressWithoutTheSandbox(WithDatabase):
    """Replaces test_data_and_api.WholeDatabaseStress, which played its 300 matches through the removed two-club route:
    the same 300 random club-against-club matches through the service, with the same invariants."""

    def test_hundreds_of_random_matches_keep_every_invariant(self):
        from backend.db.database import connect
        from backend.services.match_service import MatchService
        rnd = random.Random(2021)
        goals = reds = subs = injuries = 0
        n = 300
        conn = connect(self.db_path)
        try:
            svc = MatchService(conn)
            for i in range(n):
                home, away = rnd.sample(self.teams, 2)
                data = svc.simulate(home["id"], away["id"], rnd.choice(config.FORMATIONS), rnd.choice(config.FORMATIONS),
                                    rnd.randint(1, 10), i)
                goals += data["score"]["home"] + data["score"]["away"]
                for side in ("home", "away"):
                    team = data["teams"][side]
                    self.assertLessEqual(len([p for p in team["players"] if p["status"] == "on_pitch"]), 11)
                    for p in team["players"]:
                        self.assertTrue(0 <= p["minutes_played"] <= 90)
                        reds += p["status"] == "sent_off"
                    subs += team["stats"]["substitutions"]
                injuries += sum(1 for e in data["events"] if e["type"] == "INJURY")
        finally:
            conn.close()
        print(f"\n[stress] {n} matches: {goals / n:.2f} goals/match, {reds / n:.2f} red cards/match, "
              f"{subs / n:.2f} substitutions/match, {injuries / n:.2f} injuries/match")
        self.assertTrue(1.0 < goals / n < 8.0)


if __name__ == "__main__":
    unittest.main()
