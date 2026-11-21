"""JSON API for signed-in managers: accounts, squad, lineup, league, notifications."""
from __future__ import annotations

from datetime import timedelta
from functools import wraps

from flask import Blueprint, g, jsonify, request, session

from backend.services import auth_service, squad_service
from backend.services.errors import Unauthorized
from backend.services.league_service import LeagueService

bp = Blueprint("user_api", __name__, url_prefix="/api")
REMEMBER_FOR = timedelta(days=30)


def conn():
    return g.conn_factory()


@bp.before_request
def json_only_for_changes():
    # State-changing calls must be JSON. A cross-site HTML form cannot send JSON without a CORS
    # preflight, so together with the SameSite=Lax cookie this blocks CSRF.
    if request.method in ("POST", "PUT", "DELETE") and not request.is_json:
        return jsonify({"error": "Send JSON (Content-Type: application/json)"}), 415


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            raise Unauthorized("Please sign in")
        return view(*args, **kwargs)
    return wrapper


def uid() -> int:
    return int(session["user_id"])


def body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------- accounts
def _start_session(user: dict, remember: bool) -> None:
    session.clear()
    session["user_id"] = user["id"]
    session.permanent = bool(remember)          # permanent = kept for 30 days, otherwise until the browser closes


@bp.post("/auth/register")
def register():
    d = body()
    user = auth_service.register(conn(), d.get("username"), d.get("password"), d.get("club_name"))
    _start_session(user, d.get("remember", True))
    return jsonify(me_payload()), 201


@bp.post("/auth/login")
def login():
    d = body()
    user = auth_service.authenticate(conn(), d.get("username"), d.get("password"))
    _start_session(user, d.get("remember", False))
    return jsonify(me_payload())


@bp.post("/auth/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


def me_payload() -> dict:
    user = auth_service.get_user(conn(), session.get("user_id"))
    squad = squad_service.get_squad(conn(), user["id"])
    member = LeagueService(conn()).member_of(user["id"])
    from backend.services.messages import unread_total
    unread = unread_total(conn(), user["id"])           # v6-C8b: what Messages shows (hidden live pauses do not count)
    return {"user": user, "squad_complete": squad["complete"], "squad_size": len(squad["players"]),
            "league_id": member["league_id"] if member else None, "unread": unread}


@bp.get("/auth/me")
def me():
    if not session.get("user_id"):
        return jsonify({"user": None})
    try:
        return jsonify(me_payload())
    except Exception:
        session.clear()                          # e.g. the account no longer exists
        return jsonify({"user": None})


# ---------------------------------------------------------------- players and squad
@bp.get("/players")
@login_required
def players():
    a = request.args
    max_price = a.get("max_price")
    return jsonify(squad_service.search_players(
        conn(), q=a.get("q", "").strip(), role=a.get("role", ""), club=a.get("club", "").strip(),
        max_price=float(max_price) if max_price not in (None, "") else None,
        sort=a.get("sort", "rating_desc"), offset=int(a.get("offset", 0)), limit=int(a.get("limit", 40))))


@bp.get("/squad")
@login_required
def squad():
    return jsonify(squad_service.get_squad(conn(), uid()))


@bp.post("/squad/buy")
@login_required
def buy():
    return jsonify(squad_service.buy(conn(), uid(), int(body().get("player_id", 0))))


@bp.post("/squad/sell")
@login_required
def sell():
    return jsonify(squad_service.sell(conn(), uid(), int(body().get("player_id", 0))))


# ---------------------------------------------------------------- lineup
@bp.get("/lineup")
@login_required
def lineup():
    return jsonify(squad_service.get_lineup(conn(), uid()))


@bp.put("/lineup")
@login_required
def save_lineup():
    d = body()
    return jsonify(squad_service.save_lineup(conn(), uid(), d.get("formation", ""), d.get("starter_ids"), d.get("tactics"),
                                             slot_order=d.get("slot_order") is True))


@bp.post("/tactics/preview")
@login_required
def tactics_preview():
    from backend.services.tactics_service import TacticsService
    d = body()
    return jsonify(TacticsService(conn()).preview(uid(), d.get("formation") or "4-3-3", d.get("tactics") or {},
                                                   d.get("starter_ids"), slot_order=d.get("slot_order") is True))


@bp.post("/fixtures/<int:fixture_id>/live/start")
@login_required
def live_start(fixture_id: int):
    from backend.services.live_service import LiveService
    return jsonify(LiveService(conn()).start(fixture_id, uid()))


@bp.get("/fixtures/<int:fixture_id>/live")
@login_required
def live_state(fixture_id: int):
    from backend.services.live_service import LiveService
    return jsonify(LiveService(conn()).state(fixture_id, uid()))


@bp.post("/fixtures/<int:fixture_id>/live/decide")
@login_required
def live_decide(fixture_id: int):
    from backend.services.live_service import LiveService
    d = body()
    minute = d.get("minute")                     # the pause the coach answers (optional; the page sends it)
    if minute is not None and (isinstance(minute, bool) or not isinstance(minute, int)):
        raise ValueError("minute must be a whole number")
    option_id, change = str(d.get("option_id", "")), None
    if option_id == "change":                    # v6-C7b: "Change a player" names who comes off and who comes on
        raw = d.get("change")
        if not isinstance(raw, dict) or not all(isinstance(raw.get(k), str) and raw[k].strip() for k in ("out", "in")):
            raise ValueError("Choose a player to take off and a player to bring on")
        if any(len(raw[k]) > 100 for k in ("out", "in")):
            raise ValueError("A player name is too long")
        change = {"out": raw["out"].strip(), "in": raw["in"].strip()}
    return jsonify(LiveService(conn()).decide(fixture_id, uid(), option_id, minute, change))


@bp.get("/fixtures/<int:fixture_id>/scout")
@login_required
def scout(fixture_id: int):
    from backend.services.tactics_service import TacticsService
    return jsonify(TacticsService(conn()).scout(fixture_id, uid()))


# ---------------------------------------------------------------- league
@bp.get("/league")
@login_required
def league():
    return jsonify(LeagueService(conn()).view(uid()))


@bp.post("/league/join")
@login_required
def join():
    return jsonify(LeagueService(conn()).join_league(uid()))


@bp.post("/league/start")
@login_required
def start():
    svc = LeagueService(conn())
    member = svc.current_member(uid())
    if member is None:
        raise Unauthorized("Join a league first")
    return jsonify(svc.start_season(member["league_id"], uid()))


@bp.post("/league/new-season")
@login_required
def new_season():
    return jsonify(LeagueService(conn()).new_season(uid()))


@bp.get("/league/clubs/<int:member_id>")
@login_required
def league_club(member_id: int):
    """v6-C8c: a computer club of the manager's league (or his own team), with each player's change since the season
    start."""
    return jsonify(LeagueService(conn()).club_view(uid(), member_id))


@bp.get("/achievements")
@login_required
def achievements():
    return jsonify(LeagueService(conn()).achievements(uid()))


@bp.post("/fixtures/<int:fixture_id>/play")
@login_required
def play(fixture_id: int):
    return jsonify(LeagueService(conn()).play_or_stored(fixture_id, uid()))


@bp.get("/fixtures/<int:fixture_id>")
@login_required
def fixture(fixture_id: int):
    return jsonify(LeagueService(conn()).fixture_result(fixture_id, uid()))


# ---------------------------------------------------------------- notifications
@bp.get("/notifications")
@login_required
def notifications():
    from backend.services.messages import page_for
    rows = conn().execute("SELECT id, kind, text, link, is_read, created_at FROM notifications WHERE user_id = ? "
                          "ORDER BY id DESC LIMIT 30", (uid(),)).fetchall()
    return jsonify([{**dict(r), "href": page_for(r["link"])} for r in rows])


@bp.post("/notifications/read")
@login_required
def read_all():
    conn().execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (uid(),))
    conn().commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- messages, analysis, account (v6-C7)
@bp.get("/messages")
@login_required
def messages():
    from backend.services import messages as msg
    return jsonify(msg.listing(conn(), uid(), request.args.get("group")))


@bp.post("/messages/<int:message_id>/read")
@login_required
def message_read(message_id: int):
    from backend.services import messages as msg
    return jsonify(msg.mark_read(conn(), uid(), message_id))


@bp.post("/messages/read")
@login_required
def messages_read():
    from backend.services import messages as msg
    group = body().get("group")
    if group is not None and not isinstance(group, str):
        raise ValueError("group must be matches, live or news")
    return jsonify(msg.mark_group_read(conn(), uid(), group))


@bp.get("/analysis/season")
@login_required
def analysis_season():
    from backend.services.analysis_service import AnalysisService
    league_id = request.args.get("league_id")
    if league_id not in (None, "") and not str(league_id).isdigit():
        raise ValueError("league_id must be a whole number")
    return jsonify(AnalysisService(conn()).season(uid(), int(league_id) if league_id else None))


def account_payload() -> dict:
    """The club's details and its profile: division, team rating and titles per division (v6-C7d). The email
    settings are gone with email sending (v6-C7d); the email_settings table stays in the database, unused."""
    from backend import divisions as D
    user = auth_service.get_user(conn(), uid())
    user["created_at"] = conn().execute("SELECT created_at FROM users WHERE id = ?", (uid(),)).fetchone()[0]
    svc = LeagueService(conn())
    squad = squad_service.squad_rows(conn(), uid())
    rating = squad_service.squad_strength(squad) if len(squad) == squad_service.SQUAD_SIZE else None
    member = svc.member_of(uid())
    league = svc.league(member["league_id"]) if member else None
    honours = svc.achievements(uid())["summary"]
    return {"user": user, "profile": {
        "team_rating": rating, "division_by_rating": D.division_of(rating) if rating is not None else None,
        "league": ({"name": league["name"], "status": league["status"], "division": league["tier"] if D.is_division(league["tier"]) else None}
                   if league else None),
        "seasons": honours["seasons"], "titles": honours["titles"], "titles_text": honours["titles_text"],
        "title_points": honours["title_points"], "division_titles": honours["division_titles"],
        "earlier_titles": honours["earlier_titles"]}}


@bp.get("/account")
@login_required
def account():
    return jsonify(account_payload())


# ---------------------------------------------------------------- friendlies against a bot (v6-C7d, chunk 7c Part 5)
def _friendlies():
    from backend.services.friendly_service import FriendlyService
    return FriendlyService(conn())


@bp.get("/friendlies/opponents")
@login_required
def friendly_opponents():
    return jsonify(_friendlies().opponents(uid()))


@bp.get("/friendlies")
@login_required
def friendlies():
    svc = _friendlies()
    return jsonify({"friendlies": svc.history(uid(), int(request.args.get("limit", 10))), **svc.allowance(uid())})


@bp.post("/friendlies")
@login_required
def friendly_play():
    d = body()
    if set(d) - {"bot_team_id"}:
        raise ValueError("A friendly takes only the bot club to play (bot_team_id): your saved lineup and tactics "
                         "are used and the seed is new every time")
    raw = d.get("bot_team_id")
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("bot_team_id must be the id of a club (a whole number)")
    return jsonify(_friendlies().play(uid(), raw)), 201


@bp.get("/friendlies/<int:friendly_id>")
@login_required
def friendly(friendly_id: int):
    return jsonify(_friendlies().get(uid(), friendly_id))


# ---------------------------------------------------------------- Simulate: my team only (v6-C7d, chunk 7d)
@bp.get("/matches/simulate")
@login_required
def simulate_status():
    """What the Simulate button would do now, or why it is disabled."""
    from backend.services import play_service
    return jsonify(play_service.status(conn(), uid()))


@bp.post("/matches/simulate")
def simulate():
    """The Simulate button. Only "my team against a bot": the body must be an empty JSON object; a request that names
    clubs, a formation, a referee, an engine or a seed is refused with 400 (the old sandbox chose any two clubs)."""
    from backend.services import play_service
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or d:
        raise ValueError(play_service.SIMULATE_TAKES_NOTHING)
    if not session.get("user_id"):
        raise Unauthorized("Please sign in")
    return jsonify(play_service.press(conn(), uid()))
