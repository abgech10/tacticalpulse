"""SQLite access (standard library only) and the schema."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS leagues (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL UNIQUE,
    strength  REAL NOT NULL            -- mean player overall / 10, used by the tactical evaluator
);
CREATE TABLE IF NOT EXISTS teams (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,
    league_id    INTEGER NOT NULL REFERENCES leagues(id),
    avg_overall  REAL NOT NULL         -- mean overall of the 11 best players (0-100)
);
CREATE TABLE IF NOT EXISTS players (
    id               INTEGER PRIMARY KEY,
    team_id          INTEGER NOT NULL REFERENCES teams(id),
    name             TEXT NOT NULL,
    age              INTEGER NOT NULL,
    nationality      TEXT,
    role             TEXT NOT NULL,    -- Goalkeeper | Defender | Midfielder | Attacker
    source_position  TEXT,             -- first position listed in the CSV (CB, CAM, ST ...)
    rating           REAL NOT NULL,    -- overall / 10  (0-10)
    stamina          REAL NOT NULL,    -- power_stamina / 10  (0-10)
    aggression       INTEGER NOT NULL, -- 1 if mentality_aggression > 75
    injury_prone     INTEGER NOT NULL, -- 1 if the 'Injury Prone' trait is present
    conduct          INTEGER NOT NULL DEFAULT 1,
    shirt_number     INTEGER NOT NULL,
    overall          INTEGER NOT NULL,  -- 0-100 as in the CSV
    value_eur        INTEGER NOT NULL,  -- market value in the CSV
    price            REAL NOT NULL,     -- fantasy price in millions (services/pricing.py)
    positions        TEXT,              -- all listed positions ("RB, RWB, RM")      [v4]
    height_cm        INTEGER,           --                                            [v4]
    attrs            TEXT,              -- JSON of the raw attributes behind the scores [v4]
    ath_score        INTEGER,           -- athletic 0-100  (services/attributes.py)    [v4]
    tech_score       INTEGER,           -- technical 0-100                              [v4]
    def_score        INTEGER,           -- defensive/aerial 0-100                       [v4]
    sofifa_id        INTEGER,           -- id in the CSV, for future data refreshes     [v4]
    -- [v12] one pool that ages and grows at the season end (backend/pool.py): overall, rating, price and age above
    -- are the current values; these keep where each player started. overall may hold one decimal from v12 on.
    base_overall     REAL,              -- overall in the original dataset (FIFA 21)    [v12]
    base_age         INTEGER,           -- age in the original dataset                  [v12]
    birthdate        TEXT               -- dob from the CSV (YYYY-MM-DD), NULL if unknown [v12]
);
CREATE INDEX IF NOT EXISTS idx_players_team ON players(team_id);
CREATE TABLE IF NOT EXISTS coaches (
    id       INTEGER PRIMARY KEY,
    team_id  INTEGER NOT NULL UNIQUE REFERENCES teams(id),
    name     TEXT NOT NULL,
    rating   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS referees (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    rating    REAL NOT NULL,
    patience  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT NOT NULL,
    club_name      TEXT NOT NULL,
    budget         REAL NOT NULL DEFAULT 100.0,   -- money left, in millions
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS squad_players (
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    player_id     INTEGER NOT NULL REFERENCES players(id),
    bought_price  REAL NOT NULL,
    growth        REAL NOT NULL DEFAULT 0,     -- overall points gained or lost in this squad (growth.py)    [v10]
    aged          INTEGER NOT NULL DEFAULT 0,  -- seasons ended in this squad: his age is players.age + aged [v10]
    PRIMARY KEY (user_id, player_id)
);
CREATE TABLE IF NOT EXISTS lineups (
    user_id      INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    formation    TEXT NOT NULL,
    starter_ids  TEXT NOT NULL,            -- JSON list of 11 player ids
    tactics      TEXT                      -- JSON Tactics (backend/tactics.py)            [v4]
);
CREATE TABLE IF NOT EXISTS fantasy_leagues (   -- managers' leagues (`leagues` holds the real ones)
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    tier        TEXT NOT NULL,             -- Elite | Pro | Challenger (championships: Custom)
    status      TEXT NOT NULL,             -- open | active | finished (championships: open = setup)
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    kind        TEXT NOT NULL DEFAULT 'league',  -- league | championship                       [v6]
    pool_season INTEGER                    -- the pool season its season started in (pool.py)    [v12]
);
CREATE TABLE IF NOT EXISTS championships (      -- the rules of a custom championship              [v6]
    league_id    INTEGER PRIMARY KEY REFERENCES fantasy_leagues(id) ON DELETE CASCADE,
    creator_id   INTEGER NOT NULL REFERENCES users(id),
    legs         INTEGER NOT NULL CHECK (legs IN (1, 2)),
    points_win   INTEGER NOT NULL,
    points_draw  INTEGER NOT NULL,
    points_loss  INTEGER NOT NULL,
    tiebreakers  TEXT NOT NULL,                  -- JSON list, 'name' always last
    seed         INTEGER NOT NULL,               -- scheduler seed (the fixtures can be regenerated and checked)
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS league_members (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    league_id     INTEGER NOT NULL REFERENCES fantasy_leagues(id) ON DELETE CASCADE,
    user_id       INTEGER REFERENCES users(id),     -- set for a human manager
    bot_team_id   INTEGER REFERENCES teams(id),     -- set for a bot (a real club)
    display_name  TEXT NOT NULL,
    pool_season   INTEGER,                          -- the pool season when he joined: his season start [v12]
    CHECK ((user_id IS NULL) <> (bot_team_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_member_user_any ON league_members(user_id);
CREATE TABLE IF NOT EXISTS pool_history (       -- [v12] each player's values during a pool season, kept when it ends
    season     INTEGER NOT NULL,                -- 0 = the dataset as shipped; meta 'pool_season' = the current one
    player_id  INTEGER NOT NULL REFERENCES players(id),
    overall    REAL NOT NULL,
    age        INTEGER NOT NULL,
    PRIMARY KEY (season, player_id)
);
CREATE TABLE IF NOT EXISTS fixtures (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    league_id       INTEGER NOT NULL REFERENCES fantasy_leagues(id) ON DELETE CASCADE,
    matchday        INTEGER NOT NULL,
    home_member_id  INTEGER NOT NULL REFERENCES league_members(id),
    away_member_id  INTEGER NOT NULL REFERENCES league_members(id),
    status          TEXT NOT NULL DEFAULT 'scheduled',   -- scheduled | played
    home_score      INTEGER,
    away_score      INTEGER,
    seed            INTEGER,
    result_json     TEXT,
    played_at       TEXT,
    home_tactics    TEXT,                  -- tactics snapshot at kickoff (JSON)            [v4]
    away_tactics    TEXT                   --                                               [v4]
);
CREATE INDEX IF NOT EXISTS idx_fixtures_league ON fixtures(league_id, matchday);
CREATE TABLE IF NOT EXISTS notifications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    text        TEXT NOT NULL,
    link        TEXT,
    is_read     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read);
CREATE TABLE IF NOT EXISTS email_settings (     -- which messages a manager wants by email           [v9]
    user_id      INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    address      TEXT,                          -- the manager's own address; SMTP settings never live here
    season_over  INTEGER NOT NULL DEFAULT 0,    -- every type is off until the manager ticks it
    placed       INTEGER NOT NULL DEFAULT 0,
    live_pause   INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS season_records (    -- one row per manager per finished season (honours)
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    league_id      INTEGER NOT NULL REFERENCES fantasy_leagues(id),
    league_name    TEXT NOT NULL,
    tier           TEXT NOT NULL,
    club_name      TEXT NOT NULL,
    position       INTEGER NOT NULL,
    clubs          INTEGER NOT NULL,
    played         INTEGER NOT NULL,
    won            INTEGER NOT NULL,
    drawn          INTEGER NOT NULL,
    lost           INTEGER NOT NULL,
    goals_for      INTEGER NOT NULL,
    goals_against  INTEGER NOT NULL,
    points         INTEGER NOT NULL,
    champion       INTEGER NOT NULL,
    finished_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    division       TEXT,                   -- A-E; NULL for seasons played in the old tiers (kept as they were) [v10]
    rating_at_season_start REAL,           -- the team rating (best XI average) this season started with;   [v11]
                                           -- NULL for seasons recorded before v6-C8b
    UNIQUE (user_id, league_id)
);
CREATE TABLE IF NOT EXISTS live_matches (      -- a league match being coached live   [v4]
    fixture_id     INTEGER PRIMARY KEY REFERENCES fixtures(id) ON DELETE CASCADE,
    user_id        INTEGER NOT NULL REFERENCES users(id),
    side           TEXT NOT NULL,                     -- home | away (the coaching manager's side)
    seed           INTEGER NOT NULL,                  -- fixed at start, never re-rolled
    referee_id     INTEGER NOT NULL,
    decisions      TEXT NOT NULL DEFAULT '[]',        -- JSON list of {minute, option_id, change}
    setup          TEXT,                              -- JSON: both sides + tactics + referee at start [v5]
    status         TEXT NOT NULL DEFAULT 'running',   -- running | finished | abandoned
    started_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS tactical_decisions (   -- foundation for crowd statistics later [v4]
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fixture_id          INTEGER NOT NULL REFERENCES fixtures(id) ON DELETE CASCADE,
    phase               TEXT NOT NULL CHECK (phase IN ('pre', 'live')),
    minute              INTEGER NOT NULL,
    score_for           INTEGER NOT NULL,
    score_against       INTEGER NOT NULL,
    tactics_before      TEXT,
    tactics_after       TEXT NOT NULL,
    opponent_style      TEXT,
    fit_summary         TEXT,
    options_offered     TEXT,
    option_chosen       TEXT,
    followed_assistant  INTEGER,
    outcome             TEXT,                          -- W / D / L, filled in at full time
    evaluation          TEXT,                          -- JSON: expected result of every option [v5]
    momentum            REAL,                          -- momentum given for this call [v5]
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_decisions_lookup ON tactical_decisions(opponent_style, phase, option_chosen);
CREATE TABLE IF NOT EXISTS projection_jobs (    -- season projection jobs                              [v7]
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    league_id     INTEGER NOT NULL REFERENCES fantasy_leagues(id) ON DELETE CASCADE,
    matchday      INTEGER NOT NULL,             -- completed matchdays when asked
    played        INTEGER NOT NULL,             -- played fixtures when asked (the state key)
    settings_key  TEXT NOT NULL,
    settings      TEXT NOT NULL,
    status        TEXT NOT NULL,                -- running | done | cancelled | failed
    progress      REAL NOT NULL DEFAULT 0,
    error         TEXT,
    projection_id INTEGER,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at   TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_running_projection ON projection_jobs(league_id) WHERE status = 'running';
CREATE TABLE IF NOT EXISTS projections (        -- finished projections (kept for the Analysis page)   [v7]
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    league_id     INTEGER NOT NULL REFERENCES fantasy_leagues(id) ON DELETE CASCADE,
    matchday      INTEGER NOT NULL,
    played        INTEGER NOT NULL,
    settings_key  TEXT NOT NULL,
    settings      TEXT NOT NULL,
    result        TEXT NOT NULL,
    job_id        INTEGER UNIQUE,
    seconds       REAL,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_projections_state ON projections(league_id, played, settings_key);
CREATE TABLE IF NOT EXISTS projection_pairs (   -- cached score samples per pairing                  [v7]
    league_id       INTEGER NOT NULL REFERENCES fantasy_leagues(id) ON DELETE CASCADE,
    home_member_id  INTEGER NOT NULL,
    away_member_id  INTEGER NOT NULL,
    signature       TEXT NOT NULL,              -- both clubs' lineups and tactics + engine settings
    runs            INTEGER NOT NULL,
    scores          TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (league_id, home_member_id, away_member_id, signature)
);
CREATE TABLE IF NOT EXISTS recruitment_scores (    -- local copy of the current version           [v8]
    player_id         INTEGER PRIMARY KEY REFERENCES players(id),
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
CREATE TABLE IF NOT EXISTS recruitment_versions (  -- every version ever synced                    [v8]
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
CREATE TABLE IF NOT EXISTS recruitment_syncs (     -- every sync attempt; also the job table        [v8]
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER REFERENCES users(id) ON DELETE SET NULL,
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
CREATE TABLE IF NOT EXISTS recruitment_shortlist ( -- coaches' shortlists (slice 6B)               [v8]
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    player_id      INTEGER NOT NULL REFERENCES players(id),
    note           TEXT NOT NULL DEFAULT '',
    added_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version_added  TEXT,
    UNIQUE (user_id, player_id)
);
CREATE TABLE IF NOT EXISTS friendlies (         -- a manager's friendly against a bot: no effect on the league [v10]
    id            INTEGER PRIMARY KEY AUTOINCREMENT,   -- the friendly's match id (match.html?friendly=id)
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    bot_team_id   INTEGER NOT NULL REFERENCES teams(id),
    seed          INTEGER NOT NULL,                    -- the match replays from it
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    division      TEXT,                                -- the bot's division when it was played
    home_score    INTEGER NOT NULL,                    -- the manager's team is the home side
    away_score    INTEGER NOT NULL,
    result_json   TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT 'chosen'       -- chosen (the manager picked the club) | simulate (Simulate)
);
CREATE INDEX IF NOT EXISTS idx_friendlies_user ON friendlies(user_id, created_at);
CREATE TABLE IF NOT EXISTS matches (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    home_team_id    INTEGER NOT NULL REFERENCES teams(id),
    away_team_id    INTEGER NOT NULL REFERENCES teams(id),
    home_formation  TEXT NOT NULL,
    away_formation  TEXT NOT NULL,
    referee_id      INTEGER REFERENCES referees(id),
    seed            INTEGER NOT NULL,
    home_score      INTEGER NOT NULL,
    away_score      INTEGER NOT NULL,
    winner          TEXT NOT NULL,
    result_json     TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class Connection(sqlite3.Connection):
    """A sqlite3 connection that can run work after a successful commit; a rollback drops the queued work. (v6-C7 used
    it to send an email only once its message was stored; email sending was removed in v6-C7d, the hook stays.)"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.after_commit = []

    def commit(self):
        super().commit()
        todo, self.after_commit = self.after_commit, []
        for job in todo:
            try:
                job()
            except Exception as exc:                 # never let a side job break the request that committed
                logging.getLogger("tfa").error("After-commit job failed (%s)", type(exc).__name__)

    def rollback(self):
        super().rollback()
        self.after_commit = []


def connect(db_path) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), factory=Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# v6-C8: the four recruitment_* tables stay in schema 10 (unchanged), but the recruitment service keeps its own copy
# in recruitment.db (copied once over HTTP); these are no longer written here (meta 'recruitment_tables').
SCHEMA_VERSION = 12  # 1 = clubs, 2 = accounts/squads/leagues, 3 = seasons + honours, 4 = tactics, 5 = live coaching, 6 = championships, 7 = projections, 8 = recruitment, 9 = email settings, 10 = divisions, friendlies, growth, 11 = rating at the season start, 12 = one player pool that ages and grows


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    dedupe_decision_log(conn)
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('pool_season', '0')")      # v12: kept once set
    conn.commit()


def schema_version(conn: sqlite3.Connection) -> int:
    if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='meta'").fetchone() is None:
        return 1 if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='players'").fetchone() else 0
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return int(row[0]) if row else 0


def is_seeded(db_path) -> bool:
    """True when the database has player data and accounts (schema 2 or later). Older files are
    rebuilt by the seeder; newer schema steps are applied by migrate() and keep every account."""
    if not Path(db_path).exists():
        return False
    conn = connect(db_path)
    try:
        if schema_version(conn) < 2:
            return False
        return conn.execute("SELECT COUNT(*) FROM players").fetchone()[0] > 0
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


V4_COLUMNS = {
    "players": [("positions", "TEXT"), ("height_cm", "INTEGER"), ("attrs", "TEXT"), ("ath_score", "INTEGER"),
                ("tech_score", "INTEGER"), ("def_score", "INTEGER"), ("sofifa_id", "INTEGER")],
    "lineups": [("tactics", "TEXT")],
    "fixtures": [("home_tactics", "TEXT"), ("away_tactics", "TEXT")],
}
V5_COLUMNS = {
    "live_matches": [("setup", "TEXT")],
    "tactical_decisions": [("evaluation", "TEXT"), ("momentum", "REAL")],
}
V10_COLUMNS = {
    "season_records": [("division", "TEXT")],
    "squad_players": [("growth", "REAL NOT NULL DEFAULT 0"), ("aged", "INTEGER NOT NULL DEFAULT 0")],
}
V11_COLUMNS = {
    "season_records": [("rating_at_season_start", "REAL")],
}
V12_COLUMNS = {
    "players": [("base_overall", "REAL"), ("base_age", "INTEGER"), ("birthdate", "TEXT")],
    "fantasy_leagues": [("pool_season", "INTEGER")],
    "league_members": [("pool_season", "INTEGER")],
}


def migrate(db_path, csv_path=None) -> list:
    """Upgrade an existing database in place. Never deletes accounts, squads, leagues or results."""
    conn = connect(db_path)
    steps = []
    try:
        version = schema_version(conn)
        if version == 2:
            # 2 -> 3: a manager may now belong to one league per season (the old index allowed one ever)
            conn.execute("DROP INDEX IF EXISTS idx_member_user")
            steps.append("2->3: several seasons per manager, season_records table")
        if 2 <= version < 4:
            # 3 -> 4: tactics. New columns are added (ALTER TABLE keeps every row), then filled from the CSV.
            for table, cols in V4_COLUMNS.items():
                have = _columns(conn, table)
                for name, kind in cols:
                    if name not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.commit()
            matched, missing = backfill_player_attributes(conn, csv_path)
            steps.append(f"3->4: tactics, player attributes ({matched} players filled, {missing} defaulted)")
        if 2 <= version < 5:
            # 4 -> 5: live coaching. Tables created in v4 may lack the new columns: add them (rows kept).
            create_schema(conn)
            for table, cols in V5_COLUMNS.items():
                have = _columns(conn, table)
                for name, kind in cols:
                    if name not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.commit()
            steps.append("4->5: live coaching (decision evaluation and momentum)")
        if 2 <= version < 6:
            # 5 -> 6: championships. Existing leagues become kind 'league' (the default); nothing is rewritten.
            if "kind" not in _columns(conn, "fantasy_leagues"):
                conn.execute("ALTER TABLE fantasy_leagues ADD COLUMN kind TEXT NOT NULL DEFAULT 'league'")
            conn.commit()
            steps.append("5->6: custom championships (leagues kept as kind 'league')")
        if 2 <= version < 7:
            steps.append("6->7: season projections (new tables only)")
        if 2 <= version < 8:
            steps.append("7->8: recruitment scores and shortlists (new tables only)")
        if 2 <= version < 9:
            steps.append("8->9: email settings (new table only; nobody gets email until they opt in)")
        if 2 <= version < 10:
            # 9 -> 10 (v6-C7d): divisions, friendlies, player growth. Columns are added (ALTER TABLE keeps every row:
            # old season records keep their tier and get no division, squad players start with no growth) and the
            # friendlies table is new (created with the version stamp below). Nothing is dropped: the championship,
            # projection and email tables stay, unused.
            for table, cols in V10_COLUMNS.items():
                have = _columns(conn, table)
                for name, kind in cols:
                    if name not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.commit()
            steps.append("9->10: divisions, friendlies and player growth (new columns and a new table; nothing removed)")
        if 2 <= version < 11:
            # 10 -> 11 (v6-C8b): the team rating each season started with. One nullable column (ALTER TABLE keeps
            # every row); seasons recorded before it keep NULL, because their starting squad is no longer known.
            for table, cols in V11_COLUMNS.items():
                have = _columns(conn, table)
                for name, kind in cols:
                    if name not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.commit()
            steps.append("10->11: team rating at the season start (a new nullable column on season_records; "
                         "old rows keep NULL)")
        if 2 <= version < 12:
            # 11 -> 12 (v6-C8c): one player pool that ages and grows at the season end. Columns are added (ALTER TABLE
            # keeps every row) and filled: base_overall and base_age from today's overall and age, the birthdate from
            # the CSV's dob (matched on sofifa_id; NULL when not found), pool season 0 for every league and membership.
            # The per-squad growth and aged values stay as they are, as history: they are not added to the pool.
            for table, cols in V12_COLUMNS.items():
                have = _columns(conn, table)
                for name, kind in cols:
                    if name not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.execute("UPDATE players SET base_overall = overall WHERE base_overall IS NULL")
            conn.execute("UPDATE players SET base_age = age WHERE base_age IS NULL")
            conn.execute("UPDATE fantasy_leagues SET pool_season = 0 WHERE pool_season IS NULL")
            conn.execute("UPDATE league_members SET pool_season = 0 WHERE pool_season IS NULL")
            conn.commit()
            filled = backfill_birthdates(conn, csv_path)
            steps.append(f"11->12: one player pool that ages and grows at the season end (new columns on players, "
                         f"leagues and memberships, a pool_history table; {filled} birthdates from the CSV; per-squad "
                         f"growth kept as history, no longer added)")
        if 2 <= version < SCHEMA_VERSION:
            create_schema(conn)          # CREATE ... IF NOT EXISTS for new tables, then stamps the version
        removed = dedupe_decision_log(conn)
        if removed is not None:
            steps.append(f"v6-A2: one decision-log row per pause ({removed} duplicate rows removed, unique index added)")
        return steps
    finally:
        conn.close()


def backfill_birthdates(conn: sqlite3.Connection, csv_path=None) -> int:
    """v6-C8c: the dob of every player still without a birthdate, from the CSV matched on sofifa_id. Idempotent and
    non-destructive (only NULL birthdates are filled). Returns the number filled; 0 when the CSV is missing."""
    import csv as _csv
    from backend import config
    missing = conn.execute("SELECT id, sofifa_id FROM players WHERE birthdate IS NULL AND sofifa_id IS NOT NULL").fetchall()
    path = Path(csv_path or config.PLAYERS_CSV)
    if not missing or not path.exists():
        return 0
    dob = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in _csv.DictReader(fh):
            try:
                dob[int(r["sofifa_id"])] = date.fromisoformat((r.get("dob") or "").strip()).isoformat()
            except (KeyError, TypeError, ValueError):
                continue
    updates = [(dob[p[1]], p[0]) for p in missing if p[1] in dob]
    conn.executemany("UPDATE players SET birthdate = ? WHERE id = ? AND birthdate IS NULL", updates)
    conn.commit()
    return len(updates)


DECISION_UNIQUE_INDEX = "idx_decisions_one_per_pause"


def dedupe_decision_log(conn: sqlite3.Connection):
    """Idempotent v6-A2 step: delete duplicate decision-log rows (keep the lowest id per fixture, user,
    phase and minute), then add a unique index so duplicates can never be written again.
    Returns the number of rows removed, or None when the index already existed (nothing to do)."""
    if conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'tactical_decisions'").fetchone() is None:
        return None
    if conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?", (DECISION_UNIQUE_INDEX,)).fetchone():
        return None
    cur = conn.execute("DELETE FROM tactical_decisions WHERE id NOT IN (SELECT MIN(id) FROM tactical_decisions "
                       "GROUP BY fixture_id, user_id, phase, minute)")
    conn.execute(f"CREATE UNIQUE INDEX {DECISION_UNIQUE_INDEX} ON tactical_decisions(fixture_id, user_id, phase, minute)")
    conn.commit()
    return cur.rowcount


def backfill_player_attributes(conn: sqlite3.Connection, csv_path) -> tuple:
    """Fill the v4 player columns of an existing database from the CSV. Rows are matched on
    (club, name, age, overall, shirt number) - the values the seeder stored - with a looser
    (club, name) fallback; anything not found gets neutral default scores."""
    import csv as _csv
    from backend import config
    from backend.services.attributes import MISSING_VALUE, compute_scores, player_columns

    path = Path(csv_path or config.PLAYERS_CSV)
    strict, loose = {}, {}
    if path.exists():
        with open(path, newline="", encoding="utf-8") as fh:
            for r in _csv.DictReader(fh):
                club = (r.get("club_name") or "").strip()
                if not club:
                    continue
                name = (r.get("short_name") or r.get("long_name") or "Unknown").strip()
                try:
                    key = (club, name, max(16, int(r["age"])), int(r["overall"]),
                           int(float(r.get("team_jersey_number") or 99)) or 99)
                except (TypeError, ValueError):
                    continue
                strict.setdefault(key, r)
                loose.setdefault((club, name), r)
    rows = conn.execute("SELECT p.id, p.name, p.age, p.overall, p.shirt_number, p.source_position, t.name AS club "
                        "FROM players p JOIN teams t ON t.id = p.team_id").fetchall()
    matched = missing = 0
    updates = []
    for p in rows:
        r = strict.get((p["club"], p["name"], p["age"], p["overall"], p["shirt_number"])) or loose.get((p["club"], p["name"]))
        if r is not None:
            cols = player_columns(r)
            matched += 1
        else:
            attrs = {k: MISSING_VALUE for k in ("sprint_speed", "acceleration", "stamina", "short_passing", "ball_control",
                                                "dribbling", "heading", "strength", "interceptions", "standing_tackle")}
            attrs["height_cm"] = 180
            positions = p["source_position"] or ""
            cols = {"positions": positions, "height_cm": 180, "attrs": json.dumps(attrs), "sofifa_id": None,
                    **compute_scores(attrs, positions)}
            missing += 1
        updates.append((cols["positions"], cols["height_cm"], cols["attrs"], cols["ath_score"], cols["tech_score"],
                        cols["def_score"], cols["sofifa_id"], p["id"]))
    conn.executemany("UPDATE players SET positions=?, height_cm=?, attrs=?, ath_score=?, tech_score=?, def_score=?, "
                     "sofifa_id=? WHERE id=?", updates)
    store_fit_thresholds(conn)
    conn.commit()
    return matched, missing


def store_fit_thresholds(conn: sqlite3.Connection) -> dict:
    """Percentile cut-offs of each score among full-backs and centre-backs (meta 'fit_thresholds')."""
    from backend.services.attributes import DEFENDER_POSITIONS, position_list
    from backend.tactics import FIT_GOOD_PERCENTILE, FIT_OK_PERCENTILE
    pool = [r for r in conn.execute("SELECT positions, ath_score, tech_score, def_score FROM players "
                                    "WHERE ath_score IS NOT NULL")
            if DEFENDER_POSITIONS & set(position_list(r["positions"]))]
    thresholds = {}
    for score in ("ath_score", "tech_score", "def_score"):
        values = sorted(r[score] for r in pool) or [50]
        pick = lambda q: values[min(len(values) - 1, int(q * len(values)))]
        thresholds[score] = {"good": pick(FIT_GOOD_PERCENTILE), "ok": pick(FIT_OK_PERCENTILE), "pool": len(values)}
    thresholds["roles"] = role_thresholds(conn)
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('fit_thresholds', ?)", (json.dumps(thresholds),))
    return thresholds


def role_thresholds(conn: sqlite3.Connection) -> dict:
    """v6-C2: percentile cut-offs of every role score among the players of the role's position group."""
    from backend.services.attributes import ROLE_GROUP, ROLE_GROUP_POSITIONS, position_list, role_score
    from backend.tactics import DEFAULT_ROLE_THRESHOLDS, FIT_GOOD_PERCENTILE, FIT_OK_PERCENTILE
    players = [(set(position_list(r["positions"])), json.loads(r["attrs"]))
               for r in conn.execute("SELECT positions, attrs FROM players WHERE attrs IS NOT NULL")]
    out = {}
    for role, group in ROLE_GROUP.items():
        want = ROLE_GROUP_POSITIONS[group]
        values = sorted(s for s in (role_score(a, role) for pos, a in players if want & pos) if s is not None)
        if not values:
            out[role] = dict(DEFAULT_ROLE_THRESHOLDS[role], pool=0)
            continue
        pick = lambda q: values[min(len(values) - 1, int(q * len(values)))]
        out[role] = {"good": pick(FIT_GOOD_PERCENTILE), "ok": pick(FIT_OK_PERCENTILE), "pool": len(values)}
    return out


def fit_thresholds(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT value FROM meta WHERE key = 'fit_thresholds'").fetchone()
    if row is None:
        return store_fit_thresholds(conn)
    stored = json.loads(row[0])
    if "roles" not in stored:            # a database from before v6-C2: computed here, stored by ensure_role_attributes
        stored["roles"] = role_thresholds(conn)
    return stored


def ensure_role_attributes(conn: sqlite3.Connection, csv_path=None):
    """v6-C2 (tactical roles): add the attributes the role fits need (crossing, finishing, long passing, vision,
    positioning, agility, composure, marking) to players.attrs of a database built before v6-C2, from the CSV
    matched on sofifa_id, then store the role-fit cut-offs. Idempotent and non-destructive: existing keys stay, no
    column is added and the schema version stays 8. Returns the number of players filled, or None if nothing to do."""
    import csv as _csv
    from backend import config
    from backend.services.attributes import ROLE_ATTRIBUTE_PROXY, ROLE_ATTRIBUTES, extract_attrs, _num

    rows = conn.execute("SELECT id, sofifa_id, attrs FROM players WHERE attrs IS NOT NULL").fetchall()
    if not rows:
        return None
    if all(k in json.loads(rows[0]["attrs"]) for k in ROLE_ATTRIBUTES):
        row = conn.execute("SELECT value FROM meta WHERE key = 'fit_thresholds'").fetchone()
        if row is None or "roles" not in json.loads(row[0]):
            store_fit_thresholds(conn)                        # the role cut-offs were never stored
            conn.commit()
        return None
    by_sofifa = {}
    path = Path(csv_path or config.PLAYERS_CSV)
    if path.exists():
        with open(path, newline="", encoding="utf-8") as fh:
            for r in _csv.DictReader(fh):
                sid = int(_num(r.get("sofifa_id"), 0))
                if sid:
                    by_sofifa[sid] = r
    updates, filled = [], 0
    for p in rows:
        attrs = json.loads(p["attrs"])
        src = by_sofifa.get(p["sofifa_id"]) if p["sofifa_id"] else None
        extra = extract_attrs(src) if src is not None else {}
        for key in ROLE_ATTRIBUTES:
            if key not in attrs:
                attrs[key] = extra.get(key, attrs.get(ROLE_ATTRIBUTE_PROXY[key], 50))
        filled += src is not None
        updates.append((json.dumps(attrs), p["id"]))
    conn.executemany("UPDATE players SET attrs = ? WHERE id = ?", updates)
    store_fit_thresholds(conn)
    conn.commit()
    return filled
