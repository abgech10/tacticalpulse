"""Engine tests. Run:  python -m unittest discover -s tests -t .   (or: pytest)"""
import unittest

from backend import engine as E


class ScriptedRNG:
    """Returns the given numbers in order; fails loudly if the engine draws more."""
    def __init__(self, values):
        self.values = list(values)

    def random(self):
        if not self.values:
            raise AssertionError("engine drew a random number that the test did not expect")
        return self.values.pop(0)


def player(name, role, rating=7.0, stamina=8.0, aggression=False, injury_prone=False,
           conduct=True, starter=True, number=1, age=24):
    return E.Player(name, age, "Testland", role, rating, stamina, aggression, injury_prone,
                    conduct, starter, number)


def make_team(name="T", formation=(4, 4, 2), rating=7.0, **overrides):
    roles = ["Goalkeeper"] + ["Defender"] * 4 + ["Midfielder"] * 4 + ["Attacker"] * 2
    starters = [player(f"{name}-{i}-{r[:3]}", r, rating, number=i + 1) for i, r in enumerate(roles)]
    bench = [player(f"{name}-B-{r[:3]}", r, rating - 1, starter=False, number=12 + i)
             for i, r in enumerate(["Goalkeeper", "Defender", "Midfielder", "Attacker"])]
    return E.Team(name, formation, starters, bench, **overrides)


def make_match(home=None, away=None, referee=None, rng=None):
    home = home or make_team("H")
    away = away or make_team("A")
    m = E.Match(home, away, referee or E.Referee(6, True), seed=1, config=E.JAVA)   # exact Java constants
    E.kickoff(home)
    E.kickoff(away)
    if rng is not None:
        m.rng = rng
    return m


class Formulas(unittest.TestCase):
    def test_pass_quality(self):
        # passer Midfielder 8.0, receiver 6.0 -> avg 7.0 -> 0.70, + 0.2 midfielder bonus = 0.90
        self.assertAlmostEqual(E.pass_quality(player("p", "Midfielder", 8), player("r", "Attacker", 6)), 0.90)

    def test_shot_quality_is_capped_at_one(self):
        # base 0.9 + 0.2 * pass(=1.0) = 1.1, + 0.2 attacker bonus -> capped at 1.0
        self.assertAlmostEqual(E.shot_quality(player("s", "Attacker", 9), player("a", "Midfielder", 7)), 1.0)

    def test_shot_quality_without_assist(self):
        # 6.0/10 = 0.6 + 0.2 attacker bonus = 0.8
        self.assertAlmostEqual(E.shot_quality(player("s", "Attacker", 6), None), 0.8)

    def test_save_chance_is_not_capped(self):
        # keeper 9.0 -> 0.9, + support 0.2 = 1.1 (the Java does not cap it)
        self.assertAlmostEqual(E.save_chance(player("g", "Goalkeeper", 9), 0.2), 1.1)

    def test_foul_severity(self):
        # aggressive + bad conduct: 0.3 * (0.4 + 0.3) = 0.21 ; impatient ref: 0.4*0.4 + 0.6*0.5 = 0.46
        p = player("b", "Defender", aggression=True, conduct=False)
        self.assertAlmostEqual(E.foul_severity(p, E.Referee(8, False), 0.5), 0.67)

    def test_card_thresholds(self):
        self.assertEqual(E.decide_card(1.21), "RED")
        self.assertEqual(E.decide_card(1.2), "YELLOW")
        self.assertEqual(E.decide_card(0.71), "YELLOW")
        self.assertIsNone(E.decide_card(0.7))

    def test_direct_red_is_unreachable_with_these_formulas(self):
        # Largest possible severity: 0.3*(0.4+0.3) + 0.4*0.4 + 0.6*1.0 = 0.97 < 1.2
        worst = player("w", "Defender", aggression=True, conduct=False)
        self.assertLess(E.foul_severity(worst, E.Referee(0, False), 1.0), 1.2)

    def test_tactical_boost(self):
        self.assertAlmostEqual(E.tactical_boost(True, 60, 40), (60 - 40) / 100 * 0.2)
        self.assertAlmostEqual(E.tactical_boost(False, 60, 40), (40 - 60) / 100 * 0.2)
        self.assertEqual(E.tactical_boost(True, 0, 0), 0.0)

    def test_injury_only_for_injury_prone_and_without_a_draw(self):
        rng = ScriptedRNG([])
        self.assertFalse(E.injury_happens(player("s", "Defender"), 0.9, rng))   # no draw consumed
        prone = player("f", "Defender", injury_prone=True)
        # severity 0.9, draw 1.0: 0.1 + 0.9*0.3 + 1.0*0.2 = 0.57 > 0.5 -> injured
        self.assertTrue(E.injury_happens(prone, 0.9, ScriptedRNG([1.0])))
        # severity 0.9, draw 0.5: 0.1 + 0.27 + 0.10 = 0.47 -> not injured
        self.assertFalse(E.injury_happens(prone, 0.9, ScriptedRNG([0.5])))
        # severity 0.7, draw 0.0: 0.1 + 0.21 + 0.0 = 0.31 -> not injured
        self.assertFalse(E.injury_happens(prone, 0.7, ScriptedRNG([0.0])))

    def test_var(self):
        strict = E.Referee(0, True)                                             # bias 1.0
        self.assertFalse(E.var_allows(strict, ScriptedRNG([0.2])))              # 0.2 < 0.5 reviewed, 0.2 < 0.5 -> no
        self.assertTrue(E.var_allows(strict, ScriptedRNG([0.8])))               # not reviewed
        lenient = E.Referee(10, True)                                           # bias 0.0
        self.assertTrue(E.var_allows(lenient, ScriptedRNG([0.1])))


class Validation(unittest.TestCase):
    def test_player_age_and_role(self):
        with self.assertRaises(ValueError):
            player("young", "Defender", age=15)
        with self.assertRaises(ValueError):
            player("odd", "Striker")

    def test_team_needs_eleven_starters(self):
        with self.assertRaises(ValueError):
            E.Team("Short", (4, 4, 2), [player("p", "Defender")] * 10, [])

    def test_ratings_are_clamped(self):
        self.assertEqual(player("hi", "Defender", rating=12).rating, 10.0)


class Cards(unittest.TestCase):
    def foul(self, m, offender, mood_draw, team):
        m.check_foul(30, offender, team)

    def test_second_yellow_sends_the_player_off_for_real(self):
        home = make_team("H")
        home.starters[1].aggression = True                       # severity = 0.12 + 0.4*0.2 + 0.6*mood
        offender = home.starters[1]
        m = make_match(home=home, referee=E.Referee(6, True), rng=ScriptedRNG([0.9, 0.9]))
        self.foul(m, offender, 0, home)                          # severity 0.12+0.08+0.54 = 0.74 -> yellow
        self.assertEqual(offender.yellow_cards, 1)
        self.assertTrue(E.eligible(offender))
        self.foul(m, offender, 0, home)                          # second yellow
        self.assertEqual(offender.yellow_cards, 2)
        self.assertTrue(offender.red_carded)
        self.assertFalse(offender.on_pitch)
        self.assertFalse(E.eligible(offender))
        types = [e["type"] for e in m.events]
        self.assertIn("SECOND_YELLOW", types)
        self.assertEqual(types.count("YELLOW_CARD"), 2)

    def test_sent_off_player_does_nothing_afterwards_and_draws_nothing(self):
        home = make_team("H")
        offender = home.starters[1]
        m = make_match(home=home, rng=ScriptedRNG([]))           # any draw would raise
        m.send_off(offender, 20)
        self.foul(m, offender, 0, home)
        self.assertEqual(m.events, [])

    def test_sent_off_player_is_never_replaced(self):
        team = make_team("H")
        m = make_match(home=team)
        out = team.starters[2]
        m.send_off(out, 25)
        self.assertFalse(E.substitute(team, out, team.bench[1], 60))
        self.assertEqual(team.substitution_count, 0)
        self.assertEqual(len(E.players_by_role(team, "Defender")), 3)     # the team plays with fewer players

    def test_red_carded_player_leaves_every_calculation(self):
        team = make_team("H")
        m = make_match(home=team)
        before = E.avg_rating(team, "Defender")
        team.starters[1].rating = 10.0
        m.send_off(team.starters[1], 10)
        self.assertLess(E.avg_rating(team, "Defender"), before + 1)
        self.assertNotIn(team.starters[1], E.formation_players(team)["Defender"])

    def test_injury_check_is_skipped_for_a_player_who_was_just_sent_off(self):
        home = make_team("H")
        offender = home.starters[1]
        offender.aggression = True
        offender.injury_prone = True
        offender.yellow_cards = 1                                # next yellow is a second yellow
        # mood 0.9 -> severity 0.74 -> yellow -> second yellow -> sent off. No further draw is allowed.
        m = make_match(home=home, rng=ScriptedRNG([0.9]))
        self.foul(m, offender, 0, home)
        self.assertTrue(offender.red_carded)
        self.assertFalse(offender.injured)
        self.assertEqual(home.substitution_count, 0)
        self.assertNotIn("INJURY", [e["type"] for e in m.events])


class Substitutions(unittest.TestCase):
    def test_substitution_swaps_players(self):
        team = make_team("H")
        make_match(home=team)
        out, inc = team.starters[1], team.bench[1]
        self.assertTrue(E.substitute(team, out, inc, 50))
        self.assertTrue(out.substituted_out and not out.on_pitch and not E.eligible(out))
        self.assertTrue(inc.on_pitch and E.eligible(inc))
        self.assertEqual(team.substitution_count, 1)
        self.assertEqual(out.minutes_played, 50)
        self.assertIs(team.starters[1], inc)

    def test_substituted_player_cannot_come_back(self):
        team = make_team("H")
        make_match(home=team)
        out, inc = team.starters[1], team.bench[1]
        E.substitute(team, out, inc, 50)
        self.assertNotIn(out, E.bench_by_role(team, "Defender"))

    def test_rules(self):
        team = make_team("H")
        self.assertFalse(E.sub_allowed(45, team))
        self.assertTrue(E.sub_allowed(46, team))
        team.substitution_count = 5
        self.assertFalse(E.sub_allowed(80, team))

    def test_substitution_pair_picks_lowest_rating_and_stamina_score(self):
        team = make_team("H")
        make_match(home=team)
        team.starters[2].rating = 3.0                            # clearly the worst defender
        out, inc = E.substitution_pair(team)
        self.assertIs(out, team.starters[2])
        self.assertEqual(inc.role, "Defender")

    def test_substitute_event_needs_all_three_conditions(self):
        home, away = make_team("H"), make_team("A")
        m = make_match(home, away, rng=ScriptedRNG([]))          # no draw may happen
        m.home_adv, m.away_adv = 100.0, 50.0                     # home is ahead -> not at a disadvantage
        m._on_substitute({"minute": 60, "team": home, "is_home": True})
        m._on_substitute({"minute": 40, "team": away, "is_home": False})   # too early
        self.assertEqual(m.events, [])


class Injuries(unittest.TestCase):
    def test_forced_substitution_when_bench_has_the_role(self):
        home = make_team("H")
        injured = home.starters[5]                               # a midfielder
        m = make_match(home=home)
        m._injure(30, injured, home)
        self.assertTrue(injured.injured and not injured.on_pitch)
        self.assertTrue(injured.substituted_out)
        self.assertEqual(home.substitution_count, 1)
        self.assertIn("SUBSTITUTION", [e["type"] for e in m.events])

    def test_team_plays_short_when_no_replacement_exists(self):
        home = make_team("H")
        home.bench = [p for p in home.bench if p.role != "Midfielder"]
        injured = home.starters[5]
        m = make_match(home=home)
        m._injure(30, injured, home)
        self.assertTrue(injured.injured and not injured.on_pitch)
        self.assertFalse(injured.substituted_out)
        self.assertEqual(home.substitution_count, 0)
        self.assertIn("NO_SUBSTITUTE", [e["type"] for e in m.events])
        self.assertEqual(len(E.players_by_role(home, "Midfielder")), 3)

    def test_minutes_are_not_double_counted_for_injured_and_replaced(self):
        home = make_team("H")
        injured = home.starters[5]
        m = make_match(home=home)
        m._injure(30, injured, home)
        self.assertEqual(injured.minutes_played, 30)


class Goals(unittest.TestCase):
    def setUp(self):
        self.home = make_team("H", rating=9.0)
        self.away = make_team("A", rating=3.0)
        self.assister = self.home.starters[5]
        self.scorer = self.home.starters[9]

    def test_allowed_goal_updates_score_scorer_and_assister(self):
        # sq = 0.9 + 0.2*pass(0.9+... capped) ... large; mid .09 ; dfn .03 -> a goal. rand draw 0.5, VAR roll 0.9 (no review)
        m = make_match(self.home, self.away, E.Referee(6, True), ScriptedRNG([0.5, 0.9]))
        m._resolve_goal(20, self.scorer, self.home, self.away, self.assister)
        self.assertEqual(self.home.score, 1)
        self.assertEqual((self.scorer.goals, self.assister.assists), (1, 1))
        self.assertEqual((self.scorer.shots, self.scorer.shots_on_target), (1, 1))
        self.assertEqual(m.events[-1]["type"], "GOAL")
        self.assertEqual(m.events[-1]["score"], {"home": 1, "away": 0})

    def test_var_disallowed_goal_does_not_count(self):
        # referee rating 0 -> bias 1.0 ; VAR roll 0.2 -> reviewed and 0.2 < 0.5 -> disallowed
        m = make_match(self.home, self.away, E.Referee(0, True), ScriptedRNG([0.5, 0.2]))
        m._resolve_goal(20, self.scorer, self.home, self.away, self.assister)
        self.assertEqual(self.home.score, 0)
        self.assertEqual((self.scorer.goals, self.assister.assists), (0, 0))
        self.assertEqual((self.scorer.shots, self.scorer.shots_on_target), (1, 1))
        self.assertEqual(m.events[-1]["type"], "DISALLOWED_GOAL")

    def test_missed_chance_is_an_off_target_shot(self):
        # weak scorer vs a very strong defence, and the scoring team is tactically dominated:
        #   shot 0.5/10 + 0.2 = 0.25 ; midfield 0.005 ; boost (0-100)/100*0.2 = -0.2 ; randomness 0*0.1-0.05
        #   chance = 0.25 + 0.005 - 0.2 - 0.05 = 0.005  <  defender resistance 10/100 = 0.10  -> miss
        home, away = make_team("H", rating=0.5), make_team("A", rating=10.0)
        scorer = home.starters[9]
        m = make_match(home, away, rng=ScriptedRNG([0.0]))       # only the randomness draw; no VAR draw
        m.home_adv, m.away_adv = 0.0, 100.0
        m._resolve_goal(20, scorer, home, away, None)
        self.assertEqual(home.score, 0)
        self.assertEqual((scorer.shots, scorer.shots_on_target), (1, 0))
        self.assertEqual(m.events[-1]["type"], "MISSED_CHANCE")

    def test_ineligible_scorer_or_assister_does_nothing(self):
        m = make_match(self.home, self.away, rng=ScriptedRNG([]))
        m.send_off(self.scorer, 10)
        m.attempt_assist(20, self.assister, self.scorer, self.home, self.away)
        self.assertEqual(m.events, [])
        self.assertEqual(self.home.score, 0)

    def test_assist_needs_pass_above_threshold(self):
        weak_home = make_team("H", rating=2.0)                   # pass quality well below 0.7
        m = make_match(weak_home, make_team("A"), rng=ScriptedRNG([0.99]))
        m.attempt_assist(20, weak_home.starters[5], weak_home.starters[9], weak_home, m.away)
        self.assertEqual(m.events[-1]["type"], "ASSIST_FAIL")


class Saves(unittest.TestCase):
    def test_save_is_recorded_and_never_changes_the_score(self):
        home, away = make_team("H", rating=5.0), make_team("A", rating=9.0)
        gk, shooter = away.starters[0], home.starters[9]
        m = make_match(home, away, rng=ScriptedRNG([0.5]))
        m.attempt_save(10, gk, shooter, away, home)
        self.assertEqual(gk.saves, 1)
        self.assertEqual((shooter.shots, shooter.shots_on_target), (1, 1))
        self.assertEqual((home.score, away.score), (0, 0))

    def test_shot_that_beats_the_keeper_still_does_not_score(self):
        home, away = make_team("H", rating=10.0), make_team("A", rating=1.0)
        gk, shooter = away.starters[0], home.starters[9]
        m = make_match(home, away, rng=ScriptedRNG([1.0]))
        m.attempt_save(10, gk, shooter, away, home)
        self.assertEqual(gk.saves, 0)
        self.assertEqual(m.events[-1]["type"], "SHOT")
        self.assertEqual((home.score, away.score), (0, 0))

    def test_ineligible_goalkeeper_does_nothing(self):
        home, away = make_team("H"), make_team("A")
        m = make_match(home, away, rng=ScriptedRNG([]))
        m.send_off(away.starters[0], 5)
        m.attempt_save(10, away.starters[0], home.starters[9], away, home)
        self.assertEqual(m.events, [])


class Lifecycle(unittest.TestCase):
    def test_same_seed_same_match(self):
        a = E.simulate_match(self._team_dict("H"), self._team_dict("A"), "balanced", seed=42)
        b = E.simulate_match(self._team_dict("H"), self._team_dict("A"), "balanced", seed=42)
        c = E.simulate_match(self._team_dict("H"), self._team_dict("A"), "balanced", seed=43)
        self.assertEqual(a, b)
        self.assertNotEqual(a["events"], c["events"])

    def test_inputs_are_not_modified(self):
        h, a = self._team_dict("H"), self._team_dict("A")
        snapshot = repr(h)
        E.simulate_match(h, a, "strict", seed=7)
        self.assertEqual(repr(h), snapshot)

    def test_progression_and_markers(self):
        r = E.simulate_match(self._team_dict("H"), self._team_dict("A"), "balanced", seed=5)
        types = [e["type"] for e in r["events"]]
        self.assertEqual(types[-2:], ["FULL_TIME", "STOPPAGE"])
        self.assertTrue(1 <= r["stoppage_minutes"] <= 9)
        self.assertEqual(types.count("TACTICAL") >= 6, True)
        minutes = [e["minute"] for e in r["events"]]
        self.assertEqual(minutes, sorted(minutes))
        self.assertTrue(max(minutes) <= 90)
        for prev, cur in zip(r["events"], r["events"][1:]):
            self.assertFalse(prev["type"] == "MINUTE" and cur["type"] == "MINUTE")
        self.assertEqual(r["score"]["home"] + r["score"]["away"],
                         sum(1 for e in r["events"] if e["type"] == "GOAL"))

    def test_run_only_once(self):
        m = make_match()
        m.run()
        with self.assertRaises(RuntimeError):
            m.run()

    def test_ineligible_players_never_act_across_200_seeds(self):
        actions = {"ASSIST", "ASSIST_FAIL", "GOAL", "DISALLOWED_GOAL", "MISSED_CHANCE", "SAVE", "SHOT", "FOUL"}
        sent_off_total = injured_total = subs_total = 0
        for seed in range(1, 201):
            home, away = make_team("H"), make_team("A")
            for t in (home, away):
                for p in t.starters:
                    p.aggression = True
                    p.injury_prone = p.role != "Goalkeeper"
            m = E.Match(home, away, E.Referee(8, False), seed)
            result = m.run()
            gone, sent_off = set(), set()
            for ev in result["events"]:
                name = ev.get("player")
                if ev["type"] in actions and name is not None:
                    self.assertNotIn(name, gone, f"seed {seed}: {name} acted after leaving ({ev})")
                if ev["type"] in ("RED_CARD", "SECOND_YELLOW", "INJURY") and name:
                    gone.add(name)
                    if ev["type"] != "INJURY":
                        sent_off.add(name)
                if ev["type"] == "SUBSTITUTION":
                    self.assertNotIn(ev["player_out"], sent_off, f"seed {seed}: sent-off player replaced")
                    self.assertNotIn(ev["player_in"], gone)
                    gone.add(ev["player_out"])
            for t in (home, away):
                everyone = t.starters + t.bench
                self.assertLessEqual(sum(1 for p in t.starters if p.on_pitch), 11)
                for p in everyone:
                    self.assertTrue(0 <= p.minutes_played <= 90, f"{p.name}: {p.minutes_played}")
                    if p.red_carded:
                        sent_off_total += 1
                        self.assertFalse(p.on_pitch)
                        self.assertFalse(p.substituted_out, "a sent-off player was substituted")
                    injured_total += 1 if p.injured else 0
                subs_total += t.substitution_count
                self.assertLessEqual(t.substitution_count, 11)
        self.assertGreater(sent_off_total, 0)      # the scenario really exercises the card logic
        self.assertGreater(injured_total, 0)
        self.assertGreater(subs_total, 0)

    @staticmethod
    def _team_dict(name):
        roles = ["Goalkeeper"] + ["Defender"] * 4 + ["Midfielder"] * 4 + ["Attacker"] * 2
        mk = lambda i, r, s: {"name": f"{name}{i}", "role": r, "rating": 6 + (i % 4), "stamina": 7,
                              "aggression": i % 3 == 0, "injury_prone": i % 4 == 0, "is_starter": s,
                              "shirt_number": i + 1}
        return {"name": name, "formation": "4-4-2", "league_strength": 7.0, "coach_rating": 7.0,
                "starters": [mk(i, r, True) for i, r in enumerate(roles)],
                "bench": [mk(20 + i, r, False) for i, r in enumerate(["Goalkeeper", "Defender", "Midfielder", "Attacker"])]}


class ActorChosenAtEventTime(unittest.TestCase):
    """The bug that made results repeat: actors were fixed at kickoff."""

    def test_java_profile_uses_whoever_holds_the_role_now(self):
        team = make_team("H")
        m = make_match(home=team)
        designated_mid, bench_mid = team.starters[5], team.bench[2]
        self.assertIs(m.pick_attackers(team)[0], designated_mid)
        E.substitute(team, designated_mid, bench_mid, 60)
        self.assertIs(m.pick_attackers(team)[0], bench_mid)       # the team can still attack

    def test_java_profile_next_defender_fouls_after_a_send_off(self):
        team = make_team("H")
        m = make_match(home=team)
        m.send_off(team.starters[1], 30)
        self.assertIs(m.pick_fouler(team), team.starters[2])

    def test_attacks_do_not_dry_up_late_in_the_match(self):
        # Original Java Main.java teams. With actors frozen at kickoff, Beta United made only
        # ~39% as many attacking moves in minutes 61-90 as in minutes 1-30 (its designated
        # midfielder got substituted). With the fix it is ~90%.
        from tests.java_main_teams import REF, away, home
        early = late = 0
        for seed in range(1, 151):
            r = E.simulate_match(home(), away(), REF, seed=seed, config="java")
            for e in r["events"]:
                if e["type"] in ("ASSIST", "ASSIST_FAIL") and e["team"] == "away":
                    early += e["minute"] <= 30
                    late += e["minute"] > 60
        self.assertGreater(late / early, 0.75)


class CalibratedProfile(unittest.TestCase):
    def match(self, rng=None):
        home, away = make_team("H"), make_team("A")
        m = E.Match(home, away, E.Referee(6, True), seed=1, config=E.CALIBRATED)
        E.kickoff(home)
        E.kickoff(away)
        if rng is not None:
            m.rng = rng
        return m

    def test_goals_spread_over_the_team_but_never_the_goalkeeper(self):
        m = self.match()
        scorers = {m.pick_attackers(m.home)[1].role for _ in range(400)}
        self.assertEqual(scorers, {"Attacker", "Midfielder", "Defender"})

    def test_assister_is_never_the_scorer(self):
        m = self.match()
        for _ in range(200):
            assister, scorer = m.pick_attackers(m.home)
            self.assertIsNot(assister, scorer)

    def test_ineligible_players_are_never_picked(self):
        m = self.match()
        for p in m.home.starters[1:]:
            if p.role != "Attacker":
                m.send_off(p, 10)
        for _ in range(100):
            self.assertEqual(m.pick_shooter(m.home).role, "Attacker")
            self.assertEqual(m.pick_fouler(m.home).role in ("Attacker", "Goalkeeper"), True)

    def test_booked_players_foul_less(self):
        m = self.match()
        booked = m.home.starters[1]
        booked.yellow_cards = 1
        picks = [m.pick_fouler(m.home) for _ in range(3000)]
        unbooked_defender = m.home.starters[2]
        self.assertLess(picks.count(booked), picks.count(unbooked_defender) * 0.3)

    def test_card_thresholds_follow_the_profile(self):
        c = E.CALIBRATED
        self.assertEqual(E.decide_card(c.red_threshold + 0.01, c), "RED")
        self.assertEqual(E.decide_card(c.yellow_threshold + 0.01, c), "YELLOW")
        self.assertIsNone(E.decide_card(c.yellow_threshold, c))
        self.assertLess(c.foul_threshold, c.yellow_threshold)    # not every foul is a booking any more

    def test_unsaved_shot_is_off_target_and_never_scores(self):
        home, away = make_team("H", rating=10.0), make_team("A", rating=1.0)
        m = E.Match(home, away, E.Referee(6, True), seed=1, config=E.CALIBRATED)
        E.kickoff(home); E.kickoff(away)
        m.rng = ScriptedRNG([1.0])
        m.attempt_save(10, away.starters[0], home.starters[9], away, home)
        self.assertEqual((home.starters[9].shots, home.starters[9].shots_on_target), (1, 0))
        self.assertEqual(home.score, 0)

    def test_profiles_by_name(self):
        r = E.simulate_match(Lifecycle._team_dict("H"), Lifecycle._team_dict("A"), "balanced", seed=3, config="java")
        self.assertEqual(r["engine"], "java")
        self.assertEqual(E.simulate_match(Lifecycle._team_dict("H"), Lifecycle._team_dict("A"), "balanced", seed=3)["engine"],
                         "calibrated")
        with self.assertRaises(ValueError):
            E.simulate_match(Lifecycle._team_dict("H"), Lifecycle._team_dict("A"), "balanced", seed=3, config="fifa")

    def test_java_profile_keeps_the_original_constants(self):
        j = E.JAVA
        self.assertEqual((j.attack_rate, j.defender_divisor, j.shot_noise, j.shot_cap), (1.0, 100.0, 0.1, 1.0))
        self.assertEqual((j.foul_threshold, j.yellow_threshold, j.red_threshold), (0.7, 0.7, 1.2))
        self.assertFalse(j.spread_actions)



class Stepping(unittest.TestCase):
    """Sprint 5: the match can pause between minutes without changing what happens."""

    def teams(self):
        return Lifecycle._team_dict("H"), Lifecycle._team_dict("A")

    def test_stepping_equals_running_at_once(self):
        h, a = self.teams()
        whole = E.simulate_match(h, a, "balanced", seed=11)
        m = E.build_match(h, a, "balanced", seed=11)
        for stop in (1, 30, 59, 60, 75, 90):
            m.run_until(stop)
        self.assertEqual(m.result(), whole)

    def test_minute_by_minute_returns_each_minutes_events(self):
        h, a = self.teams()
        m = E.build_match(h, a, "balanced", seed=12)
        collected = []
        while not m.finished:
            for ev in m.step_minute():
                self.assertEqual(ev["minute"], m.minute)
                collected.append(ev)
        self.assertEqual(collected, m.events)
        with self.assertRaises(RuntimeError):
            m.step_minute()

    def test_a_decision_cannot_change_the_past(self):
        h, a = self.teams()
        change = {"tactics": {"pressing": "high", "defensive_line": "high"}}
        base = E.build_match(h, a, "strict", seed=13)
        base.run_until(60)
        before = [dict(e) for e in base.events]
        decided = E.simulate_match(h, a, "strict", seed=13, decisions=[{"minute": 60, "side": "home", "change": change}])
        self.assertEqual(decided["events"][:len(before)], before)

    def test_keep_as_is_equals_instant(self):
        h, a = self.teams()
        self.assertEqual(E.simulate_match(h, a, "balanced", seed=14),
                         E.simulate_match(h, a, "balanced", seed=14, decisions=[]))

    def test_same_seed_tactics_and_decisions_give_the_same_match(self):
        h, a = self.teams()
        kwargs = dict(seed=15, home_tactics={"pressing": "high"},
                      decisions=[{"minute": 75, "side": "away", "change": {"tactics": {"defensive_line": "low"}}}])
        self.assertEqual(E.simulate_match(h, a, "balanced", **kwargs), E.simulate_match(h, a, "balanced", **kwargs))

    def test_decisions_only_between_minutes(self):
        h, a = self.teams()
        m = E.build_match(h, a, "balanced", seed=16)
        m.run_until(40)
        with self.assertRaises(ValueError):
            m.apply_decision(30, "home", {"tactics": {}})
        m.apply_decision(40, "home", {"tactics": {"pressing": "low"}})
        self.assertEqual(m.tactics[m.home].pressing, "low")
        m.run_until(90)
        with self.assertRaises(ValueError):
            m.apply_decision(90, "home", {"tactics": {}})

    def test_back_four_rule(self):
        from backend.tactics import Tactics
        t = Tactics(fullback_left="overlapping", fullback_right="inverted", cb_style="stopper")
        self.assertEqual(t.for_formation("4-3-3"), t)
        self.assertEqual(t.for_formation("3-5-2"), Tactics())
        self.assertEqual(t.for_formation((5, 3, 2)), Tactics())
        with self.assertRaises(ValueError):
            Tactics(pressing="extreme")
        with self.assertRaises(ValueError):
            Tactics.from_dict({"gegenpress": "yes"})


if __name__ == "__main__":
    unittest.main()
