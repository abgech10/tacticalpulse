"""
v6-C8b upgrade check (a verification aid; the app never uses this file). Run from the tfa_website folder:

    python -m tools.verification.c8b_upgrade_check --copy-of <your football.db>

It copies the football.db you name (and the secret_key next to it) into a temporary folder, so the file you name is
only read. Then it opens the copy with this build, as `python run.py` does (schema 10 -> 11: the nullable column
season_records.rating_at_season_start), and compares: the row count of every table before and after, every
season_records row (unchanged, the new column NULL), and the schema version. It also reads each manager's team rating
back through the API. Exit code 0 when everything matches.
"""
from __future__ import annotations

import argparse
import logging
import shutil
import sqlite3
import tempfile
from pathlib import Path


def snapshot(db: Path):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE "
                                             "'sqlite_%' ORDER BY name")]
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
        records = conn.execute("SELECT * FROM season_records ORDER BY id").fetchall()
        columns = [r[1] for r in conn.execute("PRAGMA table_info(season_records)")]
        return version, counts, records, columns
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
        v_before, before, records_before, cols_before = snapshot(db)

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
        v_after, after, records_after, cols_after = snapshot(db)

        print(f"Copied {source}")
        print(f"This build {config.BUILD}: schema {v_before} -> {v_after}")
        for line in lines:
            if "upgraded" in line.lower():
                print(f"  log: {line}")
        print(f"  {'table':24} {'before':>8} {'after':>8}")
        for t in sorted(before):
            mark = "" if before[t] == after.get(t) else "   <-- differs"
            print(f"  {t:24} {before[t]:>8} {after.get(t, '-'):>8}{mark}")
        lost = {t: (n, after.get(t)) for t, n in before.items() if after.get(t) != n}
        new_cols = [c for c in cols_after if c not in cols_before]
        same_rows = [tuple(r) for r in records_after] == [tuple(r) + (None,) * len(new_cols) for r in records_before]
        print(f"  season_records: {len(records_before)} rows before, {len(records_after)} after; new column(s) {new_cols}; "
              f"every old row unchanged with the new column NULL: {same_rows}")
        ok = not lost and v_after == str(SCHEMA_VERSION) and new_cols == ["rating_at_season_start"] and same_rows

        conn = sqlite3.connect(db)
        names = [r[0] for r in conn.execute("SELECT username FROM users ORDER BY id")]
        conn.close()
        for name in names:                                            # the owner's accounts, read back (password-free)
            c = app.test_client()
            with c.session_transaction() as s:
                s["user_id"] = sqlite3.connect(db).execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]
            squad = c.get("/api/squad").get_json()
            print(f"  {name}: team rating {squad['rating']}")
            ok = ok and squad["rating"]["value"] == squad["strength"]
        print("RESULT:", "every row kept, schema 11, old season records NULL" if ok else f"PROBLEM {lost}")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
