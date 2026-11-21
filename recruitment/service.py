"""
The recruitment service (chunk 6; its own process since v6-C8). Public methods take plain values and return plain
dicts (no Flask objects); recruitment/api.py serves them over REST.

v6-C8: what belongs to the web app (a manager's budget and squad, the squad-fit check, signing) is asked of the web
app over signed HTTP (recruitment/webapp.py), once per request at most; the players and clubs come from the copy of
the web app's catalogue in recruitment.db. Everything else is unchanged.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from recruitment import store, sync
from recruitment.errors import NotFound
from recruitment.source import ScoreSource, SourceError, source_from_env

log = logging.getLogger("tfa.recruitment")

LABEL = "cross-validated model estimate"
PAGE_SIZE = 50                  # GUESS: rows per page of the list
STATUS_TIMEOUT_S = 10           # GUESS: deadline of the remote check (each check can wake the warehouse)
STATUS_CACHE_S = 300            # GUESS: how long a remote check is reused
CHECK_NOW_MIN_INTERVAL_S = 15   # from the brief: "Check now" at most once every 15 s
YOUNG_MAX_AGE = 24              # the owner's notebook filter: age under 25 ...
YOUNG_MIN_MARKET = 2_000_000    # ... market value over EUR 2,000,000, positive gap, sorted by gap
MAX_SEARCH = 60
SCATTER_MAX_POINTS = 3000       # GUESS (brief start value): above this the plot draws a deterministic sample
SIMILAR_MAX = 5                 # from the brief: up to 5 similar players ...
SIMILAR_AGE_GAP = 2             # ... same cluster, same role, age within 2 years, closest overall rating
NOTE_MAX = 200                  # from the brief: shortlist note length

PRESETS: Dict[str, Dict[str, Any]] = {
    "young": {"label": "Young talents", "max_age": YOUNG_MAX_AGE, "min_market": YOUNG_MIN_MARKET,
              "positive_gap": True, "sort": "gap", "order": "desc"},
    "all": {"label": "All players", "sort": "gap", "order": "desc"},
}
ROLES = ("Goalkeeper", "Defender", "Midfielder", "Attacker")


def clean(value: Any) -> Any:
    """JSON-safe: non-finite floats become None (NaN/Infinity are not valid JSON)."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def sentence(gap: Optional[float], typical: Optional[float]) -> str:
    if gap is None:
        return "No market price, so there is no gap to compare."
    pct = round(abs(gap))
    err = f"±{round(typical)}%" if typical is not None else None
    if pct == 0:
        return "The model value matches his market price" + (f" (typical error {err})." if err else ".")
    direction = "above" if gap > 0 else "below"
    if typical is not None and abs(gap) < typical:
        return f"The model values him {pct}% {direction} his market price, within the typical model error ({err})."
    return f"The model values him {pct}% {direction} his market price" + (f" (typical error {err})." if err else ".")


class Runtime:
    """One per app: where the scores come from, and the cached remote status."""

    def __init__(self, source_factory: Optional[Callable[[], ScoreSource]] = None,
                 clock: Callable[[], float] = time.monotonic, status_timeout: float = STATUS_TIMEOUT_S,
                 sync_timeout: float = sync.SYNC_TIMEOUT_S):
        self.source_factory = source_factory or source_from_env
        self.clock = clock
        self.status_timeout = status_timeout
        self.sync_timeout = sync_timeout
        self._cache: Dict[str, Any] = {}
        self._forced: Dict[str, float] = {}
        self._locks: Dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def source(self) -> ScoreSource:
        return self.source_factory()

    def remote_status(self, force: bool = False) -> Dict[str, Any]:
        src = self.source()
        key = src.cache_key()
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:                                    # one check at a time per source (two tabs, one wake-up)
            now = self.clock()
            cached = self._cache.get(key)
            if cached:
                age = now - cached[0]
                if not force and age < STATUS_CACHE_S:
                    return {**cached[1], "cached": True, "age_s": round(age)}
                since = now - self._forced.get(key, -1e9)
                if force and since < CHECK_NOW_MIN_INTERVAL_S:
                    return {**cached[1], "cached": True, "age_s": round(age),
                            "retry_after_s": math.ceil(CHECK_NOW_MIN_INTERVAL_S - since)}
            if force:
                self._forced[key] = now
            result = self._check(src)
            self._cache[key] = (self.clock(), result)
            return {**result, "cached": False, "age_s": 0}

    def _check(self, src: ScoreSource) -> Dict[str, Any]:
        base = {"source": src.describe(), "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        try:
            info = src.latest_version(self.status_timeout)
            return {**base, "state": "ok", "version": info.version, "scored_at": info.scored_at, "message": None,
                    "missing": []}
        except SourceError as e:
            log.warning("Recruitment status check: %s%s", e.category, f" ({e.detail})" if e.detail else "")
            return {**base, "state": e.category, "version": None, "scored_at": None, "message": e.message,
                    "missing": e.missing}


class RecruitmentService:
    def __init__(self, conn, db_path, runtime: Runtime, webapp=None):
        self.conn = conn
        self.db_path = str(db_path)
        self.runtime = runtime
        self.webapp = webapp                       # recruitment.webapp.WebApp: the squad and signing (v6-C8)
        self._squads: Dict[int, Dict[Any, Dict[str, Any]]] = {}

    # ------------------------------------------------------------- the web app's part (v6-C8)
    def _squad(self, user_id: int, fit: Optional[int] = None) -> Dict[str, Any]:
        """The manager's budget and squad from the web app: budget_left, squad_size, squad_complete, player_ids and,
        when `fit` is a player id, the squad-fit check of the web app's can_sign (the same rules and messages as
        signing). Asked once per request and player at most."""
        cached = self._squads.setdefault(user_id, {})
        if fit is None and cached:
            return next(iter(cached.values()))
        if fit not in cached:
            cached[fit] = self.webapp.squad(user_id, fit)
        return cached[fit]

    # ------------------------------------------------------------- versions and status
    def local(self) -> Optional[Dict[str, Any]]:
        v = store.current_version(self.conn)
        if v is None:
            return None
        return {"version": v["version"], "scored_at": v["scored_at"], "source": v["source"],
                "synced_at": v["synced_at"], "counts": v["counts"], "typical_error_median": v["typical_error_median"],
                "typical_error_band": v["typical_error_band"], "band_percentile": v["band_percentile"]}

    def meta(self) -> Dict[str, Any]:
        v = store.current_version(self.conn)
        return {"model_version": v["version"] if v else None, "scored_at": v["scored_at"] if v else None,
                "source": v["source"] if v else None, "synced_at": v["synced_at"] if v else None, "label": LABEL}

    @staticmethod
    def job_view(job: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if job is None:
            return None
        keys = ("id", "status", "stage", "progress", "rows_read", "version", "scored_at", "source", "error_category",
                "error_message", "summary", "started_at", "finished_at", "seconds")
        return {k: job.get(k) for k in keys}

    def status(self, force: bool = False) -> Dict[str, Any]:
        local = self.local()
        remote = self.runtime.remote_status(force)
        last = store.job(self.conn)
        update = remote["version"] is not None and (local is None or remote["version"] != local["version"])
        refused = None
        if update and last and last["status"] == "refused" and last["version"] == remote["version"]:
            refused = {"version": last["version"], "reason": last["error_message"], "at": last["finished_at"]}
        return {"local": local, "remote": remote, "update_available": update, "update_refused": refused,
                "sync": self.job_view(last)}

    def start_sync(self, user_id: Optional[int]) -> Dict[str, Any]:
        src = self.runtime.source()
        job_id, created = store.start_job(self.conn, user_id, src.kind)
        if created:
            threading.Thread(target=sync.run, args=(self.db_path, job_id, src, self.runtime.sync_timeout),
                             daemon=True, name=f"recruitment-sync-{job_id}").start()
        return {"created": created, "sync": self.job_view(store.job(self.conn, job_id))}

    def sync_view(self) -> Dict[str, Any]:
        return {"sync": self.job_view(store.job(self.conn)), "local": self.local()}

    # ------------------------------------------------------------- the list
    def _coach(self, user_id: int) -> Dict[str, Any]:
        s = self._squad(user_id)
        return {"budget_left": s["budget_left"], "squad_size": s["squad_size"], "squad_complete": s["squad_complete"]}

    @staticmethod
    def _num(params, key, cast, lo=None, hi=None):
        raw = params.get(key)
        if raw is None or str(raw).strip() == "":
            return None
        try:
            value = cast(str(raw).strip())
        except ValueError:
            raise ValueError(f"{key} must be a number")
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            raise ValueError(f"{key} is out of range")
        return value

    def filters(self, user_id: int, params: Dict[str, Any]) -> Dict[str, Any]:
        preset = (params.get("preset") or "").strip()
        if preset and preset not in PRESETS:
            raise ValueError("Unknown preset")
        f: Dict[str, Any] = {"role": None, "max_price": None, "min_age": None, "max_age": None, "cluster": None,
                             "min_market": None, "positive_gap": False, "anomaly": False, "q": "", "sort": "gap",
                             "order": "desc"}
        if preset:
            f.update({k: v for k, v in PRESETS[preset].items() if k != "label"})
        coach = self._coach(user_id)
        note = None
        if "max_price" in params:                     # present (even empty) = the coach's own choice
            f["max_price"] = self._num(params, "max_price", float, 0, 1000)
        else:                                         # the brief: default = the coach's budget left
            f["max_price"] = coach["budget_left"]
            note = "complete" if coach["squad_complete"] else "budget"
        for key, cast, lo, hi in (("min_age", int, 14, 60), ("max_age", int, 14, 60), ("cluster", int, -1, 99),
                                  ("min_market", float, 0, 1e10)):
            if key in params:
                f[key] = self._num(params, key, cast, lo, hi)
        if "role" in params:
            role = (params.get("role") or "").strip()
            if role and role not in ROLES:
                raise ValueError("Unknown role")
            f["role"] = role or None
        for key in ("positive_gap", "anomaly"):
            if key in params:
                f[key] = str(params.get(key)).strip().lower() in ("1", "true", "yes", "on")
        if "q" in params:
            f["q"] = str(params.get("q") or "").strip()[:MAX_SEARCH]
        if "sort" in params and params.get("sort"):
            if params["sort"] not in store.SORTS:
                raise ValueError("Unknown sort")
            f["sort"] = params["sort"]
        if "order" in params and params.get("order"):
            if params["order"] not in ("asc", "desc"):
                raise ValueError("order must be asc or desc")
            f["order"] = params["order"]
        f["preset"] = preset or None
        f["max_price_note"] = note
        return f

    def row_view(self, r, typical: Optional[float]) -> Dict[str, Any]:
        gap = r["gap_pct"]
        return {"player_id": r["player_id"], "name": r["name"], "age": r["age"], "role": r["role"], "club": r["club"],
                "club_id": r["club_id"], "squad_price": r["price"], "overall": r["overall"],
                "market_value_eur": r["market_value_eur"], "model_value_eur": r["model_value_eur"], "gap_pct": gap,
                "no_market_price": gap is None, "within_error": gap is not None and typical is not None and abs(gap) < typical,
                "cluster_id": r["cluster_id"], "cluster_name": r["cluster_name"], "is_anomaly": bool(r["is_anomaly"]),
                "sentence": sentence(gap, typical)}

    def list_players(self, user_id: int, params: Dict[str, Any]) -> Dict[str, Any]:
        f = self.filters(user_id, params)
        page = self._num(params, "page", int, 1, 100_000) or 1
        local = self.local()
        coach = self._coach(user_id)
        rows, total = (store.list_scores(self.conn, f, page, PAGE_SIZE) if local else ([], 0))
        typical = local["typical_error_median"] if local else None
        return clean({
            "local": local, "filters": f, "presets": {k: v["label"] for k, v in PRESETS.items()},
            "total": total, "page": page, "page_size": PAGE_SIZE, "pages": max(1, math.ceil(total / PAGE_SIZE)),
            "rows": [self.row_view(r, typical) for r in rows],
            "typical_error": {"median": typical, "band": local["typical_error_band"] if local else None,
                              "band_percentile": local["band_percentile"] if local else None},
            "clusters": store.clusters(self.conn) if local else [],
            "has_anomalies": store.has_anomalies(self.conn) if local else False,
            **coach,
        })


    # ------------------------------------------------------------- slice 6B: card, scatter plot, shortlist
    def player_view(self, r, typical: Optional[float]) -> Dict[str, Any]:
        """row_view for a player who may have no score in the current version (a shortlist can outlive one)."""
        if r["model_value_eur"] is None:
            return {"player_id": r["player_id"], "name": r["name"], "age": r["age"], "role": r["role"], "club": r["club"],
                    "club_id": r["club_id"], "squad_price": r["price"], "overall": r["overall"], "scored": False,
                    "market_value_eur": None, "model_value_eur": None, "gap_pct": None, "no_market_price": False,
                    "within_error": False, "cluster_id": None, "cluster_name": None, "is_anomaly": False,
                    "sentence": "No score for this player in the current model version."}
        return {**self.row_view(r, typical), "scored": True}

    @staticmethod
    def _player_id(raw) -> int:
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
            raise ValueError("player_id must be a positive whole number")
        return raw

    @staticmethod
    def _note(raw) -> str:
        if raw is None:
            return ""
        if not isinstance(raw, str):
            raise ValueError("The note must be text")
        note = raw.strip()
        if len(note) > NOTE_MAX:
            raise ValueError(f"The note can be at most {NOTE_MAX} characters")
        return note

    def card(self, user_id: int, player_id: int) -> Dict[str, Any]:
        r = store.player(self.conn, player_id)
        if r is None:
            raise NotFound("Player not found")
        local = self.local()
        typical = local["typical_error_median"] if local else None
        view = {**self.player_view(r, typical), "positions": r["positions"]}
        similar = []
        if view["scored"]:
            similar = [self.player_view(x, typical) for x in
                       store.similar(self.conn, r["player_id"], r["cluster_id"], r["role"], r["age"], r["overall"],
                                     SIMILAR_AGE_GAP, SIMILAR_MAX)]
        fit = self._squad(user_id, player_id)["fit"]           # the web app's can_sign (v6-C8: over HTTP)
        entry = store.shortlist_entry(self.conn, user_id, player_id)
        return clean({"player": view, "similar": similar,
                      "fit": {"ok": fit["ok"], "code": fit["code"], "reason": fit["reason"]},
                      "shortlist": {"on": entry is not None, "note": entry["note"] if entry else None,
                                    "added_at": entry["added_at"] if entry else None,
                                    "version_added": entry["version_added"] if entry else None},
                      "typical_error": {"median": typical, "band": local["typical_error_band"] if local else None},
                      **self._coach(user_id)})

    @staticmethod
    def _sample_key(player_id: int) -> int:
        return (player_id * 2654435761) % 4294967296          # deterministic spread (Knuth multiplicative hash)

    def scatter(self, user_id: int, params: Dict[str, Any]) -> Dict[str, Any]:
        """The current filtered set as points (market value x, model value y). Above SCATTER_MAX_POINTS a
        deterministic sample that always includes the players on the current page and the shortlist."""
        f = self.filters(user_id, params)
        page = self._num(params, "page", int, 1, 100_000) or 1
        local = self.local()
        out = {"local": local, "filters": f, "total": 0, "plotted": 0, "sampled": False, "no_market": 0, "points": [],
               "max_points": SCATTER_MAX_POINTS, "clusters": store.clusters(self.conn) if local else [],
               "band": {"median": local["typical_error_median"] if local else None,
                        "band": local["typical_error_band"] if local else None,
                        "band_percentile": local["band_percentile"] if local else None}}
        if not local:
            return clean(out)
        rows = store.points(self.conn, f)
        page_rows, listed = store.list_scores(self.conn, f, page, PAGE_SIZE)
        on_page = {r["player_id"] for r in page_rows}
        short = set(store.shortlist_ids(self.conn, user_id))
        must = [r for r in rows if r["player_id"] in on_page or r["player_id"] in short]
        rest = [r for r in rows if r["player_id"] not in on_page and r["player_id"] not in short]
        sampled = len(rows) > SCATTER_MAX_POINTS
        if sampled:
            rest = sorted(rest, key=lambda r: self._sample_key(r["player_id"]))[:max(0, SCATTER_MAX_POINTS - len(must))]
        chosen = sorted(must + rest, key=lambda r: r["player_id"])
        out.update(total=len(rows), plotted=len(chosen), sampled=sampled, no_market=listed - len(rows),
                   points=[{"id": r["player_id"], "n": r["name"], "x": r["market_value_eur"], "y": r["model_value_eur"],
                            "g": r["gap_pct"], "c": r["cluster_id"], "p": r["player_id"] in on_page,
                            "s": r["player_id"] in short} for r in chosen])
        return clean(out)

    def shortlist(self, user_id: int) -> Dict[str, Any]:
        local = self.local()
        typical = local["typical_error_median"] if local else None
        items = []
        owned = set(self._squad(user_id)["player_ids"])           # the web app's squad (v6-C8: over HTTP)
        for r in store.shortlist_rows(self.conn, user_id):
            items.append({**self.player_view(r, typical), "note": r["note"], "added_at": r["added_at"],
                          "version_added": r["version_added"], "in_squad": r["player_id"] in owned})
        coach = self._coach(user_id)
        to_sign = [i for i in items if not i["in_squad"]]
        with_gap = [i for i in items if i["scored"] and not i["no_market_price"]]
        price = round(sum(i["squad_price"] for i in to_sign), 1)
        return clean({"items": items, "summary": {
            "players": len(items), "to_sign": len(to_sign), "in_squad": len(items) - len(to_sign),
            "squad_price_to_sign": price, "budget_left": coach["budget_left"],
            "over_budget": price > coach["budget_left"] + 1e-9,
            "combined_gap_eur": sum(i["model_value_eur"] - i["market_value_eur"] for i in with_gap),
            "with_gap": len(with_gap), "no_score": sum(1 for i in items if not i["scored"])}, **coach})

    def shortlist_add(self, user_id: int, player_id, note) -> Dict[str, Any]:
        pid, text = self._player_id(player_id), self._note(note)
        if store.player(self.conn, pid) is None:
            raise NotFound("Player not found")
        local = self.local()
        created = store.shortlist_add(self.conn, user_id, pid, text, local["version"] if local else None)
        return {"created": created, "player_id": pid, **self.shortlist(user_id)}

    def shortlist_note(self, user_id: int, player_id: int, note) -> Dict[str, Any]:
        if not store.shortlist_set_note(self.conn, user_id, player_id, self._note(note)):
            raise NotFound("That player is not on your shortlist")
        return self.shortlist(user_id)

    def shortlist_remove(self, user_id: int, player_id: int) -> Dict[str, Any]:
        if not store.shortlist_remove(self.conn, user_id, player_id):
            raise NotFound("That player is not on your shortlist")
        return self.shortlist(user_id)

    # ------------------------------------------------------------- v6-C8: signing goes through the web app
    def sign(self, user_id: int, payload: Dict[str, Any]):
        """Sign a player from Recruitment. The web app runs squad_service.buy() with every squad rule and answers
        exactly as its own /api/squad/buy does (the same status and message); this service never writes a squad."""
        return self.webapp.buy(user_id, payload)
