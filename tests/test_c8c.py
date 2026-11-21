"""v6-C8c: one player pool that ages and grows at the season end (backend/pool.py). Every player is a year older (from
his birthdate where it is stored) and his overall changes by growth.py's rules; squads read the pool (the per-squad
growth is history only, never added); bot clubs pick the changes up; the pool ages once per pool season; the club view
on the League page; the recruitment catalogue follows the pool; schema 12."""
import csv
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import config
from backend import growth as G
from backend import pool
from backend.services.pricing import initial_price
from backend.services.squad_service import squad_strength
from tests.test_c7 import WithApp
from tests.test_c7d_divisions import FixedRandom, structure

ROOT = Path(__file__).resolve().parents[1]

V12_ADDITIONS = ("ALTER TABLE players DROP COLUMN base_overall; ALTER TABLE players DROP COLUMN base_age; "
                 "ALTER TABLE players DROP COLUMN birthdate; ALTER TABLE fantasy_leagues DROP COLUMN pool_season; "
                 "ALTER TABLE league_members DROP COLUMN pool_season; DROP TABLE pool_history; "
                 "DELETE FROM meta WHERE key = 'pool_season';")


def as_v11(conn):
    """Back to a version-11 file (v6-C8b): the dataset's values in the pool (from the history, when a season was
    played), then no v12 columns, table or meta key. The caller stamps the version and commits."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'pool_history'").fetchone():
        first = conn.execute("SELECT MIN(season) FROM pool_history").fetchone()[0]
        if first is not None:
            rows = conn.execute("SELECT h.player_id, h.overall, h.age, p.value_eur FROM pool_history h JOIN players p "
                                "ON p.id = h.player_id WHERE h.season = ?", (first,)).fetchall()
            conn.executemany("UPDATE players SET overall = ?, rating = ?, price = ?, age = ? WHERE id = ?",
                             [(o, round(o / 10.0, 2), initial_price(o, v), a, pid) for pid, o, a, v in rows])
    conn.executescript(V12_ADDITIONS)


class Base(WithApp):
    def execute(self, query, *args):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(query, args)
            conn.commit()
        finally:
            conn.close()

    def pool_rows(self):
        return {r[0]: r[1:] for r in self.sql("SELECT id, overall, age, birthdate, team_id FROM players")}

    def season(self):
        return int(self.sql("SELECT value FROM meta WHERE key = 'pool_season'")[0][0])

    def service(self):
        from backend.services.league_service import LeagueService
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        return LeagueService(conn)


# ================================================================================================ the season end
class PoolAtTheSeasonEnd(Base):
    def test_every_pool_player_is_a_year_older_and_the_age_follows_the_birthdate(self):
        c = self.client(league=True)
        season, before = self.season(), self.pool_rows()
        self.play_season(c)
        after = self.pool_rows()
        self.assertEqual(self.season(), season + 1)                              # one pool season end
        self.assertEqual(set(after), set(before))                               # nobody left the pool
        self.assertEqual(sum(1 for r in after.values() if r[2]), len(after))       # every player has a birthdate (CSV)
        for pid, (overall, age, birthdate, _team) in after.items():
            self.assertEqual(age, before[pid][1] + 1)                           # a year older
            self.assertEqual(age, pool.age_on(birthdate, pool.pool_date(season + 1)))   # ... as his birthdate says
        kept = dict(((r[0], (r[1], r[2])) for r in self.sql("SELECT player_id, overall, age FROM pool_history "
                                                             "WHERE season = ?", season)))
        self.assertEqual(kept, {pid: (r[0], r[1]) for pid, r in before.items()})   # the ending season, kept as history

    def test_old_players_decline_young_players_gain_and_every_change_follows_the_growth_rules(self):
        c = self.client(league=True)
        svc = self.service()
        league = svc.league(c.get("/api/league").get_json()["league"]["id"])
        before = self.pool_rows()
        with mock.patch.object(G, "retirement_chance", return_value=0.0):      # the squad stays as it played
            self.play_season(c)
        after = self.pool_rows()
        stats = svc.pool_stats(league["id"])
        divisions = svc.pool_divisions(league, {})
        self.assertTrue(any(s["minutes"] > 0 for s in stats.values()))
        old = [pid for pid, r in before.items() if r[1] >= 36 and pid not in divisions]
        young = [pid for pid, r in before.items() if r[1] <= 21 and pid not in divisions and r[0] <= 95]
        self.assertGreater(len(old), 10)
        self.assertGreater(len(young), 100)
        for pid in old:
            self.assertLess(after[pid][0], before[pid][0])                       # 36 or over: declines in the pool
            self.assertAlmostEqual(after[pid][0], max(1.0, before[pid][0] - config.DECLINE_OLD))
        for pid in young:
            self.assertAlmostEqual(after[pid][0], before[pid][0] + config.GROW_YOUNG)   # 21 or under: gains
        for pid, (overall, age, _b, _t) in before.items():                       # every player: growth.py's rules
            expected = G.season_change(overall, age, stats.get(pid), divisions.get(pid), FixedRandom(0.99))
            self.assertAlmostEqual(after[pid][0], round(expected["new"], 1), msg=pid)
            self.assertTrue(1 <= after[pid][0] <= 99)
        self.assertEqual(set(divisions.values()), {league["tier"]})             # the league's division for its clubs
        rows = self.sql("SELECT overall, rating, price, value_eur FROM players")
        for overall, rating, price, value in rows:                              # rating and price follow the overall
            self.assertEqual((rating, price), (round(overall / 10, 2), initial_price(overall, value)))
        for team_id, avg in self.sql("SELECT id, avg_overall FROM teams"):       # and every club's average
            overalls = [r[0] for r in after.values() if r[3] == team_id]
            self.assertEqual(avg, pool.club_average(overalls))


class PoolRange(Base):
    def test_the_1_to_99_range_holds_in_the_pool(self):
        c = self.client(league=True)
        mine = {p["id"] for p in c.get("/api/squad").get_json()["players"]}
        star, veteran = [r[0] for r in self.sql("SELECT id FROM players WHERE id NOT IN (%s) ORDER BY id LIMIT 2"
                                                % ",".join(map(str, mine)))]
        self.execute("UPDATE players SET overall = 98.9, age = 19, birthdate = NULL WHERE id = ?", star)
        self.execute("UPDATE players SET overall = 1.5, age = 40, birthdate = NULL WHERE id = ?", veteran)
        self.play_season(c)
        self.assertEqual(self.sql("SELECT overall, age FROM players WHERE id = ?", star), [(99.0, 20)])   # capped at 99
        self.assertEqual(self.sql("SELECT overall, age FROM players WHERE id = ?", veteran), [(1.0, 41)])  # not under 1
        low, high = self.sql("SELECT MIN(overall), MAX(overall) FROM players")[0]
        self.assertTrue(1 <= low and high <= 99)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM players WHERE id IN (?, ?)", star, veteran), [(2,)])


# ================================================================================================ squads read the pool
class SquadsReadThePool(Base):
    def test_a_squad_players_overall_is_the_pool_overall_no_double_count(self):
        c = self.client(league=True)
        first = c.get("/api/squad").get_json()["players"][0]
        self.execute("UPDATE squad_players SET growth = 6.3, aged = 2 WHERE user_id = ? AND player_id = ?",
                     c.user_id, first["id"])                                    # history from v6-C8b, kept as it is
        squad = c.get("/api/squad").get_json()
        p = next(x for x in squad["players"] if x["id"] == first["id"])
        self.assertEqual((p["overall"], p["age"]), self.sql("SELECT overall, age FROM players WHERE id = ?", p["id"])[0])
        start = squad["rating"]["value"]
        self.play_season(c)
        after = c.get("/api/squad").get_json()
        for p in after["players"]:
            with self.subTest(player=p["name"]):
                pool_overall, pool_age, pool_rating, pool_price = self.sql(
                    "SELECT overall, age, rating, price FROM players WHERE id = ?", p["id"])[0]
                self.assertEqual((p["overall"], p["age"], p["rating"], p["price"]),
                                 (pool_overall, pool_age, pool_rating, pool_price))   # the pool's values, nothing added
        self.assertEqual(after["rating"]["value"], squad_strength(after["players"]))
        self.assertEqual(after["rating"]["season_start"], start)
        self.assertEqual(self.sql("SELECT growth, aged FROM squad_players WHERE user_id = ? AND player_id = ?",
                                  c.user_id, first["id"]), [(6.3, 2)])          # the history stays, unused
        self.assertEqual(self.sql("SELECT COUNT(*) FROM squad_players WHERE user_id = ? AND (growth != 0 OR aged != 0) "
                                  "AND player_id != ?", c.user_id, first["id"]), [(0,)])   # and nothing new is written
        kept = dict(self.sql("SELECT player_id, overall FROM pool_history WHERE season = ?", self.season() - 1))
        for p in after["players"]:                                               # the change this season, from the pool
            self.assertEqual(p["season_change"], round(p["overall"] - kept[p["id"]], 1))
            self.assertEqual(p["age_change"], 1)


# ================================================================================================ bot clubs
class BotClubs(Base):
    def test_a_bot_clubs_players_change_and_next_seasons_bots_have_the_new_values(self):
        c = self.client(league=True)
        view = c.get("/api/league").get_json()
        bots = [m for m in view["members"] if m["is_bot"]]
        member = bots[0]["id"]
        club_before = c.get(f"/api/league/clubs/{member}").get_json()
        self.assertEqual({p["season_change"] for p in club_before["players"]}, {0.0})   # nothing changed yet
        self.assertEqual(club_before["change"], 0.0)
        self.play_season(c)
        club_after = c.get(f"/api/league/clubs/{member}").get_json()
        old = {p["id"]: p for p in club_before["players"]}
        self.assertEqual(set(old), {p["id"] for p in club_after["players"]})    # the club keeps every player
        self.assertTrue(any(p["overall"] != old[p["id"]]["overall"] for p in club_after["players"]))
        for p in club_after["players"]:
            self.assertEqual(p["season_change"], round(p["overall"] - old[p["id"]]["overall"], 1))
            self.assertEqual((p["age"], p["age_change"]), (old[p["id"]]["age"] + 1, 1))
        self.assertEqual(club_after["rating_at_season_start"], club_before["rating"])
        self.assertEqual(club_after["rating"], squad_strength(club_after["players"]))
        team_id = self.sql("SELECT bot_team_id FROM league_members WHERE id = ?", member)[0][0]
        from backend import divisions as D
        svc = self.service()
        self.assertEqual(D.club_ratings(svc.conn)[team_id], club_after["rating"])   # the draw sees the new ratings
        c.put("/api/lineup", json={"formation": "4-4-2"})
        if c.get("/api/squad").get_json()["complete"]:
            new = c.post("/api/league/new-season", json={})
            self.assertEqual(new.status_code, 200)
            c.post("/api/league/start", json={})
            league = c.get("/api/league").get_json()
            for m in (m for m in league["members"] if m["is_bot"]):                 # next season's bots
                row = svc.conn.execute("SELECT * FROM league_members WHERE id = ?", (m["id"],)).fetchone()
                team = svc.engine_team(row, 1)
                pool_rating = {(r[0], r[1]): r[2] for r in svc.conn.execute(
                    "SELECT name, shirt_number, rating FROM players WHERE team_id = ?", (row["bot_team_id"],))}
                for p in team["starters"] + team["bench"]:
                    self.assertEqual(p["rating"], pool_rating[(p["name"], p["shirt_number"])])   # the new values
                self.assertEqual(m["rating"], D.club_ratings(svc.conn)[row["bot_team_id"]])

    def test_the_club_view_opens_computer_clubs_and_your_own_team_only(self):
        a, b = self.client(league=True), self.client(squad=True)
        league = a.get("/api/league").get_json()
        bot = next(m for m in league["members"] if m["is_bot"])
        me = next(m for m in league["members"] if m["is_you"])
        self.assertEqual(a.get(f"/api/league/clubs/{bot['id']}").status_code, 200)
        mine = a.get(f"/api/league/clubs/{me['id']}").get_json()
        self.assertEqual(len(mine["players"]), 16)
        self.assertEqual(b.get(f"/api/league/clubs/{bot['id']}").status_code, 403)   # another manager's league
        self.assertEqual(a.get("/api/league/clubs/999999").status_code, 404)
        b.post("/api/league/join", json={})
        theirs = next(m for m in b.get("/api/league").get_json()["members"] if m["is_you"])
        if theirs["id"] in {m["id"] for m in league["members"]}:                    # the same league: still private
            self.assertEqual(a.get(f"/api/league/clubs/{theirs['id']}").status_code, 403)
        self.assertEqual(self.app.test_client().get(f"/api/league/clubs/{bot['id']}").status_code, 401)


# ================================================================================================ once per pool season
class OncePerPoolSeason(Base):
    def test_two_leagues_of_one_pool_season_age_the_pool_once(self):
        a = self.client(league=True)
        b = self.client(league=True)
        leagues = {x.get("/api/league").get_json()["league"]["id"] for x in (a, b)}
        self.assertEqual(len(leagues), 2)                                       # two leagues side by side
        season = self.season()
        b_start = b.get("/api/squad").get_json()["rating"]
        self.play_season(a)                                                      # the first to finish ends it
        self.assertEqual(self.season(), season + 1)
        ages = dict(self.sql("SELECT id, age FROM players"))
        during = b.get("/api/squad").get_json()["rating"]                        # b's players changed during his season
        self.assertEqual((during["season"], during["season_start"]), ("current", b_start["value"]))
        self.assertEqual(during["change"], round(during["value"] - b_start["value"], 1))
        self.play_season(b)                                                      # it started before: no second change
        self.assertEqual(self.season(), season + 1)
        self.assertEqual(dict(self.sql("SELECT id, age FROM players")), ages)
        stored = self.sql("SELECT rating_at_season_start FROM season_records WHERE user_id = ?", b.user_id)
        self.assertEqual(stored, [(b_start["value"],)])                         # his real season start
        texts = [n["text"] for n in b.get("/api/notifications").get_json()]
        self.assertTrue(any(t.startswith("Season development") and t.endswith("the bot clubs and the market included.")
                            for t in texts))


# ================================================================================================ the same match
class SameMatch(Base):
    def test_the_same_seed_and_the_same_decisions_within_a_season_give_the_same_match(self):
        from backend.db.database import fit_thresholds
        from backend.engine import simulate_match
        c = self.client(league=True)
        svc = self.service()
        nf = c.get("/api/league").get_json()["next_fixture"]
        fixture = svc.conn.execute("SELECT * FROM fixtures WHERE id = ?", (nf["id"],)).fetchone()
        decisions = [{"minute": 60, "side": "home", "change": {"tactics": {"pressing": "high"}}},
                     {"minute": 75, "side": "away", "change": {"tactics": {"defensive_line": "low"}}}]

        def play():
            st = svc.setup(fixture, 4242)
            return st, simulate_match(st["home"], st["away"], st["referee"], 4242, home_tactics=st["home_tactics"],
                                      away_tactics=st["away_tactics"], decisions=decisions,
                                      fit_thresholds=fit_thresholds(svc.conn))
        (st1, first), (st2, second) = play(), play()
        self.assertEqual(st1, st2)                                              # the same teams within a season
        self.assertEqual((first["events"], first["score"]), (second["events"], second["score"]))
        other = self.client(league=True)                                        # another league ends the pool season...
        self.play_season(other)
        replay = simulate_match(st1["home"], st1["away"], st1["referee"], 4242, home_tactics=st1["home_tactics"],
                                away_tactics=st1["away_tactics"], decisions=decisions,
                                fit_thresholds=fit_thresholds(svc.conn))
        self.assertEqual((replay["events"], replay["score"]), (first["events"], first["score"]))   # a stored setup replays


# ================================================================================================ recruitment's catalogue
class Catalogue(Base):
    def test_the_recruitment_catalogue_follows_the_pool(self):
        from backend.api_internal import catalogue
        c = self.client(league=True)
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        with self.app.app_context():
            first = catalogue(conn)
            self.assertIs(catalogue(conn)["players"], first["players"])          # reused while the pool is unchanged
            self.play_season(c)
            second = catalogue(conn)
        self.assertNotEqual(second["fingerprint"], first["fingerprint"])        # the recruitment service copies it again
        cols = second["columns"]["players"]
        pool_now = {r[0]: r[1:] for r in conn.execute("SELECT id, overall, age, price FROM players")}
        for row in second["players"][:500]:
            p = dict(zip(cols, row))
            self.assertEqual((p["overall"], p["age"], p["price"]), pool_now[p["id"]])


# ================================================================================================ schema 12
class SchemaTwelve(unittest.TestCase):
    TABLES = ("players", "squad_players", "season_records", "fantasy_leagues", "users", "lineups", "league_members",
              "fixtures", "notifications", "teams", "friendlies", "live_matches", "tactical_decisions")

    def build(self, tmp):
        """A version-11 database as v6-C8b left it: two managers, one finished season with per-squad growth, one
        manager placed in a league, the pool as in the dataset."""
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        from backend.services.squad_service import SQUAD_RULES
        db = Path(tmp) / "v11.db"
        seed_database(config.PLAYERS_CSV, db)
        app = create_app(db_path=db, auto_seed=False)
        clients = []
        for name in ("elevenone", "eleventwo"):
            c = app.test_client()
            c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
            for role, n in SQUAD_RULES.items():
                have, off = 0, 0
                while have < n:
                    for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                        if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                            have += 1
                    off += 40
            c.put("/api/lineup", json={"formation": "4-4-2"})
            clients.append(c)
        first, second = clients
        first.post("/api/league/join", json={})
        first.post("/api/league/start", json={})
        while (nf := first.get("/api/league").get_json()["next_fixture"]):
            first.post(f"/api/fixtures/{nf['id']}/play", json={})
        second.post("/api/league/join", json={})                                # placed in a new, open league
        conn = sqlite3.connect(db)
        uid = conn.execute("SELECT id FROM users WHERE username = 'elevenone'").fetchone()[0]
        conn.execute("UPDATE squad_players SET growth = 2.5, aged = 1 WHERE user_id = ?", (uid,))   # as v6-C8b wrote
        as_v11(conn)
        conn.execute("UPDATE meta SET value = '11' WHERE key = 'schema_version'")
        conn.commit()
        conn.close()
        return db, uid

    def test_a_version_11_database_is_upgraded_to_12_and_keeps_every_row(self):
        from backend.db.database import SCHEMA_VERSION, create_schema, migrate, schema_version
        from backend.main import create_app
        self.assertEqual(SCHEMA_VERSION, 12)
        with tempfile.TemporaryDirectory() as tmp:
            db, uid = self.build(tmp)
            conn = sqlite3.connect(db)
            before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in self.TABLES}
            players = conn.execute("SELECT * FROM players ORDER BY id").fetchall()
            records = conn.execute("SELECT * FROM season_records ORDER BY id").fetchall()
            growth = conn.execute("SELECT * FROM squad_players ORDER BY user_id, player_id").fetchall()
            conn.close()
            self.assertGreater(before["season_records"], 0)
            self.assertGreater(before["fantasy_leagues"], 1)
            steps = migrate(db)
            self.assertEqual(steps, ["11->12: one player pool that ages and grows at the season end (new columns on "
                                     "players, leagues and memberships, a pool_history table; 18719 birthdates from "
                                     "the CSV; per-squad growth kept as history, no longer added)"])
            conn = sqlite3.connect(db)
            self.assertEqual(schema_version(conn), 12)
            after = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in self.TABLES}
            self.assertEqual(after, before)                                      # every row kept
            self.assertEqual(conn.execute("SELECT * FROM season_records ORDER BY id").fetchall(), records)
            self.assertEqual(conn.execute("SELECT * FROM squad_players ORDER BY user_id, player_id").fetchall(), growth)
            dob = {}
            with open(config.PLAYERS_CSV, newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    dob[int(r["sofifa_id"])] = r["dob"]
            new = conn.execute("SELECT *, base_overall, base_age, birthdate, sofifa_id FROM players ORDER BY id").fetchall()
            for old, row in zip(players, new):
                base_overall, base_age, birthdate, sofifa = row[-4:]
                self.assertEqual(row[:len(old)], old)                           # every old value as it was
                self.assertEqual((base_overall, base_age), (old[13], old[3]))    # base_overall = overall, base_age = age
                self.assertEqual(birthdate, dob[sofifa])                         # the CSV's dob
            self.assertEqual(conn.execute("SELECT DISTINCT pool_season FROM fantasy_leagues").fetchall(), [(0,)])
            self.assertEqual(conn.execute("SELECT DISTINCT pool_season FROM league_members").fetchall(), [(0,)])
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key = 'pool_season'").fetchone(), ("0",))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pool_history").fetchone(), (0,))
            fresh = sqlite3.connect(Path(tmp) / "fresh.db")
            create_schema(fresh)
            self.assertEqual(structure(conn), structure(fresh))                  # the same as a new version-12 database
            fresh.close()
            conn.close()
            self.assertEqual(migrate(db), [])                                    # running it again changes nothing
            c = create_app(db_path=db, auto_seed=True).test_client()
            self.assertEqual(c.post("/api/auth/login", json={"username": "elevenone", "password": "secret1"}).status_code, 200)
            squad = c.get("/api/squad").get_json()
            conn = sqlite3.connect(db)
            pool_values = dict(conn.execute("SELECT id, overall FROM players").fetchall())
            conn.close()
            for p in squad["players"]:
                self.assertEqual(p["overall"], pool_values[p["id"]])             # the growth is not added to the pool
            self.assertEqual(squad["rating"]["value"], squad_strength(squad["players"]))


# ================================================================================================ the pages
class Page(unittest.TestCase):
    def test_the_league_page_opens_a_computer_club_and_my_team_shows_the_change_this_season(self):
        league_html = (ROOT / "frontend" / "league.html").read_text(encoding="utf-8")
        league_js = (ROOT / "frontend" / "js" / "league.js").read_text(encoding="utf-8")
        squad_js = (ROOT / "frontend" / "js" / "squad.js").read_text(encoding="utf-8")
        squad_html = (ROOT / "frontend" / "squad.html").read_text(encoding="utf-8")
        self.assertIn('<dialog id="club-dialog" class="mg-club-dialog" aria-labelledby="club-title">', league_html)
        for text in ("/api/league/clubs/${memberId}", '"mg-club-open"', "showModal()", "since the season start",
                     '"mg-xi", "XI"', "(+${p.age_change})"):
            self.assertIn(text, league_js)
        self.assertIn("p.season_change", squad_js)
        self.assertNotIn("p.growth", squad_js)                                   # the per-squad growth is not shown
        self.assertIn("since the season began", squad_html)
        for page in sorted((ROOT / "frontend").glob("*.html")):
            self.assertIn('<p class="build-tag">Build v6-C8c</p>', page.read_text(encoding="utf-8"), page.name)
        self.assertEqual(config.BUILD, "v6-C8c")


if __name__ == "__main__":
    unittest.main()
