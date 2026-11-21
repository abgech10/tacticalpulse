"""
The recruitment service's own SQLite database, recruitment.db (v6-C8). No other service opens this file, and this
service opens no other service's file: what it needs from the web app comes over signed HTTP calls.

  players, teams          the player catalogue: a read-only copy of the web app's players and teams (only the columns
                          Recruitment shows), refreshed over HTTP when the web app's catalogue changes. The column
                          names are those of football.db, so the recruitment SQL is the same as in the monolith.
  recruitment_scores      the current version only, one row per matched player      (as in football.db, schema 8-10)
  recruitment_versions    every version ever synced                                  (as in football.db)
  recruitment_syncs       every sync attempt; also the job table                     (as in football.db)
  recruitment_shortlist   coaches' shortlists and notes                              (as in football.db)
  meta                    schema version, the catalogue fingerprint, the one-time copy from football.db

The four recruitment tables keep football.db's columns, types and indexes; the only difference is that they have no
foreign keys to users and players, which live in the web app's database (a user id here is the web app's id).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS teams (               -- copy of the web app's clubs (id, name)
    id    INTEGER PRIMARY KEY,
    name  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS players (             -- copy of the web app's players (the columns Recruitment shows)
    id         INTEGER PRIMARY KEY,
    team_id    INTEGER NOT NULL,
    name       TEXT NOT NULL,
    age        INTEGER NOT NULL,
    role       TEXT NOT NULL,                    -- Goalkeeper | Defender | Midfielder | Attacker
    price      REAL NOT NULL,                    -- fantasy price in millions
    overall    INTEGER NOT NULL,
    sofifa_id  INTEGER,
    positions  TEXT
);
CREATE INDEX IF NOT EXISTS idx_players_team ON players(team_id);
CREATE INDEX IF NOT EXISTS idx_players_sofifa ON players(sofifa_id);
CREATE TABLE IF NOT EXISTS recruitment_scores (    -- local copy of the current version
    player_id         INTEGER PRIMARY KEY,          -- the web app's player id
    sofifa_id         INTEGER NOT NULL,
    market_value_eur  REAL,                         -- NULL when the table's value is not a number
    model_value_eur   REAL NOT NULL,
    gap_pct           REAL,                         -- (model - market) / market x 100; NULL = no market price
    table_gap_pct     REAL,                         -- the table's own value_gap_pct (cross-check only)
    cluster_id        INTEGER NOT NULL,
    cluster_name      TEXT NOT NULL,
    is_anomaly        INTEGER NOT NULL DEFAULT 0,
    is_goalkeeper     INTEGER NOT NULL DEFAULT 0,
    position_group    TEXT,
    version           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rc_scores_gap ON recruitment_scores(gap_pct);
CREATE INDEX IF NOT EXISTS idx_rc_scores_cluster ON recruitment_scores(cluster_id);
CREATE TABLE IF NOT EXISTS recruitment_versions (  -- every version ever synced
    version               TEXT PRIMARY KEY,
    scored_at             TEXT,
    source                TEXT NOT NULL,            -- databricks | file
    synced_at             TEXT NOT NULL,
    counts                TEXT NOT NULL,            -- JSON summary of the sync
    typical_error_median  REAL,
    typical_error_band    REAL,
    band_percentile       INTEGER,
    is_current            INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS recruitment_syncs (     -- every sync attempt; also the job table
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER,                        -- the web app's user id of who started it (NULL: command line)
    source          TEXT NOT NULL,
    version         TEXT,
    scored_at       TEXT,
    status          TEXT NOT NULL,                  -- running | done | refused | failed
    stage           TEXT,
    progress        REAL NOT NULL DEFAULT 0,
    rows_read       INTEGER,
    error_category  TEXT,
    error_message   TEXT,                           -- written by the app, never a raw exception text
    summary         TEXT,
    seconds         REAL,
    started_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at     TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_running_sync ON recruitment_syncs(status) WHERE status = 'running';
CREATE TABLE IF NOT EXISTS recruitment_shortlist ( -- coaches' shortlists
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,                -- the web app's user id
    player_id      INTEGER NOT NULL,                -- the web app's player id
    note           TEXT NOT NULL DEFAULT '',
    added_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version_added  TEXT,
    UNIQUE (user_id, player_id)
);
"""

# The tables copied once from football.db (columns in this order; the web app's export uses the same names).
LEGACY_TABLES = {
    "recruitment_versions": ("version", "scored_at", "source", "synced_at", "counts", "typical_error_median",
                             "typical_error_band", "band_percentile", "is_current"),
    "recruitment_scores": ("player_id", "sofifa_id", "market_value_eur", "model_value_eur", "gap_pct", "table_gap_pct",
                           "cluster_id", "cluster_name", "is_anomaly", "is_goalkeeper", "position_group", "version"),
    "recruitment_syncs": ("id", "user_id", "source", "version", "scored_at", "status", "stage", "progress", "rows_read",
                          "error_category", "error_message", "summary", "seconds", "started_at", "finished_at"),
    "recruitment_shortlist": ("id", "user_id", "player_id", "note", "added_at", "version_added"),
}


def connect(db_path) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def prepare(db_path) -> None:
    """Create the tables on the first start (idempotent; a later schema change would add its step here)."""
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        conn.commit()
    finally:
        conn.close()


def get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
