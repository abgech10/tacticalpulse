"""
v6-C8c upgrade check (a verification aid; the app never uses this file). Run from the tfa_website folder:

    python -m tools.verification.c8c_upgrade_check --copy-of <your football.db>

It copies the football.db you name (and the secret_key next to it) into a temporary folder, so the file you name is
only read. Then it opens the copy with this build, as `python run.py` does (schema 11 -> 12: one player pool that ages
and grows), and compares: the row count of every table before and after (players, squad_players, season_records and
fantasy_leagues first), every old player value, base_overall and base_age set from today's overall and age, the
birthdates taken from the CSV, every squad row with its per-squad growth kept as history, and the schema version. It
also shows each manager's team rating as v6-C8b showed it (per-squad growth added) and as this build shows it (the
pool's values, the growth no longer added). Exit code 0 when everything matches.
"""
from __future__ import annotations

import argparse
import logging
import shutil
import sqlite3
import tempfile
from pathlib import Path

FIRST = ("players", "squad_players", "season_records", "fantasy_leagues")


def snapshot(db: Path):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE "
                                             "'sqlite_%' ORDER BY name")]
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
        cols = [r[1] for r in conn.execute("PRAGMA table_info(players)")]
        old_cols = [c for c in cols if c not in ("base_overall", "base_age", "birthdate")]
        players = conn.execute(f"SELECT {', '.join(old_cols)} FROM players ORDER BY id").fetchall()
        squads = conn.execute("SELECT * FROM squad_players ORDER BY user_id, player_id").fetchall()
        records = conn.execute("SELECT * FROM season_records ORDER BY id").fetchall()
        return {"version": version, "counts": counts, "players": players, "squads": squads, "records": records,
                "columns": cols}
    finally:
        conn.close()


def ratings_v6c8b(db: Path):
    """Each manager's team rating as v6-C8b computed it: the best XI on overall + his per-squad growth."""
    from backend.services.squad_service import squad_strength
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        out = {}
        for uid, name in conn.execute("SELECT id, username FROM users ORDER BY id"):
            rows = conn.execute("SELECT p.role, p.overall, s.growth FROM squad_players s JOIN players p ON p.id = s.player_id "
                                "WHERE s.user_id = ?", (uid,)).fetchall()
            out[name] = squad_strength([{"role": r, "overall": round(max(1.0, min(99.0, o + (g or 0))), 1)}
                                        for r, o, g in rows]) if rows else None
        return out
    finally:
        conn.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--copy-of", required=True, help="the football.db to copy (it is only read)")
    args = ap.parse_args(argv)
    source = Path(args.copy_of).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "football.db"
        shutil.copy2(source, db)
        if (source.parent / "secret_key").exists():
            shutil.copy2(source.parent / "secret_key", Path(tmp) / "secret_key")
        before = snapshot(db)
        old_ratings = ratings_v6c8b(db)

        from backend import config
        from backend.db.database import SCHEMA_VERSION
        from backend.main import create_app
        lines = []
        handler = logging.Handler()
        handler.emit = lambda r: lines.append(r.getMessage())
        root = logging.getLogger()
        root.addHandler(handler)
        root.setLevel(logging.INFO)
        app = create_app(db_path=db)                                  # what run.py does
        root.removeHandler(handler)
        after = snapshot(db)

        print(f"Copied {source}")
        print(f"This build {config.BUILD}: schema {before['version']} -> {after['version']}")
        for line in lines:
            if "upgraded" in line.lower():
                print(f"  log: {line}")
        print(f"  {'table':24} {'before':>8} {'after':>8}")
        order = list(FIRST) + sorted(t for t in before["counts"] if t not in FIRST)
        for t in order:
            if t in before["counts"]:
                mark = "" if before["counts"][t] == after["counts"].get(t) else "   <-- differs"
                print(f"  {t:24} {before['counts'][t]:>8} {after['counts'].get(t, '-'):>8}{mark}")
        new_tables = sorted(t for t in after["counts"] if t not in before["counts"])
        listed = ", ".join("%s (%d rows)" % (t, after["counts"][t]) for t in new_tables)
        print(f"  new tables: {listed or 'none'}")
        lost = {t: (n, after["counts"].get(t)) for t, n in before["counts"].items() if after["counts"].get(t) != n}
        if lost.get("meta") and after["counts"]["meta"] == before["counts"]["meta"] + 1:
            lost.pop("meta")                                          # one new key, the pool season (checked below)
            print("  meta: one new key, pool_season")

        conn = sqlite3.connect(db)
        same_players = after["players"] == before["players"]
        base_ok = conn.execute("SELECT COUNT(*) FROM players WHERE base_overall IS NULL OR base_overall != overall "
                               "OR base_age IS NULL OR base_age != age").fetchone()[0] == 0
        births = conn.execute("SELECT COUNT(*) FROM players WHERE birthdate IS NOT NULL").fetchone()[0]
        pool_season = conn.execute("SELECT value FROM meta WHERE key = 'pool_season'").fetchone()
        tags = conn.execute("SELECT (SELECT COUNT(*) FROM fantasy_leagues WHERE pool_season IS NULL), "
                            "(SELECT COUNT(*) FROM league_members WHERE pool_season IS NULL)").fetchone()
        grown = conn.execute("SELECT COUNT(*) FROM squad_players WHERE growth != 0 OR aged != 0").fetchone()[0]
        print(f"  players: every old value unchanged: {same_players}; base_overall = overall and base_age = age for "
              f"every player: {base_ok}; birthdates from the CSV: {births} of {after['counts']['players']}")
        print(f"  squad_players: every row unchanged: {after['squads'] == before['squads']} ({grown} rows keep their "
              f"per-squad growth as history)")
        print(f"  season_records: every row unchanged: {after['records'] == before['records']}")
        print(f"  pool season {pool_season[0] if pool_season else None}; leagues and memberships without a pool season: "
              f"{tags[0]} and {tags[1]}")
        ok = (not lost and after["version"] == str(SCHEMA_VERSION) and same_players and base_ok
              and after["squads"] == before["squads"] and after["records"] == before["records"]
              and pool_season == ("0",) and tags == (0, 0))

        names = [r[0] for r in conn.execute("SELECT username FROM users ORDER BY id")]
        for name in names:                                            # the owner's accounts, read back (password-free)
            c = app.test_client()
            with c.session_transaction() as s:
                s["user_id"] = conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]
            squad = c.get("/api/squad").get_json()
            pool_overall = dict(conn.execute("SELECT id, overall FROM players").fetchall())
            reads_pool = all(p["overall"] == pool_overall[p["id"]] for p in squad["players"])
            print(f"  {name}: team rating {old_ratings.get(name)} in v6-C8b (per-squad growth added) -> "
                  f"{squad['rating']['value']} now (the pool's values; {squad['rating']['season']} season); "
                  f"squad reads the pool: {reads_pool}")
            ok = ok and reads_pool and squad["rating"]["value"] == squad["strength"]
        conn.close()
        print("RESULT:", "every row kept, schema 12, base values set, growth kept as history" if ok else f"PROBLEM {lost}")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
