"""
v6-C8 upgrade check (a verification aid; the services never use this file). Run from the tfa_website folder:

    python -m tools.verification.c8_migration_check --copy-of <your football.db> [--keep <folder>]

It copies the football.db you name (and the secret_key next to it) into a new folder, so the file you name is only
read. Then it starts the two services of this build as real processes on free ports, joined by HTTP with a random
TFA_INTERNAL_SECRET (never printed), waits until the recruitment service has made its one-time copy of the recruitment
rows through the web app, and compares every row of the four recruitment tables: football.db before, football.db after
(must be unchanged) and recruitment.db (must be equal). It prints the counts and exits 0 when everything matches.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TABLES = {
    "recruitment_versions": ("version", "scored_at", "source", "synced_at", "counts", "typical_error_median",
                             "typical_error_band", "band_percentile", "is_current"),
    "recruitment_scores": ("player_id", "sofifa_id", "market_value_eur", "model_value_eur", "gap_pct", "table_gap_pct",
                           "cluster_id", "cluster_name", "is_anomaly", "is_goalkeeper", "position_group", "version"),
    "recruitment_syncs": ("id", "user_id", "source", "version", "scored_at", "status", "stage", "progress", "rows_read",
                          "error_category", "error_message", "summary", "seconds", "started_at", "finished_at"),
    "recruitment_shortlist": ("id", "user_id", "player_id", "note", "added_at", "version_added"),
}
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def rows(db: Path, table: str):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is None:
            return None
        return conn.execute(f"SELECT {', '.join(TABLES[table])} FROM {table} ORDER BY rowid").fetchall()
    finally:
        conn.close()


def wait_for(url: str, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            NO_PROXY.open(url, timeout=2).read()
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"no answer from {url} after {seconds:.0f} s")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--copy-of", required=True, help="the football.db to copy (it is only read)")
    ap.add_argument("--keep", help="work in this folder and keep it (default: a temporary folder)")
    args = ap.parse_args(argv)
    source = Path(args.copy_of).resolve()
    work = Path(args.keep).resolve() if args.keep else Path(tempfile.mkdtemp(prefix="c8check_"))
    work.mkdir(parents=True, exist_ok=True)
    football, recruitment_db = work / "football.db", work / "recruitment.db"
    if football.exists() or recruitment_db.exists():
        raise SystemExit(f"{work} already holds a database; name an empty folder")
    shutil.copy2(source, football)
    if (source.parent / "secret_key").exists():
        shutil.copy2(source.parent / "secret_key", work / "secret_key")
    before = {t: rows(football, t) for t in TABLES}

    web_port, rec_port = free_port(), free_port()
    env = {**os.environ, "TFA_INTERNAL_SECRET": secrets.token_hex(32), "PYTHONUNBUFFERED": "1"}
    env.pop("RECRUITMENT_SOURCE_FILE", None)
    rec_env = {**env, "TFA_RECRUITMENT_DB": str(recruitment_db), "TFA_PORT": str(rec_port),
               "TFA_MAIN_URL": f"http://127.0.0.1:{web_port}"}
    web_env = {**env, "TFA_DB": str(football), "TFA_PORT": str(web_port),
               "TFA_RECRUITMENT_URL": f"http://127.0.0.1:{rec_port}"}
    logs = {name: open(work / f"{name}.log", "w") for name in ("recruitment", "main")}
    procs = [subprocess.Popen([sys.executable, "-m", "recruitment"], cwd=ROOT, env=rec_env, stdout=logs["recruitment"],
                              stderr=subprocess.STDOUT),
             subprocess.Popen([sys.executable, "run.py"], cwd=ROOT, env=web_env, stdout=logs["main"],
                              stderr=subprocess.STDOUT)]
    try:
        wait_for(f"http://127.0.0.1:{rec_port}/healthz", 60)
        wait_for(f"http://127.0.0.1:{web_port}/healthz", 300)
        record = None
        end = time.monotonic() + 180
        while time.monotonic() < end and record is None:      # the service's start-up thread retries every few seconds
            time.sleep(1)
            if recruitment_db.exists():
                conn = sqlite3.connect(f"file:{recruitment_db}?mode=ro", uri=True)
                try:
                    found = conn.execute("SELECT value FROM meta WHERE key = 'legacy_copy'").fetchone()
                except sqlite3.OperationalError:
                    found = None
                finally:
                    conn.close()
                record = json.loads(found[0]) if found else None
        if record is None:
            raise SystemExit("the recruitment service did not make its copy in 180 s (see recruitment.log)")
        meta = json.loads(NO_PROXY.open(f"http://127.0.0.1:{web_port}/api/meta", timeout=5).read())
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        for f in logs.values():
            f.close()

    after = {t: rows(football, t) for t in TABLES}
    copied = {t: rows(recruitment_db, t) for t in TABLES}
    ok = True
    print(f"Copied from {source} into {work}")
    print(f"Builds: web app {meta['build']}, recruitment service {meta['recruitment']['build']}")
    print(f"{'table':24} {'football.db before':>18} {'football.db after':>18} {'recruitment.db':>15}  every row equal")
    for t in TABLES:
        b, a, c = before[t], after[t], copied[t]
        same = b is not None and a == b and c == b
        ok &= same or (b is None and c == [])
        n = lambda x: "missing" if x is None else f"{len(x):,}"
        print(f"{t:24} {n(b):>18} {n(a):>18} {n(c):>15}  {'yes' if same else 'NO'}")
    conn = sqlite3.connect(f"file:{football}?mode=ro", uri=True)
    marker = conn.execute("SELECT value FROM meta WHERE key = 'recruitment_tables'").fetchone()
    schema = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
    conn.close()
    print(f"football.db schema version {schema}; meta recruitment_tables: {marker[0] if marker else 'MISSING'}")
    print(f"recruitment.db legacy_copy: {json.dumps(record)}")
    ok &= schema == "10" and marker is not None and record.get("copied") is True
    print("RESULT:", "every row copied, football.db unchanged" if ok else "MISMATCH")
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
