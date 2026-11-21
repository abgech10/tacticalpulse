"""v6-C7d, Step 2 (chunk 7c): championships removed, divisions A-E with a clear gap, titles per division, growth and
ageing with retirement, friendlies against bots only (daily limit), schema 10."""
import json
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import config
from backend import divisions as D
from backend import engine as E
from backend import growth as G
from tests.test_c7 import WithApp
from tests.test_tactics import bench, xi


class FixedRandom(random.Random):
    """rng.random() always returns `value` (to force or forbid a retirement draw)."""
    def __init__(self, value):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


# ------------------------------------------------------------------------------------------------- Part 2: divisions
class DivisionCuts(unittest.TestCase):
    def test_a_team_exactly_on_a_cut_point_lands_in_the_higher_division(self):
        cuts = config.DIVISION_CUTS
        self.assertEqual([letter for letter, _ in cuts], ["A", "B", "C", "D", "E"])
        for (letter, low), (below, _) in zip(cuts, cuts[1:]):
            self.assertEqual(D.division_of(low), letter, low)                 # exactly on the cut: the higher one
            self.assertEqual(D.division_of(round(low - 0.1, 1)), below, low)  # just under it: the next one down
            self.assertTrue(D.in_band(low, letter) and not D.in_band(low, below))
        self.assertEqual((D.division_of(99), D.division_of(0)), ("A", "E"))
        self.assertEqual(D.band("A"), (cuts[0][1], None))
        self.assertEqual(D.band("C"), (cuts[2][1], cuts[1][1]))
        self.assertEqual((D.move("C", "B"), D.move("C", "D"), D.move("C", "C"), D.move("Elite", "B")), ("up", "down", "same", None))


class DivisionGap(WithApp):
    def test_each_division_average_is_at_least_the_gap_above_the_next_one_down(self):
        conn = sqlite3.connect(self.db)
        try:
            bots = list(D.club_ratings(conn).values())
            users = D.sample_user_squads(conn, 90, seed=3)       # a sample of valid 100M squads, built three ways
        finally:
            conn.close()
        self.assertEqual(len(bots), 681)
        self.assertEqual(len(users), 90)
        for name, values in (("bot squads", bots), ("bots and user squads", bots + users)):
            report = D.gaps(values)
            for pair, gap in report["gaps"].items():
                with self.subTest(population=name, pair=pair):
                    self.assertGreaterEqual(gap, config.DIVISION_GAP)
            for letter, size in report["sizes"].items():                  # roughly balanced: none tiny
                with self.subTest(population=name, division=letter):
                    self.assertGreaterEqual(size, 0.10 * len(values))


def push_rating(db, user_id, growth):
    """Give every player of a manager the same growth (to place his team in a chosen division).
    v6-C8c: squads read the one player pool, so the growth goes on the pool (overall = base_overall + growth) and the
    club-rating cache is cleared; players are shared, so a manager with the same players moves too. 0 puts them back."""
    conn = sqlite3.connect(db)
    conn.execute("UPDATE players SET overall = base_overall + ? WHERE id IN (SELECT player_id FROM squad_players "
                 "WHERE user_id = ?)", (growth, user_id))
    conn.commit()
    conn.close()
    D._CLUB_CACHE.clear()


def finish_league(db, user_id):
    """Mark the manager's current league finished (as if its last match had been played)."""
    conn = sqlite3.connect(db)
    conn.execute("UPDATE fantasy_leagues SET status = 'finished' WHERE id IN (SELECT league_id FROM league_members "
                 "WHERE user_id = ?) AND status != 'finished' AND kind = 'league'", (user_id,))
    conn.commit()
    conn.close()


class DivisionsInLeagues(WithApp):
    def test_bots_are_drawn_inside_the_division_band(self):
        low_team = self.client(squad=True)                                  # 4.0M players: about 55, Division E
        view = low_team.post("/api/league/join", json={}).get_json()
        self.assertEqual((view["league"]["division"], view["league"]["name"][:12]), ("E", "Division E, "))
        top_team = self.client(squad=True)
        push_rating(self.db, top_team.user_id, 20)                          # 75: Division A
        self.assertEqual(top_team.post("/api/league/join", json={}).get_json()["league"]["division"], "A")
        conn = sqlite3.connect(self.db)
        ratings = D.club_ratings(conn)
        conn.close()
        for c, letter in ((low_team, "E"), (top_team, "A")):
            view = c.post("/api/league/start", json={}).get_json()
            bots = [m for m in view["members"] if m["is_bot"]]
            self.assertEqual(len(bots), 7)
            for m in bots:
                with self.subTest(division=letter, bot=m["name"]):
                    self.assertTrue(D.in_band(m["rating"], letter), m["rating"])
            bot_ids = [r[0] for r in self.sql("SELECT bot_team_id FROM league_members WHERE league_id = ? AND bot_team_id IS NOT NULL",
                                              view["league"]["id"])]
            self.assertTrue(all(D.in_band(ratings[i], letter) for i in bot_ids))
        push_rating(self.db, top_team.user_id, 0)                           # v6-C8c: the pool back as it was

    def test_a_new_season_places_the_team_again_with_a_promotion_or_relegation_message(self):
        c = self.client(squad=True)
        first = c.post("/api/league/join", json={}).get_json()["league"]
        self.assertEqual((first["division"], first["move"]), ("E", None))      # first league: no move yet
        finish_league(self.db, c.user_id)
        push_rating(self.db, c.user_id, 13)                                 # the squad got better: 68.0
        up = c.post("/api/league/new-season", json={}).get_json()
        self.assertEqual((up["league"]["division"], up["league"]["previous_division"], up["league"]["move"]), ("C", "E", "up"))
        self.assertTrue(up["league"]["name"].startswith("Division C, League "))
        notes = [n["text"] for n in c.get("/api/notifications").get_json()]
        self.assertIn("Promoted to Division C: you move up from Division E to Division C (team rating 68.0).", notes)
        moved = c.get("/api/messages?group=news").get_json()["messages"]
        self.assertTrue(any(m["kind"] == "division" and m["text"].startswith("Promoted") for m in moved))
        finish_league(self.db, c.user_id)
        push_rating(self.db, c.user_id, 0)                                  # back to 55.0
        down = c.post("/api/league/new-season", json={}).get_json()
        self.assertEqual((down["league"]["division"], down["league"]["move"]), ("E", "down"))
        notes = [n["text"] for n in c.get("/api/notifications").get_json()]
        self.assertIn("Relegated to Division E: you move down from Division C to Division E (team rating 55.0).", notes)
        finish_league(self.db, c.user_id)
        same = c.post("/api/league/new-season", json={}).get_json()          # same rating: same division, no message
        self.assertEqual(same["league"]["move"], "same")
        self.assertEqual(sum(t.startswith(("Promoted", "Relegated")) for t in
                             (n["text"] for n in c.get("/api/notifications").get_json())), 2)
        c.post("/api/league/start", json={})                                # leave no open league for the next test

    def test_the_move_is_right_when_the_new_season_joins_an_older_open_league(self):
        """Found by the browser walk: at a new season a manager may join an open league made before his last one."""
        early = self.client(squad=True)
        push_rating(self.db, early.user_id, 13)                             # 68.0: opens a Division C league first
        waiting = early.post("/api/league/join", json={}).get_json()["league"]
        push_rating(self.db, early.user_id, 0)          # v6-C8c: c buys the same players from the one pool: back to 55
        c = self.client(squad=True)
        c.post("/api/league/join", json={})                                 # Division E: a newer league
        finish_league(self.db, c.user_id)
        push_rating(self.db, c.user_id, 13)
        up = c.post("/api/league/new-season", json={}).get_json()["league"]
        self.assertEqual(up["id"], waiting["id"])                           # the older open Division C league
        self.assertEqual((up["division"], up["previous_division"], up["move"]), ("C", "E", "up"))
        self.assertEqual(c.get("/api/matches/simulate").get_json()["league"]["move"], "up")
        early.post("/api/league/start", json={})                            # leave no open league for the next test
        push_rating(self.db, c.user_id, 0)                                  # v6-C8c: the pool back as it was

    def test_two_users_with_equal_ratings_join_the_same_division_and_league(self):
        a, b = self.client(squad=True), self.client(squad=True)
        self.assertEqual(a.get("/api/squad").get_json()["strength"], b.get("/api/squad").get_json()["strength"])
        la = a.post("/api/league/join", json={}).get_json()
        lb = b.post("/api/league/join", json={}).get_json()
        self.assertEqual(la["league"]["id"], lb["league"]["id"])
        self.assertEqual(lb["league"]["division"], la["league"]["division"])
        self.assertEqual(sorted(m["is_you"] for m in lb["members"]), [False, True])   # both in it, room for 6 more
        a.post("/api/league/start", json={})                                # started: the next pair gets a new league

    def test_the_league_view_shows_the_division_and_every_division_average(self):
        c = self.client(league=True)
        view = c.get("/api/league").get_json()
        self.assertEqual(view["league"]["division_name"], "Division E")
        self.assertIsNotNone(view["league"]["average_rating"])
        avg = {d["division"]: d["average"] for d in view["divisions"]}
        self.assertEqual(list(avg), ["A", "B", "C", "D", "E"])
        for upper, lower in zip("ABCD", "BCDE"):
            self.assertGreaterEqual(avg[upper] - avg[lower], config.DIVISION_GAP)     # B and C visibly different


# ------------------------------------------------------------------------------------------------- Part 3: titles
class Titles(unittest.TestCase):
    def test_a_division_a_title_adds_5_points_and_a_division_e_title_1(self):
        from backend.services.league_service import LeagueService
        rec = lambda champion, division, tier=None: {"champion": champion, "division": division, "tier": tier or division}
        self.assertEqual(LeagueService.title_points([rec(1, "A")])["title_points"], 5)
        self.assertEqual(LeagueService.title_points([rec(1, "E")])["title_points"], 1)
        t = LeagueService.title_points([rec(1, "A"), rec(1, "C"), rec(1, "C"), rec(0, "A"), rec(1, None, "Elite")])
        self.assertEqual(t["titles_text"], "Division A titles: 1 (5 pts), Division C titles: 2 (6 pts), total 11 pts")
        self.assertEqual(t["title_points"], 11)
        self.assertEqual({d["division"]: d["titles"] for d in t["division_titles"]}, {"A": 1, "B": 0, "C": 2, "D": 0, "E": 0})
        self.assertEqual(t["earlier_titles"], [{"tier": "Elite", "titles": 1}])        # old tiers: listed, no points
        self.assertEqual(LeagueService.title_points([])["titles_text"], "No division titles yet")


class TitlesInTheProfile(WithApp):
    def test_achievements_show_titles_per_division_and_the_division_a_badge(self):
        c = self.client(squad=True)
        conn = sqlite3.connect(self.db)
        for i, (division, tier, champion) in enumerate((("A", "A", 1), ("E", "E", 1), (None, "Elite", 1), ("C", "C", 0))):
            league_id = conn.execute("INSERT INTO fantasy_leagues(name, tier, status) VALUES (?, ?, 'finished')",
                                     (f"T{i}", tier)).lastrowid
            conn.execute("INSERT INTO season_records(user_id, league_id, league_name, tier, club_name, position, clubs, played,"
                         " won, drawn, lost, goals_for, goals_against, points, champion, division) "
                         "VALUES (?, ?, ?, ?, 'X', ?, 8, 14, 9, 3, 2, 30, 15, 30, ?, ?)",
                         (c.user_id, league_id, f"T{i}", tier, 1 if champion else 4, champion, division))
        conn.commit()
        conn.close()
        h = c.get("/api/achievements").get_json()
        self.assertEqual(h["summary"]["titles_text"], "Division A titles: 1 (5 pts), Division E titles: 1 (1 pt), total 6 pts")
        self.assertEqual(h["summary"]["title_points"], 6)
        badges = {b["id"]: b for b in h["badges"]}
        self.assertNotIn("elite", badges)                                     # replaced
        self.assertEqual((badges["division_a"]["name"], badges["division_a"]["earned"], badges["division_a"]["times"]),
                         ("Division A champion", True, 1))
        self.assertTrue(badges["champion"]["earned"] and badges["debut"]["earned"])   # the others still work
        self.assertEqual(badges["champion"]["times"], 3)


# ------------------------------------------------------------------------------------------------- Part 4: growth
class GrowthRules(unittest.TestCase):
    def change(self, age, overall=70.0, stats=None, division="E", rng=None):
        return G.season_change(overall, age, stats if stats is not None else {"goals": 0, "assists": 0, "minutes": 900},
                               division, rng or FixedRandom(0.99))

    def test_age_young_gain_prime_flat_old_decline_and_retirement(self):
        self.assertEqual(self.change(20)["change"], 3.0)                      # a young player gains
        self.assertEqual(self.change(23)["change"], 1.0)
        self.assertEqual(self.change(27)["change"], 0.0)                      # a prime player stays flat
        self.assertEqual(self.change(33)["change"], -1.0)                     # a 33-year-old declines
        self.assertEqual(self.change(35)["change"], -2.0)
        old = self.change(36)
        self.assertEqual((old["change"], old["retirement_chance"], old["retires"]), (-3.0, 0.15, False))   # declines more
        self.assertTrue(self.change(36, rng=FixedRandom(0.10))["retires"])    # ... and can retire (draw under 15%)
        self.assertFalse(self.change(35, rng=FixedRandom(0.0))["retires"])    # never before 36
        self.assertEqual([G.retirement_chance(a) for a in (35, 36, 37, 38, 50)], [0.0, 0.15, 0.25, 0.35, 1.0])
        self.assertEqual((self.change(29)["new_age"], self.change(18)["new_age"]), (30, 19))

    def test_goal_and_assist_bonus_with_its_cap_and_none_without_minutes(self):
        self.assertAlmostEqual(G.performance_bonus(2, 1, 900), 2 * 0.15 + 0.08)
        self.assertAlmostEqual(self.change(27, stats={"goals": 2, "assists": 1, "minutes": 900})["change"], 0.38)
        self.assertEqual(G.performance_bonus(30, 10, 2000), config.GROW_PERF_CAP)            # the cap holds
        self.assertEqual(self.change(27, stats={"goals": 30, "assists": 30, "minutes": 2000})["change"], 2.0)
        self.assertEqual(G.performance_bonus(3, 2, 0), 0.0)                   # did not play a minute: no bonus
        self.assertEqual(self.change(27, stats={})["change"], 0.0)

    def test_a_higher_division_player_gains_slightly_more(self):
        a, e = self.change(23, division="A"), self.change(23, division="E")
        self.assertAlmostEqual(a["change"] - e["change"], 4 * config.DIVISION_GROWTH_STEP)
        self.assertAlmostEqual(self.change(23, division="B")["change"] - self.change(23, division="C")["change"],
                               config.DIVISION_GROWTH_STEP)

    def test_ratings_stay_within_1_and_99(self):
        self.assertEqual(self.change(19, overall=98.5, division="A", stats={"goals": 40, "assists": 0, "minutes": 3000})["new"], 99.0)
        self.assertEqual(self.change(40, overall=2.0)["new"], 1.0)

    def test_the_same_seed_and_the_same_decisions_give_the_same_match(self):
        home = {"name": "H", "formation": "4-3-3", "starters": xi(), "bench": bench()}
        away = {"name": "A", "formation": "4-3-3", "starters": xi(), "bench": bench()}
        decisions = [(60, "home", {"tactics": {"pressing": "high"}}), (75, "home", {"substitution": {"out": "ST", "in": "B3"}})]

        def play():
            m = E.build_match(home, away, "balanced", seed=4242)
            m._ran = True
            for minute, side, change in decisions:
                m.run_until(minute)
                m.apply_decision(minute, side, change)
            m.run_until(m.MINUTES)
            return m.result()
        first, second = play(), play()
        self.assertEqual((first["events"], first["score"]), (second["events"], second["score"]))


class GrowthAtTheSeasonEnd(WithApp):
    def test_the_season_end_grows_ages_and_retires_players_once(self):
        """v6-C8c: the season end changes the whole player pool (backend/pool.py) and the squad reads it; a veteran
        still retires from the squad only. Until v6-C8b the change was stored per squad and the market's player stayed
        as he was; the brief of v6-C8c reverses that, so those two assertions became the pool's."""
        from backend.services.league_service import LeagueService
        c = self.client(league=True)
        squad = c.get("/api/squad").get_json()
        veteran = squad["players"][0]
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE players SET age = 46, birthdate = NULL WHERE id = ?", (veteran["id"],))   # 46: 100% chance
        conn.commit()
        conn.close()
        before = {p["id"]: p for p in c.get("/api/squad").get_json()["players"]}
        budget = c.get("/api/squad").get_json()["budget_left"]
        league_id = c.get("/api/league").get_json()["league"]["id"]
        season = int(self.sql("SELECT value FROM meta WHERE key = 'pool_season'")[0][0])
        self.play_season(c)
        after = c.get("/api/squad").get_json()
        self.assertEqual(len(after["players"]), 15)                          # the veteran retired and left the squad
        self.assertNotIn(veteran["id"], {p["id"] for p in after["players"]})
        self.assertAlmostEqual(after["budget_left"], round(budget + veteran["bought_price"], 1))
        self.assertFalse(c.get("/api/lineup").get_json()["saved"])
        self.assertEqual(self.sql("SELECT age FROM players WHERE id = ?", veteran["id"]), [(47,)])   # he stays in the pool
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        svc = LeagueService(conn)
        member = conn.execute("SELECT id FROM league_members WHERE league_id = ? AND user_id = ?", (league_id, c.user_id)).fetchone()[0]
        stats = svc.season_stats(league_id, member)
        pool_stats = svc.pool_stats(league_id)
        conn.close()
        for p in after["players"]:
            old = before[p["id"]]
            mine = stats.get((old["name"], old["role"], old["shirt_number"])) or {}
            self.assertGreaterEqual(pool_stats.get(p["id"], {}).get("minutes", 0), mine.get("minutes", 0))   # his matches count
            expected = G.season_change(old["overall"], old["age"], pool_stats.get(p["id"]), "E", FixedRandom(0.99))
            with self.subTest(player=p["name"]):
                self.assertAlmostEqual(p["overall"], round(expected["new"], 1))       # age + performance + division (E: 0)
                self.assertEqual(p["age"], old["age"] + 1)                            # a year older
                self.assertEqual(self.sql("SELECT overall, age FROM players WHERE id = ?", p["id"]),
                                 [(p["overall"], p["age"])])                          # v6-C8c: the pool's player changed
                self.assertEqual(p["season_change"], round(p["overall"] - old["overall"], 1))
        self.assertTrue(any(p["season_change"] > 0 for p in after["players"]))
        notes = c.get("/api/notifications").get_json()
        self.assertTrue(notes[0]["text"].startswith(("Season over!", "Champions!")))  # the season message stays the newest
        texts = [n["text"] for n in notes]
        self.assertTrue(any(t.startswith(f"{veteran['name']} (46) retired at the end of the season.") for t in texts))
        self.assertTrue(any(t.startswith("Season development (Division E)") for t in texts))
        once = self.sql("SELECT id, overall, age FROM players ORDER BY id")
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        LeagueService(conn)._finish_if_done(league_id)                       # a second finish does nothing
        conn.commit()
        conn.close()
        self.assertEqual(self.sql("SELECT id, overall, age FROM players ORDER BY id"), once)
        self.assertEqual(int(self.sql("SELECT value FROM meta WHERE key = 'pool_season'")[0][0]), season + 1)   # once


# ------------------------------------------------------------------------------------------------- Part 5: friendlies
class Friendlies(WithApp):
    def team(self, league=False):
        c = self.client(squad=True, league=league)
        self.assertEqual(c.put("/api/lineup", json={"formation": "4-3-3"}).status_code, 200)
        return c

    def test_only_bots_are_offered(self):
        c = self.team()
        other = self.team()                                                  # another manager exists
        data = c.get("/api/friendlies/opponents").get_json()
        offered = [o for d in data["divisions"] for o in d["opponents"]]
        clubs = {r[0]: r[1] for r in self.sql("SELECT id, name FROM teams")}
        self.assertEqual(len(offered), 681)
        self.assertTrue(all(o["is_bot"] and clubs.get(o["id"]) == o["name"] for o in offered))
        managers = {r[0] for r in self.sql("SELECT club_name FROM users")}
        self.assertFalse(managers & {o["name"] for o in offered})            # no manager's club is ever offered
        self.assertEqual([d["division"] for d in data["divisions"]], ["A", "B", "C", "D", "E"])
        self.assertEqual(data["your_division"], "E")
        self.assertEqual(other.post("/api/friendlies", json={"user_id": c.user_id}).status_code, 400)  # no other way in

    def test_a_friendly_is_stored_and_leaves_the_league_unchanged(self):
        c = self.team(league=True)
        league = c.get("/api/league").get_json()
        nf = league["next_fixture"]
        c.post(f"/api/fixtures/{nf['id']}/play", json={})                   # one league match played
        before = c.get("/api/league").get_json()
        squad_before = self.sql("SELECT player_id, growth, aged FROM squad_players WHERE user_id = ? ORDER BY player_id", c.user_id)
        opponents = c.get("/api/friendlies/opponents").get_json()["divisions"]
        bot = opponents[0]["opponents"][0]                                  # a bot from another division (A)
        r = c.post("/api/friendlies", json={"bot_team_id": bot["id"]})
        self.assertEqual(r.status_code, 201)
        played = r.get_json()
        stored = c.get(f"/api/friendlies/{played['friendly_id']}").get_json()
        self.assertEqual((stored["events"], stored["score"], stored["seed"]), (played["events"], played["score"], played["seed"]))
        self.assertEqual(self.sql("SELECT user_id, bot_team_id, seed FROM friendlies WHERE id = ?", played["friendly_id"]),
                         [(c.user_id, bot["id"], played["seed"])])
        self.assertEqual(stored["meta"]["friendly"]["division"], "A")
        history = c.get("/api/friendlies").get_json()
        self.assertEqual((history["friendlies"][0]["id"], history["friendlies"][0]["tag"]), (played["friendly_id"], "Friendly"))
        matches = c.get("/api/messages?group=matches").get_json()["messages"]
        self.assertEqual((matches[0]["kind"], matches[0]["href"]), ("friendly", f"match.html?friendly={played['friendly_id']}"))
        self.assertTrue(matches[0]["text"].startswith("Friendly: you "))
        after = c.get("/api/league").get_json()
        for key in ("standings", "fixtures", "next_fixture"):
            self.assertEqual(after[key], before[key], key)                   # the table and fixtures are untouched
        self.assertEqual(after["league"]["my_played"], before["league"]["my_played"])
        self.assertEqual(self.sql("SELECT player_id, growth, aged FROM squad_players WHERE user_id = ? ORDER BY player_id",
                                  c.user_id), squad_before)                 # no growth, no ageing
        self.assertEqual(self.sql("SELECT COUNT(*) FROM season_records WHERE user_id = ?", c.user_id), [(0,)])
        self.assertEqual(c.get("/api/achievements").get_json()["summary"]["played"], 0)

    def test_the_daily_limit_holds(self):
        c = self.team()
        bot = c.get("/api/friendlies/opponents").get_json()["divisions"][4]["opponents"][0]
        for _ in range(config.FRIENDLY_PER_DAY):
            self.assertEqual(c.post("/api/friendlies", json={"bot_team_id": bot["id"]}).status_code, 201)
        r = c.post("/api/friendlies", json={"bot_team_id": bot["id"]})
        self.assertEqual(r.status_code, 429)
        self.assertIn(f"{config.FRIENDLY_PER_DAY} friendlies today", r.get_json()["error"])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM friendlies WHERE user_id = ?", c.user_id), [(config.FRIENDLY_PER_DAY,)])
        self.assertEqual(c.get("/api/friendlies").get_json()["left_today"], 0)
        conn = sqlite3.connect(self.db)                                       # yesterday's friendlies do not count
        conn.execute("UPDATE friendlies SET created_at = datetime('now', '-1 day') WHERE user_id = ?", (c.user_id,))
        conn.commit()
        conn.close()
        self.assertEqual(c.post("/api/friendlies", json={"bot_team_id": bot["id"]}).status_code, 201)
        self.assertEqual(self.team().post("/api/friendlies", json={"bot_team_id": bot["id"]}).status_code, 201)  # per manager

    def test_a_friendly_needs_the_team_made_and_a_real_bot(self):
        c = self.client(squad=True)                                          # complete squad, no saved lineup
        bot_id = self.sql("SELECT id FROM teams ORDER BY id LIMIT 1")[0][0]
        r = c.post("/api/friendlies", json={"bot_team_id": bot_id})
        self.assertEqual((r.status_code, r.get_json()["error"]), (409, "Build your team first: a complete squad and a saved lineup"))
        c.put("/api/lineup", json={"formation": "4-3-3"})
        self.assertEqual(c.post("/api/friendlies", json={"bot_team_id": 99999999}).status_code, 404)
        self.assertEqual(c.post("/api/friendlies", json={"bot_team_id": str(bot_id)}).status_code, 400)
        self.assertEqual(c.post("/api/friendlies", json={"bot_team_id": bot_id, "seed": 4}).status_code, 400)
        mine = c.post("/api/friendlies", json={"bot_team_id": bot_id}).get_json()["friendly_id"]
        self.assertEqual(self.client().get(f"/api/friendlies/{mine}").status_code, 404)   # someone else's: not found


# ------------------------------------------------------------------------------------------------- Part 1: championships
class ChampionshipsRemoved(WithApp):
    def test_the_championship_routes_and_pages_return_404(self):
        c = self.client(squad=True)
        for method, path in (("get", "/api/championships"), ("post", "/api/championships"), ("post", "/api/championships/preview"),
                             ("get", "/api/championships/1"), ("post", "/api/championships/1/start"),
                             ("post", "/api/championships/1/play-next"), ("get", "/api/championships/1/projection"),
                             ("post", "/api/championships/1/projection"), ("post", "/api/championships/1/projection/cancel"),
                             ("get", "/championships.html"), ("get", "/js/championships.js")):
            with self.subTest(path=path):
                r = getattr(c, method)(path, json={}) if method == "post" else c.get(path)
                self.assertEqual(r.status_code, 404)

    def add_old_championship(self, user_id, status="active"):
        conn = sqlite3.connect(self.db)
        league_id = conn.execute("INSERT INTO fantasy_leagues(name, tier, status, kind) VALUES ('Old Cup', 'Custom', ?, "
                                 "'championship')", (status,)).lastrowid
        me = conn.execute("INSERT INTO league_members(league_id, user_id, display_name) VALUES (?, ?, 'Me')",
                          (league_id, user_id)).lastrowid
        bot = conn.execute("INSERT INTO league_members(league_id, bot_team_id, display_name) VALUES (?, 1, 'Bot')",
                           (league_id,)).lastrowid
        fixture = conn.execute("INSERT INTO fixtures(league_id, matchday, home_member_id, away_member_id) VALUES (?, 1, ?, ?)",
                               (league_id, me, bot)).lastrowid
        conn.commit()
        conn.close()
        return league_id, fixture

    def test_the_squad_lock_does_not_depend_on_championships(self):
        c = self.client(squad=True)
        league_id, fixture = self.add_old_championship(c.user_id)            # an unfinished championship from before
        player = c.get("/api/squad").get_json()["players"][0]
        self.assertFalse(c.get("/api/squad").get_json()["locked"])
        self.assertEqual(c.post("/api/squad/sell", json={"player_id": player["id"]}).status_code, 200)   # not locked
        self.assertEqual(c.post("/api/squad/buy", json={"player_id": player["id"]}).status_code, 200)
        self.assertEqual(c.post("/api/league/join", json={}).status_code, 200)                         # a league locks it
        self.assertTrue(c.get("/api/squad").get_json()["locked"])
        finish_league(self.db, c.user_id)
        self.assertFalse(c.get("/api/squad").get_json()["locked"])
        # the old rows stay in the database, hidden
        self.assertEqual(self.sql("SELECT kind, status FROM fantasy_leagues WHERE id = ?", league_id), [("championship", "active")])
        self.assertEqual(c.get(f"/api/fixtures/{fixture}").status_code, 404)
        self.assertEqual(c.post(f"/api/fixtures/{fixture}/play", json={}).status_code, 404)
        self.assertEqual(c.post(f"/api/fixtures/{fixture}/live/start", json={}).status_code, 404)
        self.assertNotEqual(c.get("/api/league").get_json()["league"]["id"], league_id)


# ------------------------------------------------------------------------------------------------- Part 6: schema 10
def structure(conn):
    """Every table's columns (name, type, not null, default, primary key, in order) and every index."""
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                         "ORDER BY name")]
    return {"tables": {t: [tuple(r)[1:] for r in conn.execute(f"PRAGMA table_info({t})")] for t in tables},
            "indexes": sorted(tuple(r) for r in conn.execute("SELECT name, tbl_name FROM sqlite_master WHERE type = 'index' "
                                                             "AND name NOT LIKE 'sqlite_%'"))}


class SchemaTen(unittest.TestCase):
    TABLES = ("users", "squad_players", "lineups", "fantasy_leagues", "league_members", "fixtures", "season_records",
              "championships", "notifications", "email_settings", "recruitment_shortlist", "live_matches", "tactical_decisions")

    def build(self, tmp):
        """A database with accounts, squads, lineups, a finished league season, an old championship and messages."""
        from backend.db.seed_from_csv import seed_database
        from backend.main import create_app
        db = Path(tmp) / "v9.db"
        seed_database(config.PLAYERS_CSV, db)
        app = create_app(db_path=db, auto_seed=False)
        c = app.test_client()
        c.post("/api/auth/register", json={"username": "v9coach", "password": "secret1", "club_name": "Nine FC"})
        from backend.services.squad_service import SQUAD_RULES
        for role, n in SQUAD_RULES.items():
            have, off = 0, 0
            while have < n:
                for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                    if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                        have += 1
                off += 40
        c.put("/api/lineup", json={"formation": "4-4-2"})
        c.post("/api/league/join", json={})
        c.post("/api/league/start", json={})
        while (nf := c.get("/api/league").get_json()["next_fixture"]):
            c.post(f"/api/fixtures/{nf['id']}/play", json={})
        return db

    def as_v9(self, db, version=9):
        """Back to a real version-9 file: no v10 columns or tables, old-style season records (tier only)."""
        conn = sqlite3.connect(db)
        conn.execute("UPDATE season_records SET tier = 'Pro', league_name = 'Pro League #1'")
        conn.execute("UPDATE fantasy_leagues SET tier = 'Pro', name = 'Pro League #1' WHERE kind = 'league'")
        uid = conn.execute("SELECT id FROM users").fetchone()[0]
        cid = conn.execute("INSERT INTO fantasy_leagues(name, tier, status, kind) VALUES ('Cup', 'Custom', 'active', "
                           "'championship')").lastrowid
        conn.execute("INSERT INTO championships(league_id, creator_id, legs, points_win, points_draw, points_loss, tiebreakers, seed)"
                     " VALUES (?, ?, 1, 3, 1, 0, '[\"goal_difference\", \"name\"]', 5)", (cid, uid))
        conn.execute("INSERT INTO email_settings(user_id, address, season_over) VALUES (?, 'coach@example.com', 1)", (uid,))
        conn.execute("INSERT INTO recruitment_shortlist(user_id, player_id, note) VALUES (?, 1, 'watch')", (uid,))
        from tests.test_c8c import as_v11
        as_v11(conn)                                                         # v6-C8c: the v12 columns and table
        conn.executescript("DROP INDEX idx_friendlies_user; DROP TABLE friendlies; "
                           "ALTER TABLE season_records DROP COLUMN rating_at_season_start; "      # v6-C8b: the v11 column
                           "ALTER TABLE season_records DROP COLUMN division; ALTER TABLE squad_players DROP COLUMN growth; "
                           "ALTER TABLE squad_players DROP COLUMN aged;")
        if version == 8:
            conn.execute("DROP TABLE email_settings")
        conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(version),))
        conn.commit()
        if version == 9:                                                     # the same tables, columns and indexes
            real = sqlite3.connect(":memory:")                               # as a file made by build v6-C7b
            objects = json.loads((Path(__file__).parent / "fixtures" / "schema_v6C7b.json").read_text())["objects"]
            for kind in ("table", "index"):
                for type_, _name, _tbl, sql in objects:
                    if type_ == kind and sql:
                        real.execute(sql)
            self.assertEqual(structure(conn), structure(real))
            real.close()
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in self.TABLES
                  if conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (t,)).fetchone()}
        counts["championship rows"] = conn.execute("SELECT COUNT(*) FROM fantasy_leagues WHERE kind = 'championship'").fetchone()[0]
        conn.close()
        return counts

    def test_a_version_9_database_is_upgraded_in_place_and_keeps_everything(self):
        from backend.db.database import SCHEMA_VERSION, migrate, schema_version
        from backend.main import create_app
        self.assertEqual(SCHEMA_VERSION, 12)                               # v6-C8c: schema 12
        with tempfile.TemporaryDirectory() as tmp:
            db = self.build(tmp)
            before = self.as_v9(db)
            self.assertGreater(before["season_records"], 0)
            self.assertEqual((before["lineups"], before["championship rows"], before["email_settings"]), (1, 1, 1))
            steps = migrate(db)
            self.assertEqual([s for s in steps if s.startswith("9->10")], [steps[-3]])
            self.assertTrue(steps[-2].startswith("10->11"))                    # v6-C8b: then 10 -> 11
            self.assertTrue(steps[-1].startswith("11->12"))                    # v6-C8c: then 11 -> 12
            conn = sqlite3.connect(db)
            self.assertEqual(schema_version(conn), 12)
            after = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in self.TABLES}
            after["championship rows"] = conn.execute("SELECT COUNT(*) FROM fantasy_leagues WHERE kind = 'championship'").fetchone()[0]
            self.assertEqual(after, before)                                  # every row kept
            self.assertEqual(conn.execute("SELECT tier, division FROM season_records").fetchall(), [("Pro", None)])
            self.assertEqual(conn.execute("SELECT SUM(growth), SUM(aged) FROM squad_players").fetchone(), (0.0, 0))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM friendlies").fetchone()[0], 0)
            conn.close()
            self.assertEqual(migrate(db), [])                               # running it again changes nothing
            c = create_app(db_path=db, auto_seed=True).test_client()
            self.assertEqual(c.post("/api/auth/login", json={"username": "v9coach", "password": "secret1"}).status_code, 200)
            h = c.get("/api/achievements").get_json()
            self.assertEqual(h["summary"]["seasons"], 1)
            self.assertEqual(h["seasons"][0]["tier"], "Pro")                 # shown as it was
            self.assertEqual(c.get("/api/league").get_json()["league"]["division_name"], "Pro tier")
            new = c.post("/api/league/new-season", json={}).get_json()["league"]
            self.assertTrue(new["name"].startswith("Division E, League "))
            self.assertIsNone(new["move"])                                   # no division last season: no move
            self.assertEqual(c.get("/api/squad").get_json()["complete"], True)

    def test_a_version_8_database_is_upgraded_to_10(self):
        """Replaces the schema-9 test (SchemaNine in test_c7.py): 8 -> 9 -> 10 in one start."""
        from backend.db.database import migrate, schema_version
        with tempfile.TemporaryDirectory() as tmp:
            db = self.build(tmp)
            before = self.as_v9(db, version=8)
            self.assertNotIn("email_settings", before)
            steps = migrate(db)
            self.assertEqual([s[:5] for s in steps], ["8->9:", "9->10", "10->1", "11->1"])   # v6-C8c: and 11 -> 12
            conn = sqlite3.connect(db)
            self.assertEqual(schema_version(conn), 12)
            for table, n in before.items():
                if table != "championship rows":
                    self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], n, table)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM email_settings").fetchone()[0], 0)   # created, unused
            conn.close()


if __name__ == "__main__":
    unittest.main()
