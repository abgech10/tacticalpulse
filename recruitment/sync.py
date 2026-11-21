"""
Sync (chunk 6): read every row of the newest version, validate it, match it to the app's players and
replace the local copy in one transaction. A refused or failed sync changes nothing.

A version is REFUSED (the old copy stays) when a required column is missing, a sofifa_id appears twice,
the model value of a player in the app is not a positive finite number, there are no rows, or fewer than
MIN_MATCH_SHARE of the app's players get a score (protects against a truncated or wrong table).

Rows with no app player are counted and skipped BEFORE their values are checked (fix v6-C6d): the live
table leaves the 225 players without a club unscored, and refusing the version for rows the app never
stores was the first live check's failure.
"""
from __future__ import annotations

import logging
import math
import time
from collections import Counter
from contextlib import closing
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

from recruitment import store
from recruitment.db import connect
from recruitment.source import COLUMNS, ScoreSource, SourceError, as_text

log = logging.getLogger("tfa.recruitment")

MIN_MATCH_SHARE = 0.90        # GUESS (from the brief): fewer app players scored than this -> refused
GAP_BAND_PERCENTILE = 80      # GUESS (from the brief): percentile of |gap| drawn as the error band
SYNC_TIMEOUT_S = 300          # GUESS: deadline per read during a sync (a stopped warehouse can take minutes)
EXAMPLES = 3                  # ids quoted in a refusal reason
EXPECTED_ROWS = 20_000        # GUESS: progress estimate for a first sync (afterwards: the last row count)


class Refused(Exception):
    """The version failed validation; `reason` is shown to people, `counts` what was known so far."""

    def __init__(self, reason: str, counts: Optional[Dict[str, Any]] = None):
        self.reason = reason
        self.counts = counts or {}
        super().__init__(reason)


def to_float(value: Any) -> Optional[float]:
    """Numbers from Databricks (float, int, Decimal) or a CSV ('12.5', 'Infinity', 'NaN', '') -> float or None."""
    if value is None or isinstance(value, bool):
        return None if value is None else float(value)
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def to_int(value: Any) -> Optional[int]:
    f = to_float(value)
    if f is None or not math.isfinite(f) or f != math.floor(f):
        return None
    return int(f)


def finite(x: Optional[float]) -> bool:
    return x is not None and math.isfinite(x)


def flag(value: Any) -> int:
    if isinstance(value, str):
        return 1 if value.strip().lower() in ("1", "true", "t", "yes", "1.0") else 0
    return 1 if value else 0


def percentile(values: List[float], p: float) -> Optional[float]:
    """Linear interpolation between closest ranks (the numpy default)."""
    xs = sorted(values)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100.0
    lo = math.floor(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def normalize(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not rows:
        raise Refused("The version has no rows.")
    missing = [c for c in COLUMNS if c not in rows[0]]
    if missing:
        raise Refused("Missing column" + ("s" if len(missing) > 1 else "") + ": " + ", ".join(missing) + ".")
    out = []
    for r in rows:
        cluster = to_int(r.get("cluster_id"))
        out.append({
            "sofifa_id": to_int(r.get("sofifa_id")),
            "market": to_float(r.get("market_value_eur")),
            "model": to_float(r.get("model_value_eur")),
            "table_gap": to_float(r.get("value_gap_pct")),
            "cluster_id": -1 if cluster is None else cluster,
            "cluster_name": (as_text(r.get("cluster_name")).strip() or "Unclustered") if cluster not in (None, -1)
                            else "Unclustered",
            "is_anomaly": flag(r.get("is_anomaly")),
            "is_goalkeeper": flag(r.get("is_goalkeeper")),
            "position_group": as_text(r.get("position_group")).strip()[:8],
        })
    ids = Counter(r["sofifa_id"] for r in out if r["sofifa_id"] is not None)
    dup = sorted(i for i, n in ids.items() if n > 1)
    if dup:
        raise Refused(f"{len(dup):,} sofifa_id value{'s appear' if len(dup) > 1 else ' appears'} more than once "
                      f"(for example {', '.join(map(str, dup[:EXAMPLES]))}).")
    return out                                # model values are checked in match(), for app players only


def match(rows: List[Dict[str, Any]], index: Dict[int, List[int]], app_total: int,
          version: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scores for app players + the summary counts. Raises Refused when an app player's model value is not a
    positive finite number, or below MIN_MATCH_SHARE."""
    scores: List[Dict[str, Any]] = []
    bad: List[Dict[str, Any]] = []
    skipped = 0
    max_diff = 0.0
    for r in rows:
        ids = index.get(r["sofifa_id"]) if r["sofifa_id"] is not None else None
        if not ids:
            skipped += 1                      # no app player (e.g. no club in the dataset): not an error, and its
            continue                          # values are never checked (the live table leaves these unscored)
        market, model = r["market"], r["model"]
        if not finite(model) or model <= 0:
            bad.append(r)
            continue
        gap = (model - market) / market * 100.0 if finite(market) and market > 0 else None
        if gap is not None and finite(r["table_gap"]):
            max_diff = max(max_diff, abs(gap - r["table_gap"]))
        for pid in ids:
            scores.append({"player_id": pid, "sofifa_id": r["sofifa_id"],
                           "market_value_eur": market if finite(market) else None, "model_value_eur": model,
                           "gap_pct": gap, "table_gap_pct": r["table_gap"] if finite(r["table_gap"]) else None,
                           "cluster_id": r["cluster_id"], "cluster_name": r["cluster_name"],
                           "is_anomaly": r["is_anomaly"], "is_goalkeeper": r["is_goalkeeper"],
                           "position_group": r["position_group"], "version": version})
    gaps = [abs(s["gap_pct"]) for s in scores if s["gap_pct"] is not None]
    counts = {
        "rows_read": len(rows), "matched": len(scores), "skipped_no_app_player": skipped,
        "no_market_price": sum(1 for s in scores if s["gap_pct"] is None),
        "unclustered": sum(1 for s in scores if s["cluster_id"] < 0),
        "anomalies": sum(1 for s in scores if s["is_anomaly"]),
        "app_players": app_total, "without_score": max(0, app_total - len({s["player_id"] for s in scores})),
        "gap_check_max_diff": round(max_diff, 6), "rankable": len(gaps),
        "typical_error_median": round(percentile(gaps, 50), 3) if gaps else None,
        "typical_error_band": round(percentile(gaps, GAP_BAND_PERCENTILE), 3) if gaps else None,
        "band_percentile": GAP_BAND_PERCENTILE,
    }
    if bad:
        ids_ = ", ".join(str(r["sofifa_id"]) for r in bad[:EXAMPLES])
        raise Refused(f"{len(bad):,} row{'s' if len(bad) > 1 else ''} for players in the app "
                      f"{'have' if len(bad) > 1 else 'has'} a model value that is not a positive finite number "
                      f"(for example sofifa_id {ids_}).", counts)
    share = len(scores) / app_total if app_total else 0.0
    if share < MIN_MATCH_SHARE:
        raise Refused(f"Only {len(scores):,} of the app's {app_total:,} players ({share:.0%}) got a score; at least "
                      f"{MIN_MATCH_SHARE:.0%} are needed. The table may be truncated or the wrong one.", counts)
    return scores, counts


def run(db_path, job_id: int, source: ScoreSource, timeout: float = SYNC_TIMEOUT_S,
        on_stage: Optional[Callable[[str, Dict[str, Any]], None]] = None) -> Dict[str, Any]:
    """The sync job (a background thread in the server, the foreground in the command line).
    Returns the finished job row."""
    t0 = time.perf_counter()
    conn = connect(db_path)
    say = on_stage or (lambda stage, info: None)
    try:
        store.set_stage(conn, job_id, "connecting", 0.05)
        say("connecting", {"source": source.describe()})
        info = source.latest_version(timeout)
        store.set_stage(conn, job_id, "reading", 0.15, version=info.version, scored_at=info.scored_at)
        say("reading", info.to_dict())
        expected = store.last_rows_read(conn) or EXPECTED_ROWS

        def progress(n: int) -> None:          # may run in the source's worker thread: own connection
            with closing(connect(db_path)) as c:
                store.set_stage(c, job_id, "reading", 0.15 + 0.6 * min(1.0, n / expected), rows_read=n)
            say("rows", {"rows": n})

        rows = source.fetch(info.version, timeout, progress)
        store.set_stage(conn, job_id, "saving", 0.8, rows_read=len(rows))
        say("saving", {"rows": len(rows)})
        normalized = normalize(rows)
        index, total = store.app_index(conn)
        scores, counts = match(normalized, index, total, info.version)
        seconds = round(time.perf_counter() - t0, 2)
        counts["seconds"] = seconds
        if store.replace_version(conn, job_id, info.version, info.scored_at, source.kind, scores, counts, seconds):
            log.info("Recruitment scores synced: %s (scored %s) from %s - %s rows read, %s matched, %s skipped, "
                     "%s no market price, %s unclustered, %s anomalies, %s app players without a score, %.1fs",
                     info.version, info.scored_at, source.kind, f"{counts['rows_read']:,}", f"{counts['matched']:,}",
                     counts["skipped_no_app_player"], counts["no_market_price"], f"{counts['unclustered']:,}",
                     counts["anomalies"], counts["without_score"], seconds)
    except Refused as r:
        log.warning("Recruitment scores refused: %s", r.reason)
        store.finish_job(conn, job_id, "refused", "refused", r.reason, r.counts or None,
                         round(time.perf_counter() - t0, 2))
    except SourceError as e:
        log.warning("Recruitment sync failed (%s)%s", e.category, f": {e.detail}" if e.detail else "")
        store.finish_job(conn, job_id, "failed", e.category, e.message, None, round(time.perf_counter() - t0, 2))
    except Exception:
        log.exception("Recruitment sync failed unexpectedly")
        conn.rollback()
        store.finish_job(conn, job_id, "failed", "error", "The sync failed unexpectedly; see the server log.", None,
                         round(time.perf_counter() - t0, 2))
    finally:
        result = store.job(conn, job_id)
        conn.close()
    return result
