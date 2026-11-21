"""v6-C8b: Messages' Live group (the latest pause per match, nothing for a finished match), the team rating as My
Team's main figure with its change since the season start, the season-start rating in season_records (schema 11) and
the new-season message, and the squad list (coloured growth, the age change, the best XI marker)."""
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import config
from backend.services.squad_service import best_xi, squad_strength
from tests.test_c7 import WithApp
from tests.test_c7d_divisions import finish_league, structure

ROOT = Path(__file__).resolve().parents[1]


class Base(WithApp):
    def restore_overall(self, player_id, delta):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("UPDATE players SET overall = overall + ? WHERE id = ?", (delta, player_id))
            conn.commit()
        finally:
            conn.close()

    def complete_squad(self, c):
        """v6-C8c: buy players until the squad is complete again. The class's pool ages with every season its tests
        play, so a retirement at the season end is likelier than with a fresh pool."""
        from backend.services.squad_service import SQUAD_RULES
        for role, n in SQUAD_RULES.items():
            off = 0
            while sum(1 for p in c.get("/api/squad").get_json()["players"] if p["role"] == role) < n and off < 2000:
                for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                    if sum(1 for x in c.get("/api/squad").get_json()["players"] if x["role"] == role) >= n:
                        break
                    c.post("/api/squad/buy", json={"player_id": p["id"]})
                off += 40

    def insert(self, query, *args):
        conn = sqlite3.connect(self.db)
        try:
            cur = conn.execute(query, args)
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def pause(self, user_id, fixture, minute, read=False):
        """A Live message, as live_service writes one for a pause."""
        return self.insert("INSERT INTO notifications(user_id, kind, text, link, is_read) VALUES (?, 'live', ?, ?, ?)",
                           user_id, f"Your live match against Rivals FC is paused at {minute}' (0-0) and waits for your "
                           "decision.", f"live.html?fixture={fixture}&minute={minute}", int(read))

    def live(self, c):
        return c.get("/api/messages?group=live").get_json()

    def group(self, data, gid):
        return next(g for g in data["groups"] if g["id"] == gid)

    def my_fixtures(self, c):
        view = c.get("/api/league").get_json()
        me = view["my_member_id"]
        return [f for f in view["fixtures"] if me in (f["home_member_id"], f["away_member_id"])]


# ================================================================================================ Part 0: Messages
class LiveGroup(Base):
    def test_two_pauses_for_one_match_show_only_the_later_one(self):
        c = self.client()
        first = self.pause(c.user_id, 990001, 60, read=True)              # answered, then the match paused again
        later = self.pause(c.user_id, 990001, 75)
        other = self.pause(c.user_id, 990002, 60)                         # another match
        data = self.live(c)
        self.assertEqual([m["id"] for m in data["messages"]], [other, later])
        shown = {m["id"]: m for m in data["messages"]}
        self.assertEqual(shown[later]["link"], "live.html?fixture=990001&minute=75")       # still opens its pause
        self.assertEqual(shown[later]["href"], "live.html?fixture=990001&minute=75")
        self.assertEqual(shown[later]["text"], "Your live match against Rivals FC is paused at 75' (0-0) and waits for "
                                               "your decision.")                         # the text is unchanged
        self.assertEqual(self.group(data, "live")["total"], 2)
        self.assertNotIn(first, {m["id"] for m in c.get("/api/messages").get_json()["messages"]})   # hidden in "all" too
        self.assertEqual(self.sql("SELECT COUNT(*) FROM notifications WHERE id = ?", first), [(1,)])  # kept in the database

    def test_a_finished_match_leaves_the_live_group_and_its_pauses_are_read(self):
        c = self.client(league=True)
        nf = c.get("/api/league").get_json()["next_fixture"]
        state = c.post(f"/api/fixtures/{nf['id']}/live/start", json={}).get_json()
        seen = []
        while state["status"] == "paused":
            shown = self.live(c)["messages"]
            self.assertEqual(len(shown), 1)                                 # one entry for this match: the latest pause
            self.assertEqual(shown[0]["link"], f"live.html?fixture={nf['id']}&minute={state['pause']['minute']}")
            self.assertFalse(shown[0]["is_read"])
            seen.append(shown[0]["id"])
            state = c.post(f"/api/fixtures/{nf['id']}/live/decide",
                           json={"option_id": "keep", "minute": state["pause"]["minute"]}).get_json()
        self.assertEqual(state["status"], "finished")
        self.assertGreaterEqual(len(seen), 2)
        data = self.live(c)
        self.assertEqual(data["messages"], [])                              # the finished match has left the Live group
        self.assertEqual((self.group(data, "live")["total"], self.group(data, "live")["unread"]), (0, 0))
        stored = self.sql("SELECT is_read FROM notifications WHERE user_id = ? AND kind = 'live' AND link LIKE ?",
                          c.user_id, f"live.html?fixture={nf['id']}&%")
        self.assertEqual(stored, [(1,)] * len(seen))                       # every pause kept, all read

    def test_a_match_played_without_its_pause_answered_is_read_and_hidden(self):
        c = self.client(league=True)
        nf = c.get("/api/league").get_json()["next_fixture"]
        left = self.pause(c.user_id, nf["id"], 60)                          # e.g. left unread by an earlier build
        self.assertEqual([m["id"] for m in self.live(c)["messages"]], [left])
        self.assertEqual(c.post(f"/api/fixtures/{nf['id']}/play", json={}).status_code, 200)
        self.assertEqual(self.live(c)["messages"], [])
        self.assertEqual(self.sql("SELECT is_read FROM notifications WHERE id = ?", left), [(1,)])

    def test_the_unread_count_counts_only_the_visible_pauses_that_still_wait(self):
        c = self.client(league=True)
        a, b, d = [f["id"] for f in self.my_fixtures(c)[:3]]
        for fixture, status in ((a, "running"), (b, "finished"), (d, "running")):
            self.insert("INSERT INTO live_matches(fixture_id, user_id, side, seed, referee_id, status) VALUES (?, ?, 'home', 1, 1, ?)",
                        fixture, c.user_id, status)
        self.pause(c.user_id, a, 60, read=True)
        waiting = self.pause(c.user_id, a, 75)                              # match a waits for a decision at 75'
        self.pause(c.user_id, b, 60)                                        # match b is over (left unread by mistake)
        opened = self.pause(c.user_id, d, 60, read=True)                    # match d's pause was opened
        data = self.live(c)
        self.assertEqual(sorted(m["id"] for m in data["messages"]), sorted([waiting, opened]))
        live = self.group(data, "live")
        self.assertEqual((live["total"], live["unread"]), (2, 1))
        self.assertEqual(live["unread"], sum(1 for m in data["messages"] if not m["is_read"]))
        everything = c.get("/api/messages").get_json()["groups"]
        self.assertEqual(c.get("/api/auth/me").get_json()["unread"], sum(g["unread"] for g in everything))
        r = c.post(f"/api/messages/{waiting}/read", json={})
        self.assertEqual(self.group(r.get_json(), "live")["unread"], 0)
        c.post("/api/league/start", json={})


# ================================================================================================ Parts 1-3: the rating
class TeamRating(Base):
    def buy(self, c, role, query="sort=value"):
        p = c.get(f"/api/players?role={role}&{query}&limit=40").get_json()[0]
        r = c.post("/api/squad/buy", json={"player_id": p["id"]})
        self.assertEqual(r.status_code, 200, r.get_json())
        return p, r.get_json()

    def test_the_rating_is_the_best_xi_average_and_follows_every_sign_and_sale(self):
        c = self.client()
        empty = c.get("/api/squad").get_json()
        self.assertEqual((empty["strength"], empty["rating"]),
                         (0.0, {"value": 0.0, "season": None, "season_start": None, "change": None}))
        p, after = self.buy(c, "Attacker", "sort=rating_desc&max_price=15")       # a strong one
        self.assertGreater(p["overall"], 60)
        self.assertEqual(after["rating"]["value"], p["overall"])            # the buy's answer carries the new rating
        q, after2 = self.buy(c, "Goalkeeper")                                     # a cheap one
        self.assertEqual(after2["rating"]["value"], round((p["overall"] + q["overall"]) / 2, 1))
        self.assertNotEqual(after2["rating"]["value"], after["rating"]["value"])
        sold = c.post("/api/squad/sell", json={"player_id": q["id"]}).get_json()
        self.assertEqual(sold["rating"]["value"], p["overall"])            # and the sale's answer too
        full = self.client(squad=True).get("/api/squad").get_json()
        xi = [pl for pl in full["players"] if pl["in_best_xi"]]
        self.assertEqual(len(xi), 11)
        self.assertEqual(sum(1 for pl in xi if pl["role"] == "Goalkeeper"), 1)
        self.assertEqual(sorted(full["best_xi"]), sorted(pl["id"] for pl in xi))
        self.assertEqual(full["rating"]["value"], round(sum(pl["overall"] for pl in xi) / 11, 1))
        self.assertEqual(full["rating"]["value"], full["strength"])
        self.assertEqual(full["rating"]["value"], squad_strength(full["players"]))
        others = [pl for pl in full["players"] if not pl["in_best_xi"]]
        for role in ("Defender", "Midfielder", "Attacker", "Goalkeeper"):    # nobody left out is better than a pick
            picked = [pl["overall"] for pl in xi if (pl["role"] == "Goalkeeper") == (role == "Goalkeeper")]
            left = [pl["overall"] for pl in others if (pl["role"] == "Goalkeeper") == (role == "Goalkeeper")]
            if left:
                self.assertLessEqual(max(left), min(picked))

    def test_a_friendly_and_a_lineup_save_leave_it_unchanged(self):
        c = self.client(squad=True)
        before = c.get("/api/squad").get_json()["rating"]
        self.assertEqual(c.put("/api/lineup", json={"formation": "3-5-2"}).status_code, 200)
        self.assertEqual(c.get("/api/squad").get_json()["rating"], before)
        bot = c.get("/api/friendlies/opponents").get_json()["divisions"][0]["opponents"][0]
        self.assertEqual(c.post("/api/friendlies", json={"bot_team_id": bot["id"]}).status_code, 201)
        self.assertEqual(c.get("/api/squad").get_json()["rating"], before)

    def test_growth_at_the_season_end_changes_it(self):
        from backend import growth as G
        c = self.client(league=True)
        start = c.get("/api/squad").get_json()["rating"]
        self.assertEqual((start["season"], start["change"]), ("current", 0.0))
        real = G.season_change
        grow = lambda overall, age, stats, division, rng: {**real(overall, age, stats, division, rng),
                                                         "new": overall + 1.0, "change": 1.0, "retires": False}
        with mock.patch.object(G, "season_change", side_effect=grow):     # +1 for everyone, nobody retires
            self.play_season(c)
        after = c.get("/api/squad").get_json()
        self.assertEqual(len(after["players"]), 16)
        self.assertEqual(after["rating"]["value"], round(start["value"] + 1.0, 1))
        self.assertEqual(after["rating"], {"value": after["rating"]["value"], "season": "last",
                                           "season_start": start["value"], "change": 1.0})

    def test_a_retirement_at_the_season_end_changes_it(self):
        from backend import growth as G
        c = self.client(league=True)
        first = next(p for p in c.get("/api/squad").get_json()["players"] if p["role"] == "Goalkeeper")
        conn = sqlite3.connect(self.db)                                      # one keeper is clearly the better one
        # v6-C8c: on the pool (squads read it; the per-squad growth column is history only)
        conn.execute("UPDATE players SET overall = overall + 10 WHERE id = ?", (first["id"],))
        conn.commit()
        conn.close()
        self.addCleanup(self.restore_overall, first["id"], -10)
        squad = c.get("/api/squad").get_json()
        keeper = next(p for p in squad["players"] if p["id"] == first["id"])
        self.assertIn(keeper["id"], squad["best_xi"])
        real = G.season_change
        same = lambda overall, age, stats, division, rng: {**real(overall, age, stats, division, rng),
                                                         "new": overall, "change": 0.0,
                                                         "retires": overall == keeper["overall"] and age == keeper["age"]}
        with mock.patch.object(G, "season_change", side_effect=same):     # no growth; the best keeper retires
            self.play_season(c)
        after = c.get("/api/squad").get_json()
        self.assertNotIn(keeper["id"], {p["id"] for p in after["players"]})
        self.assertEqual(after["rating"]["value"], squad_strength(after["players"]))
        self.assertNotEqual(after["rating"]["value"], squad["rating"]["value"])
        self.assertEqual(after["rating"]["change"], round(after["rating"]["value"] - squad["rating"]["value"], 1))

    def test_the_change_counts_from_the_stored_season_start_and_is_zero_when_a_season_starts(self):
        c = self.client(league=True)
        league_id = c.get("/api/league").get_json()["league"]["id"]
        start = c.get("/api/squad").get_json()["rating"]["value"]
        self.play_season(c)
        stored = self.sql("SELECT rating_at_season_start FROM season_records WHERE user_id = ? AND league_id = ?",
                          c.user_id, league_id)
        self.assertEqual(stored, [(start,)])                                # the rating the season started with
        between = c.get("/api/squad").get_json()
        self.assertEqual(between["rating"]["season_start"], start)
        self.assertEqual(between["rating"]["change"], round(between["rating"]["value"] - start, 1))
        self.assertNotEqual(between["rating"]["change"], 0.0)               # growth and a year older
        weakest = min(between["players"], key=lambda p: (p["overall"], p["id"]))
        sold = c.post("/api/squad/sell", json={"player_id": weakest["id"]}).get_json()   # unlocked between seasons
        self.assertEqual(sold["rating"]["change"], round(sold["rating"]["value"] - start, 1))
        p = c.get(f"/api/players?role={weakest['role']}&sort=rating_desc&max_price={sold['budget_left']}&limit=40").get_json()
        bought = next(r.get_json() for r in (c.post("/api/squad/buy", json={"player_id": x["id"]}) for x in p)
                      if r.status_code == 200)
        self.assertEqual(bought["rating"]["change"], round(bought["rating"]["value"] - start, 1))
        self.complete_squad(c)                           # v6-C8c: in case a veteran retired at the season end
        c.put("/api/lineup", json={"formation": "4-4-2"})
        new = c.post("/api/league/new-season", json={}).get_json()
        rating = c.get("/api/squad").get_json()["rating"]
        self.assertEqual((rating["season"], rating["season_start"], rating["change"]), ("current", rating["value"], 0.0))
        self.assertEqual(rating["value"], new["team_rating"])               # the same rating placed the team
        texts = [n["text"] for n in c.get("/api/notifications").get_json()]
        diff = round(rating["value"] - start, 1)
        self.assertEqual(texts[0], f"New season: your team rating is {rating['value']:.1f} (was {start:.1f}, "
                                   f"{'no change' if diff == 0 else f'{diff:+.1f}'}). You are in "
                                   f"{new['league']['division_name']}.")
        message = c.get("/api/messages?group=news").get_json()["messages"][0]
        self.assertEqual((message["kind"], message["text"]), ("season", texts[0]))   # written to Messages
        c.post("/api/league/start", json={})

    def test_the_first_new_season_after_the_upgrade_has_no_old_rating(self):
        c = self.client(squad=True)
        c.post("/api/league/join", json={})
        finish_league(self.db, c.user_id)                                    # no season record was written
        rating = c.get("/api/squad").get_json()["rating"]
        self.assertEqual((rating["season"], rating["season_start"], rating["change"]), ("last", None, None))
        new = c.post("/api/league/new-season", json={}).get_json()
        text = c.get("/api/notifications").get_json()[0]["text"]
        self.assertEqual(text, f"New season: your team rating is {new['team_rating']:.1f}. You are in "
                               f"{new['league']['division_name']}.")
        c.post("/api/league/start", json={})

    def test_the_marker_and_the_age_change_since_the_season_began(self):
        c = self.client(league=True)
        during = {p["id"]: p for p in c.get("/api/squad").get_json()["players"]}
        self.assertEqual({p["age_change"] for p in during.values()}, {0})          # the season is running
        self.play_season(c)
        between = c.get("/api/squad").get_json()
        pool_ages = dict(self.sql("SELECT id, age FROM players WHERE id IN (%s)" % ",".join(str(p) for p in during)))
        for p in between["players"]:
            self.assertEqual(p["age_change"], 1)                                # a year older since the season began
            self.assertEqual(p["age"], during[p["id"]]["age"] + 1)
            self.assertEqual(p["age"], pool_ages[p["id"]])                      # v6-C8c: the pool's age
        players = between["players"]
        self.assertEqual(sorted(best_xi(players)), sorted(p["id"] for p in players if p["in_best_xi"]))
        weakest = min(players, key=lambda p: (p["overall"], p["id"]))
        sold = c.post("/api/squad/sell", json={"player_id": weakest["id"]}).get_json()
        offers = c.get(f"/api/players?role={weakest['role']}&sort=rating_desc&max_price={sold['budget_left']}&limit=40")
        bought = next(r.get_json() for r in (c.post("/api/squad/buy", json={"player_id": x["id"]})
                                             for x in offers.get_json()) if r.status_code == 200)
        new_id, = {p["id"] for p in bought["players"]} - {p["id"] for p in sold["players"]}
        signed = next(p for p in bought["players"] if p["id"] == new_id)
        self.assertEqual(signed["age_change"], 1)        # v6-C8c: the pool aged him too (until v6-C8b: 0, ages were per squad)
        self.complete_squad(c)                           # v6-C8c: in case a veteran retired at the season end
        ages = {p["id"]: p["age"] for p in c.get("/api/squad").get_json()["players"]}
        c.put("/api/lineup", json={"formation": "4-4-2"})
        c.post("/api/league/new-season", json={})
        started = c.get("/api/squad").get_json()["players"]
        self.assertEqual({p["age_change"] for p in started}, {0})                  # a new season began
        self.assertEqual({p["id"]: p["age"] for p in started}, ages)                # at the ages they reached
        c.post("/api/league/start", json={})


# ================================================================================================ schema 11
class SchemaEleven(unittest.TestCase):
    TABLES = ("users", "squad_players", "lineups", "fantasy_leagues", "league_members", "fixtures", "season_records",
              "notifications", "live_matches", "tactical_decisions", "friendlies")

    def test_a_version_10_database_is_upgraded_to_11_and_keeps_every_row(self):
        from backend.db.database import SCHEMA_VERSION, migrate, schema_version
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        from tests.test_c7d_divisions import SchemaTen
        from tests.test_c8c import as_v11
        self.assertEqual(SCHEMA_VERSION, 12)                                 # v6-C8c: schema 12
        with tempfile.TemporaryDirectory() as tmp:
            db = SchemaTen.build(self, tmp)                                   # a manager with a finished season
            conn = sqlite3.connect(db)
            as_v11(conn)                                                      # v6-C8c: without the v12 additions
            conn.execute("ALTER TABLE season_records DROP COLUMN rating_at_season_start")    # back to a version-10 file
            conn.execute("UPDATE meta SET value = '10' WHERE key = 'schema_version'")
            conn.commit()
            before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in self.TABLES}
            records = conn.execute("SELECT * FROM season_records ORDER BY id").fetchall()
            conn.close()
            self.assertGreater(before["season_records"], 0)
            self.assertGreater(before["fantasy_leagues"], 0)
            steps = migrate(db)
            self.assertEqual(steps[0], "10->11: team rating at the season start (a new nullable column on season_records; "
                                       "old rows keep NULL)")
            self.assertEqual([s[:6] for s in steps], ["10->11", "11->12"])  # v6-C8c: then 11 -> 12
            conn = sqlite3.connect(db)
            self.assertEqual(schema_version(conn), 12)
            after = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in self.TABLES}
            self.assertEqual(after, before)                                  # season_records, fantasy_leagues, all kept
            self.assertEqual(conn.execute("SELECT * FROM season_records ORDER BY id").fetchall(),
                             [tuple(r) + (None,) for r in records])          # every old row as it was, the new column NULL
            fresh = sqlite3.connect(Path(tmp) / "fresh.db")
            from backend.db.database import create_schema
            create_schema(fresh)
            self.assertEqual(structure(conn), structure(fresh))              # the same as a new version-11 database
            fresh.close()
            conn.close()
            self.assertEqual(migrate(db), [])                               # running it again changes nothing
            c = create_app(db_path=db, auto_seed=True).test_client()
            self.assertEqual(c.post("/api/auth/login", json={"username": "v9coach", "password": "secret1"}).status_code, 200)
            rating = c.get("/api/squad").get_json()["rating"]
            self.assertEqual((rating["season"], rating["season_start"], rating["change"]), ("last", None, None))


# ================================================================================================ the page
class Page(unittest.TestCase):
    def test_my_team_shows_the_rating_first_with_its_change_and_the_squad_marks(self):
        html = (ROOT / "frontend" / "squad.html").read_text(encoding="utf-8")
        strip = html[html.index('class="mg-summary"'):html.index('id="sum-roles"')]
        self.assertLess(strip.index('id="sum-strength"'), strip.index('id="sum-division"'))
        self.assertLess(strip.index('id="sum-division"'), strip.index('id="sum-budget"'))
        self.assertIn("Team rating", strip)
        self.assertIn("best XI average", strip)
        self.assertIn('id="sum-change"', strip)
        js = (ROOT / "frontend" / "js" / "squad.js").read_text(encoding="utf-8")
        for text in ("since season start", "No change this season", "▲ +", "▼ −", '"mg-xi", "XI"', "mg-growth",
                     "(+${p.age_change})", 'renderSquad(await api("/api/squad"))'):
            self.assertIn(text, js)
        css = (ROOT / "frontend" / "css" / "manager.css").read_text(encoding="utf-8")
        for rule in (".mg-change.is-up { color: var(--status-good); }", ".mg-change.is-same { color: var(--status-warning); }",
                     ".mg-change.is-down { color: var(--status-critical); }", ".mg-growth.is-up { color: var(--status-good); }",
                     ".mg-growth.is-down { color: var(--status-critical); }"):
            self.assertIn(rule, css)
        size = lambda sel: float(re.search(re.escape(sel) + r" \{[^}]*font-size: ([\d.]+)rem", css).group(1))
        self.assertGreater(size(".mg-stat b.mg-rating-value"), size(".mg-stat b"))      # the largest figure
        style = (ROOT / "frontend" / "css" / "style.css").read_text(encoding="utf-8")
        for token in ("--status-good: #15803d", "--status-warning: #b45309", "--status-critical: #b91c1c"):
            self.assertIn(token, style)


if __name__ == "__main__":
    unittest.main()
