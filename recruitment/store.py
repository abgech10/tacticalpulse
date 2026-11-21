"""
The local copy of the recruitment scores in SQLite (chunk 6). Only this module writes the recruitment
tables. Tables (v6-C8: in the recruitment service's own recruitment.db, recruitment/db.py):

  recruitment_scores     the current version only, one row per matched app player
  recruitment_versions   every version ever synced (scored date, source, counts, typical error)
  recruitment_syncs      every sync attempt, including refusals and failures (also the job table)
  recruitment_shortlist  coaches' shortlists (slice 6B)

`players` and `teams` in the SQL below are recruitment.db's copy of the web app's catalogue (recruitment/bootstrap.py),
with football.db's column names, so the queries are the monolith's. A manager's squad is not in this database: the
service asks the web app for it (v6-C8).
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

SORTS = {"gap": "s.gap_pct", "market": "s.market_value_eur", "model": "s.model_value_eur", "price": "p.price",
         "age": "p.age", "name": "p.name COLLATE NOCASE", "overall": "p.overall"}

SCORE_COLUMNS = ("player_id", "sofifa_id", "market_value_eur", "model_value_eur", "gap_pct", "table_gap_pct",
                 "cluster_id", "cluster_name", "is_anomaly", "is_goalkeeper", "position_group", "version")


# ----------------------------------------------------------------------------- versions
def current_version(conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM recruitment_versions WHERE is_current = 1").fetchone()
    if row is None:
        return None
    out = dict(row)
    out["counts"] = json.loads(out["counts"] or "{}")
    return out


def app_index(conn: sqlite3.Connection) -> Tuple[Dict[int, List[int]], int]:
    """sofifa_id -> app player ids, and the number of app players."""
    index: Dict[int, List[int]] = {}
    for r in conn.execute("SELECT id, sofifa_id FROM players WHERE sofifa_id IS NOT NULL AND sofifa_id > 0"):
        index.setdefault(int(r["sofifa_id"]), []).append(r["id"])
    total = conn.execute("SELECT COUNT(*) FROM players").fetchone()[0]
    return index, total


def _insert_scores(conn: sqlite3.Connection, scores: List[Dict[str, Any]]) -> None:
    conn.executemany(f"INSERT INTO recruitment_scores({', '.join(SCORE_COLUMNS)}) "
                     f"VALUES ({', '.join('?' * len(SCORE_COLUMNS))})",
                     [tuple(s[c] for c in SCORE_COLUMNS) for s in scores])


def replace_version(conn: sqlite3.Connection, job_id: int, version: str, scored_at: str, source: str,
                    scores: List[Dict[str, Any]], counts: Dict[str, Any], seconds: float) -> bool:
    """Replace the local copy and finish the job in ONE transaction. Nothing changes unless the job is
    still running (compare-and-swap) and every statement succeeds."""
    try:
        conn.execute("DELETE FROM recruitment_scores")
        _insert_scores(conn, scores)
        conn.execute("UPDATE recruitment_versions SET is_current = 0 WHERE is_current = 1")
        conn.execute("INSERT OR REPLACE INTO recruitment_versions(version, scored_at, source, synced_at, counts, "
                     "typical_error_median, typical_error_band, band_percentile, is_current) "
                     "VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?, ?, ?, ?, 1)",
                     (version, scored_at, source, json.dumps(counts), counts.get("typical_error_median"),
                      counts.get("typical_error_band"), counts.get("band_percentile")))
        cur = conn.execute("UPDATE recruitment_syncs SET status = 'done', stage = 'done', progress = 1, summary = ?, "
                           "rows_read = ?, seconds = ?, finished_at = CURRENT_TIMESTAMP "
                           "WHERE id = ? AND status = 'running'",
                           (json.dumps(counts), counts.get("rows_read"), seconds, job_id))
        if cur.rowcount != 1:
            conn.rollback()
            return False
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


# ----------------------------------------------------------------------------- jobs
def start_job(conn: sqlite3.Connection, user_id: Optional[int], source: str) -> Tuple[Optional[int], bool]:
    """Single flight: a partial unique index allows one running sync. Returns (job id, created)."""
    for _ in range(3):
        try:
            cur = conn.execute("INSERT INTO recruitment_syncs(user_id, source, status, stage, progress) "
                               "VALUES (?, ?, 'running', 'connecting', 0)", (user_id, source))
            conn.commit()
            return cur.lastrowid, True
        except sqlite3.IntegrityError:
            conn.rollback()
            row = conn.execute("SELECT id FROM recruitment_syncs WHERE status = 'running'").fetchone()
            if row is not None:
                return row["id"], False
    return None, False


def set_stage(conn: sqlite3.Connection, job_id: int, stage: str, progress: float, rows_read: Optional[int] = None,
              version: Optional[str] = None, scored_at: Optional[str] = None) -> None:
    conn.execute("UPDATE recruitment_syncs SET stage = ?, progress = ?, rows_read = COALESCE(?, rows_read), "
                 "version = COALESCE(?, version), scored_at = COALESCE(?, scored_at) "
                 "WHERE id = ? AND status = 'running'", (stage, round(progress, 3), rows_read, version, scored_at, job_id))
    conn.commit()


def finish_job(conn: sqlite3.Connection, job_id: int, status: str, category: str, message: str,
               counts: Optional[Dict[str, Any]] = None, seconds: Optional[float] = None) -> None:
    conn.execute("UPDATE recruitment_syncs SET status = ?, stage = ?, error_category = ?, error_message = ?, "
                 "summary = COALESCE(?, summary), seconds = ?, finished_at = CURRENT_TIMESTAMP "
                 "WHERE id = ? AND status = 'running'",
                 (status, status, category, message, json.dumps(counts) if counts else None, seconds, job_id))
    conn.commit()


def job(conn: sqlite3.Connection, job_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    if job_id is None:
        row = conn.execute("SELECT * FROM recruitment_syncs ORDER BY id DESC LIMIT 1").fetchone()
    else:
        row = conn.execute("SELECT * FROM recruitment_syncs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["summary"] = json.loads(out["summary"]) if out.get("summary") else None
    return out


def last_rows_read(conn: sqlite3.Connection) -> Optional[int]:
    row = conn.execute("SELECT rows_read FROM recruitment_syncs WHERE status = 'done' AND rows_read > 0 "
                       "ORDER BY id DESC LIMIT 1").fetchone()
    return row["rows_read"] if row else None


def fail_interrupted(conn: sqlite3.Connection) -> int:
    cur = conn.execute("UPDATE recruitment_syncs SET status = 'failed', stage = 'failed', error_category = 'error', "
                       "error_message = 'Interrupted by a server restart.', finished_at = CURRENT_TIMESTAMP "
                       "WHERE status = 'running'")
    conn.commit()
    return cur.rowcount


# ----------------------------------------------------------------------------- the list
def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _where(f: Dict[str, Any]) -> Tuple[str, List[Any]]:
    """The list's filters as SQL (shared by the list, the scatter plot and the shortlist view)."""
    where, args = ["1 = 1"], []
    if f.get("role"):
        where.append("p.role = ?"); args.append(f["role"])
    if f.get("max_price") is not None:
        where.append("p.price <= ?"); args.append(f["max_price"] + 1e-9)
    if f.get("min_age") is not None:
        where.append("p.age >= ?"); args.append(f["min_age"])
    if f.get("max_age") is not None:
        where.append("p.age <= ?"); args.append(f["max_age"])
    if f.get("cluster") is not None:
        where.append("s.cluster_id = ?"); args.append(f["cluster"])
    if f.get("min_market") is not None:
        where.append("s.market_value_eur > ?"); args.append(f["min_market"])
    if f.get("positive_gap"):
        where.append("s.gap_pct > 0")
    if f.get("anomaly"):
        where.append("s.is_anomaly = 1")
    if f.get("q"):
        where.append("p.name LIKE ? ESCAPE '\\'"); args.append(f"%{_escape_like(f['q'])}%")
    if f.get("player_ids") is not None:
        ids = list(f["player_ids"]) or [-1]
        where.append(f"p.id IN ({','.join('?' * len(ids))})"); args.extend(ids)
    return " AND ".join(where), args


def list_scores(conn: sqlite3.Connection, f: Dict[str, Any], page: int, page_size: int) -> Tuple[List[sqlite3.Row], int]:
    sql_where, args = _where(f)
    base = (f"FROM recruitment_scores s JOIN players p ON p.id = s.player_id JOIN teams t ON t.id = p.team_id "
            f"WHERE {sql_where}")
    total = conn.execute(f"SELECT COUNT(*) {base}", args).fetchone()[0]
    direction = "ASC" if f.get("order") == "asc" else "DESC"
    order = f"(s.gap_pct IS NULL), {SORTS[f.get('sort') or 'gap']} {direction}, p.name COLLATE NOCASE, p.id"
    rows = conn.execute(f"SELECT p.id AS player_id, p.name, p.age, p.role, p.price, p.overall, t.name AS club, "
                        f"t.id AS club_id, s.sofifa_id, s.market_value_eur, s.model_value_eur, s.gap_pct, "
                        f"s.cluster_id, s.cluster_name, s.is_anomaly, s.is_goalkeeper {base} ORDER BY {order} "
                        f"LIMIT ? OFFSET ?", args + [page_size, (page - 1) * page_size]).fetchall()
    return rows, total


def clusters(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT cluster_id AS id, cluster_name AS name, COUNT(*) AS players "
                                          "FROM recruitment_scores GROUP BY cluster_id, cluster_name ORDER BY cluster_id")]


def has_anomalies(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM recruitment_scores WHERE is_anomaly = 1 LIMIT 1").fetchone() is not None


# ----------------------------------------------------------------------------- slice 6B: plot, card, shortlist
PLAYER_SELECT = ("p.id AS player_id, p.name, p.age, p.role, p.price, p.overall, p.positions, t.name AS club, "
                 "t.id AS club_id, s.sofifa_id, s.market_value_eur, s.model_value_eur, s.gap_pct, s.cluster_id, "
                 "s.cluster_name, s.is_anomaly, s.is_goalkeeper")


def points(conn: sqlite3.Connection, f: Dict[str, Any]) -> List[sqlite3.Row]:
    """Every filtered player that can be plotted: both values present (no market price = not plotted)."""
    sql_where, args = _where(f)
    return conn.execute(f"SELECT p.id AS player_id, p.name, s.market_value_eur, s.model_value_eur, s.gap_pct, s.cluster_id "
                        f"FROM recruitment_scores s JOIN players p ON p.id = s.player_id JOIN teams t ON t.id = p.team_id "
                        f"WHERE {sql_where} AND s.gap_pct IS NOT NULL AND s.market_value_eur > 0 ORDER BY p.id",
                        args).fetchall()


def player(conn: sqlite3.Connection, player_id: int) -> Optional[sqlite3.Row]:
    """A player with his score in the current version (score columns are NULL when he has none)."""
    return conn.execute(f"SELECT {PLAYER_SELECT} FROM players p JOIN teams t ON t.id = p.team_id "
                        f"LEFT JOIN recruitment_scores s ON s.player_id = p.id WHERE p.id = ?", (player_id,)).fetchone()


def similar(conn: sqlite3.Connection, player_id: int, cluster_id: int, role: str, age: int, overall: int,
            age_gap: int, limit: int) -> List[sqlite3.Row]:
    """Same cluster, same role, age within `age_gap` years, closest overall rating first."""
    return conn.execute(f"SELECT {PLAYER_SELECT} FROM recruitment_scores s JOIN players p ON p.id = s.player_id "
                        f"JOIN teams t ON t.id = p.team_id WHERE s.cluster_id = ? AND p.role = ? AND ABS(p.age - ?) <= ? "
                        f"AND p.id != ? ORDER BY ABS(p.overall - ?), p.name COLLATE NOCASE, p.id LIMIT ?",
                        (cluster_id, role, age, age_gap, player_id, overall, limit)).fetchall()


def shortlist_ids(conn: sqlite3.Connection, user_id: int) -> List[int]:
    return [r[0] for r in conn.execute("SELECT player_id FROM recruitment_shortlist WHERE user_id = ?", (user_id,))]


def shortlist_entry(conn: sqlite3.Connection, user_id: int, player_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM recruitment_shortlist WHERE user_id = ? AND player_id = ?",
                        (user_id, player_id)).fetchone()


def shortlist_add(conn: sqlite3.Connection, user_id: int, player_id: int, note: str, version: Optional[str]) -> bool:
    """Single-flight by the UNIQUE (user_id, player_id) constraint: adding twice is a no-op (note kept)."""
    cur = conn.execute("INSERT OR IGNORE INTO recruitment_shortlist(user_id, player_id, note, version_added) "
                       "VALUES (?, ?, ?, ?)", (user_id, player_id, note, version))
    conn.commit()
    return cur.rowcount == 1


def shortlist_set_note(conn: sqlite3.Connection, user_id: int, player_id: int, note: str) -> bool:
    cur = conn.execute("UPDATE recruitment_shortlist SET note = ? WHERE user_id = ? AND player_id = ?",
                       (note, user_id, player_id))
    conn.commit()
    return cur.rowcount == 1


def shortlist_remove(conn: sqlite3.Connection, user_id: int, player_id: int) -> bool:
    cur = conn.execute("DELETE FROM recruitment_shortlist WHERE user_id = ? AND player_id = ?", (user_id, player_id))
    conn.commit()
    return cur.rowcount == 1


def shortlist_rows(conn: sqlite3.Connection, user_id: int) -> List[sqlite3.Row]:
    """The shortlist with each player's score; "in your squad" is added by the service from the web app (v6-C8)."""
    return conn.execute(f"SELECT sl.note, sl.added_at, sl.version_added, "
                        f"{PLAYER_SELECT} FROM recruitment_shortlist sl JOIN players p ON p.id = sl.player_id "
                        f"JOIN teams t ON t.id = p.team_id LEFT JOIN recruitment_scores s ON s.player_id = p.id "
                        f"WHERE sl.user_id = ? ORDER BY sl.added_at DESC, sl.id DESC", (user_id,)).fetchall()
