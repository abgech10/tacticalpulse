"""
Live coaching for league fixtures (v6, slice A).

Stateless server: the live_matches row stores only the seed, a snapshot of both sides at kickoff
(`setup`) and the decisions so far. Every request rebuilds the match from those and replays it to
the current pause, so a refresh resumes exactly where the coach left off and responses never
contain events after the pause.
"""
from __future__ import annotations

import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from backend import coaching as C
from backend.db.database import fit_thresholds
from backend import engine as E
from backend.engine import build_match
from backend.services.errors import Conflict, Forbidden, NotFound

LIVE_TIMEOUT_MINUTES = 30   # GUESS: an untouched live match is finished with "keep as is" after this long


class LiveService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ------------------------------------------------------------- helpers
    def _league(self):
        from backend.services.league_service import LeagueService
        return LeagueService(self.conn)

    def _row(self, fixture_id: int):
        return self.conn.execute("SELECT * FROM live_matches WHERE fixture_id = ?", (fixture_id,)).fetchone()

    def _fixture(self, fixture_id: int):
        f = self.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
        if f is None:
            raise NotFound("Fixture not found")
        return f

    def _rebuild(self, row):
        """The match replayed to its current pause: (match, pause or None at full time, decisions)."""
        setup = json.loads(row["setup"])
        decisions = json.loads(row["decisions"])
        match = build_match(setup["home"], setup["away"], setup["referee"], row["seed"],
                            home_tactics=setup["home_tactics"], away_tactics=setup["away_tactics"],
                            fit_thresholds=fit_thresholds(self.conn))
        match._ran = True
        # apply each decision at its minute and stop right there: the pause check resumes from that minute
        for d in decisions:
            match.run_until(d["minute"])
            match.apply_decision(d["minute"], d["side"], d["change"])
        pause = C.next_pause(match, row["side"], decisions)
        return match, pause, decisions

    def block_if_live(self, fixture_id: int) -> None:
        row = self._row(fixture_id)
        if row and row["status"] == "running":
            if self._stale(row):
                self._auto_resolve(row)
            else:
                raise Conflict("This match is being coached live")

    def _stale(self, row) -> bool:
        updated = datetime.strptime(row["updated_at"], "%Y-%m-%d %H:%M:%S")
        now = datetime.now(timezone.utc).replace(tzinfo=None)      # SQLite CURRENT_TIMESTAMP is UTC
        return now - updated > timedelta(minutes=LIVE_TIMEOUT_MINUTES)

    # ------------------------------------------------------------- endpoints
    def start(self, fixture_id: int, user_id: int) -> Dict[str, Any]:
        row = self._row(fixture_id)
        if row and row["status"] == "running":
            if row["user_id"] != user_id:
                raise Conflict("The other manager is coaching this match live")
            return self.state(fixture_id, user_id)          # already started: resume
        fixture, member = self._league().check_playable(fixture_id, user_id)
        side = "home" if member["id"] == fixture["home_member_id"] else "away"
        seed = random.SystemRandom().randint(1, 10_000_000)           # fixed now, never re-rolled
        setup = self._league().setup(fixture, seed)
        self.conn.execute("INSERT OR REPLACE INTO live_matches(fixture_id, user_id, side, seed, referee_id, decisions, "
                          "status, setup) VALUES (?, ?, ?, ?, ?, '[]', 'running', ?)",
                          (fixture_id, user_id, side, seed, setup["referee"]["id"], json.dumps(setup)))
        self.conn.commit()
        return self.state(fixture_id, user_id)

    def state(self, fixture_id: int, user_id: int) -> Dict[str, Any]:
        row = self._row(fixture_id)
        if row is None:
            raise NotFound("This match is not being coached live")
        if row["user_id"] != user_id:
            raise Forbidden("Only the manager who started this live match can see it")
        if row["status"] == "running" and self._stale(row):
            self._auto_resolve(row)
            row = self._row(fixture_id)
        if row["status"] != "running":
            return self._finished_view(row)
        match, pause, decisions = self._rebuild(row)
        if pause is None:
            return self._finish(row, match, decisions)
        self._note_pause(row, match, pause)
        return self._paused_view(row, match, pause, decisions)

    # ------------------------------------------------------------- live messages (v6-C7)
    def _note_pause(self, row, match, pause) -> None:
        """One 'live' message per pause that waits for the coach (Messages > Live). Read once answered or opened."""
        link = f"live.html?fixture={row['fixture_id']}&minute={pause['minute']}"
        if self.conn.execute("SELECT 1 FROM notifications WHERE user_id = ? AND kind = 'live' AND link = ?",
                             (row["user_id"], link)).fetchone():
            return                                       # already noted: a refresh or a poll writes nothing
        team = C.team_of(match, row["side"])
        sf, sa = C.score(match, row["side"])
        text = (f"Your live match against {match.other(team).name} is paused at {pause['minute']}' ({sf}-{sa}) "
                "and waits for your decision.")
        self.conn.execute(
            "INSERT INTO notifications(user_id, kind, text, link) SELECT ?, 'live', ?, ? WHERE NOT EXISTS "
            "(SELECT 1 FROM notifications WHERE user_id = ? AND kind = 'live' AND link = ?)",
            (row["user_id"], text, link, row["user_id"], link))
        self.conn.commit()

    def _answered(self, fixture_id: int, user_id: int) -> None:
        """Pauses of this live match that were answered (or the match is over): their messages are read."""
        self.conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ? AND kind = 'live' AND is_read = 0 "
                          "AND link LIKE ?", (user_id, f"live.html?fixture={fixture_id}&%"))

    def decide(self, fixture_id: int, user_id: int, option_id: str, minute: Optional[int] = None,
               pick: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """Judge and apply the coach's choice at the current pause.

        v6-C7b: option "change" is the coach's own substitution, `pick` = {"out": name, "in": name}. It is checked by
        coaching.change_option (limit, eligibility, same line), joins the assistant's options for this one evaluation
        and is judged, stored and applied exactly like them. For the compare-and-swap, the same option means the same
        pair of players.

        The slow part (replaying every option) runs without holding a write lock. The write is one
        short compare-and-swap: the decision list is replaced only if it is still exactly what was read,
        and the decision-log row is inserted in the same transaction. A second request for the same
        pause loses the swap: same option -> the stored verdict is returned (idempotent, no new row);
        different option -> 409. A unique index on the log is the last line of defence.

        `minute` (chunk 6B fix) is the pause the coach answers, as the page sends it. A request that arrives after
        that pause was decided by another request would otherwise be applied to the NEXT pause, a decision the coach
        never saw; with the minute it gets the stored verdict (same option) or 409, like any request for a decided
        pause. Without the minute the behaviour is the one before."""
        row = self._row(fixture_id)
        if row is None:
            raise NotFound("This match is not being coached live")
        if row["user_id"] != user_id:
            raise Forbidden("Only the manager who started this live match can decide")
        if row["status"] != "running":
            raise Conflict("This match is already finished")
        read_decisions = row["decisions"]                         # exact JSON text, the swap compares against it
        match, pause, decisions = self._rebuild(row)
        if minute is not None and (pause is None or pause["minute"] != minute):
            already = self._already_decided(fixture_id, user_id, minute, option_id, pick)   # other option: 409
            if already is not None:
                return already
            raise Conflict("That pause is not the current one")
        if pause is None:
            return self._finish(row, match, decisions)
        options = C.options_for(match, row["side"])
        if option_id == "change":                                   # v6-C7b: the coach's own substitution
            chosen = C.change_option(match, row["side"], (pick or {}).get("out"), (pick or {}).get("in"))
            options = options + [chosen]
        else:
            chosen = next((o for o in options if o["id"] == option_id), None)
        if chosen is None:
            already = self._already_decided(fixture_id, user_id, pause["minute"], option_id)
            if already is not None:
                return already
            raise ValueError("That option is not available at this pause")
        evaluation = C.evaluate(match, row["side"], options, chosen=option_id)
        v = C.verdict(evaluation, option_id)
        change = dict(chosen["change"])
        from backend.engine import DECISION_MOMENTUM_ENABLED
        if DECISION_MOMENTUM_ENABLED and v["momentum"]:
            change["momentum"] = v["momentum"]
        team = C.team_of(match, row["side"])
        sf, sa = C.score(match, row["side"])
        record = {"minute": pause["minute"], "side": row["side"], "change": change, "option_id": option_id,
                  "label": chosen["label"], "reason_for_pause": pause["reason"], "score": [sf, sa],
                  "call": v["call"], "reason": v["reason"], "message": v["message"], "momentum": v["momentum"],
                  "best": v["best"], "best_label": v["best_label"], "momentum_minutes": E.MOMENTUM_MINUTES,
                  "runs": v["runs"]}
        if option_id == "change":
            record["players"] = chosen["players"]                  # who came off and who came on
        before = match.tactics[team].to_dict()
        after = change.get("tactics", before)
        opp_style = match.styles.get(match.other(team), "balanced")
        new_decisions = json.dumps(decisions + [record])
        try:
            cur = self.conn.execute("UPDATE live_matches SET decisions = ?, updated_at = CURRENT_TIMESTAMP "
                                    "WHERE fixture_id = ? AND status = 'running' AND decisions = ?",
                                    (new_decisions, fixture_id, read_decisions))
            if cur.rowcount != 1:
                self.conn.rollback()
                already = self._already_decided(fixture_id, user_id, pause["minute"], option_id, pick)
                if already is not None:
                    return already
                raise Conflict("This pause was already decided")
            self.conn.execute(
                "INSERT INTO tactical_decisions(user_id, fixture_id, phase, minute, score_for, score_against, tactics_before, "
                "tactics_after, opponent_style, options_offered, option_chosen, followed_assistant, evaluation, momentum) "
                "VALUES (?, ?, 'live', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, fixture_id, pause["minute"], sf, sa, json.dumps(before), json.dumps(after), opp_style,
                 json.dumps([{"id": o["id"], "label": o["label"], "change": o["change"]} for o in options]), option_id,
                 int(option_id == evaluation["best"] and option_id != "change"),   # the coach's own pick is not the assistant's
                 json.dumps(evaluation), v["momentum"]))
            self._answered(fixture_id, user_id)            # v6-C7: the live message of this pause is done
            self.conn.commit()
        except sqlite3.IntegrityError:
            self.conn.rollback()
            already = self._already_decided(fixture_id, user_id, pause["minute"], option_id, pick)
            if already is not None:
                return already
            raise Conflict("This pause was already decided")
        return {**self.state(fixture_id, user_id), "verdict": record}

    def _already_decided(self, fixture_id: int, user_id: int, minute: int, option_id: str,
                         pick: Optional[Dict[str, str]] = None):
        """If this pause has been decided by another request: the stored verdict for the same option, else 409.
        For "Change a player" the same option means the same two players."""
        row = self._row(fixture_id)
        stored = next((d for d in json.loads(row["decisions"]) if d["minute"] == minute), None) if row else None
        if stored is None:
            return None
        if stored["option_id"] != option_id:
            raise Conflict("This pause was already decided")
        if option_id == "change":
            pair = (stored.get("change") or {}).get("substitution") or {}
            asked = {k: str((pick or {}).get(k) or "").strip() for k in ("out", "in")}
            if (pair.get("out"), pair.get("in")) != (asked["out"], asked["in"]):
                raise Conflict("This pause was already decided with another change")
        return {**self.state(fixture_id, user_id), "verdict": stored}

    # ------------------------------------------------------------- views
    def _common(self, row, match, decisions) -> Dict[str, Any]:
        side = row["side"]
        mom = {s: round(match.momentum_at(C.team_of(match, s), match.minute + 1), 3) for s in ("home", "away")}
        return {"fixture_id": row["fixture_id"], "side": side, "minute": match.minute,
                "teams": {"home": match.home.name, "away": match.away.name},
                "score": {"home": match.home.score, "away": match.away.score},
                "possession": {"home": round(match.possession[match.home], 2), "away": round(match.possession[match.away], 2)},
                "momentum": mom, "events": match.events, "decisions": decisions,
                "tactics": match.tactics[C.team_of(match, side)].to_dict()}

    def _paused_view(self, row, match, pause, decisions) -> Dict[str, Any]:
        options = C.options_for(match, row["side"])
        return {**self._common(row, match, decisions), "status": "paused",
                "pause": {"minute": pause["minute"], "reason": pause["reason"],
                          "situation": C.situation(match, row["side"], pause["reason"]),
                          "options": [{k: o[k] for k in ("id", "label", "detail", "preview")} for o in options],
                          "why_fewer": options[0].get("why_fewer"),
                          "change": C.change_picker(match, row["side"])}}            # v6-C7b: "Change a player"

    def _finish(self, row, match, decisions) -> Dict[str, Any]:
        """Full time: store the result exactly like an instant match, plus the decisions and their verdicts."""
        match.run_until(match.MINUTES)
        result = match.result()
        result["decisions"] = decisions
        result["live"] = {"coached_by": row["side"]}
        # v6-C7b: the coach's own changes also appear in "Tactics impact" (after the engine's lines)
        result["tactics_impact"][row["side"]] = (result["tactics_impact"][row["side"]]
                                                 + C.change_impact(match, row["side"], decisions))
        fixture = self._fixture(row["fixture_id"])
        setup = json.loads(row["setup"])
        league = self._league()
        if fixture["status"] != "played":
            league.log_pre_match(fixture, setup, result)            # rolled back if the store loses the race
            league.store_result(fixture, result, row["seed"], setup)
            league.after_match(fixture)
        self.conn.execute("UPDATE live_matches SET status = 'finished', updated_at = CURRENT_TIMESTAMP WHERE fixture_id = ?",
                          (row["fixture_id"],))
        self._answered(row["fixture_id"], row["user_id"])
        self.conn.commit()
        return {**self._common(row, match, decisions), "status": "finished", "report": result}

    def _finished_view(self, row) -> Dict[str, Any]:
        fixture = self._fixture(row["fixture_id"])
        result = json.loads(fixture["result_json"]) if fixture["result_json"] else {}
        return {"fixture_id": row["fixture_id"], "side": row["side"], "status": row["status"] if row["status"] != "running" else "finished",
                "minute": 90, "teams": {s: result.get("teams", {}).get(s, {}).get("name") for s in ("home", "away")},
                "score": result.get("score"), "events": result.get("events", []),
                "decisions": result.get("decisions", json.loads(row["decisions"])), "report": result}

    def _auto_resolve(self, row) -> None:
        """An abandoned live match: every remaining pause is answered with 'keep as is' (no evaluation, no momentum)."""
        match, pause, decisions = self._rebuild(row)
        while pause is not None:
            decisions.append({"minute": pause["minute"], "side": row["side"], "change": {}, "option_id": "keep",
                              "label": "Keep as is", "reason_for_pause": pause["reason"], "call": "auto",
                              "reason": "No answer in time: the assistant kept the plan.", "message": "", "momentum": 0})
            match.apply_decision(pause["minute"], row["side"], {})
            pause = C.next_pause(match, row["side"], decisions)
        self.conn.execute("UPDATE live_matches SET decisions = ? WHERE fixture_id = ?", (json.dumps(decisions), row["fixture_id"]))
        self._finish(self._row(row["fixture_id"]), match, decisions)
        self.conn.execute("UPDATE live_matches SET status = 'abandoned' WHERE fixture_id = ?", (row["fixture_id"],))
        self.conn.commit()
