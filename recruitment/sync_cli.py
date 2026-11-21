"""
Recruitment scores from the command line (chunk 6; a tool of the recruitment service since v6-C8). Run from the
tfa_website folder, or in Docker with  docker compose exec recruitment python -m recruitment.sync_cli ...

    python -m recruitment.sync_cli --status          local copy, remote version, update available?
    python -m recruitment.sync_cli                   sync the newest version from Databricks
    python -m recruitment.sync_cli --from-file X.csv sync from a CSV with the same 13 columns

Databricks settings come from DATABRICKS_HOST, DATABRICKS_HTTP_PATH, DATABRICKS_TOKEN (and optionally
RECRUITMENT_TABLE). The token is never printed and the host is shown masked.

It writes the recruitment service's database (TFA_RECRUITMENT_DB). Matching a score to a player needs the copy of
the web app's player catalogue: when the service has not made it yet, this tool asks the web app for it (TFA_MAIN_URL
and TFA_INTERNAL_SECRET, as the service does).
"""
from __future__ import annotations

import argparse
import logging

from recruitment import config, db, store, sync
from recruitment.bootstrap import Bootstrap
from recruitment.db import connect
from recruitment.errors import Unavailable
from recruitment.service import RecruitmentService, Runtime
from recruitment.source import FileSource, source_from_env
from recruitment.webapp import WebApp
from shared import signing


def describe(d) -> str:
    if d.get("kind") == "databricks":
        return f"Databricks ({d.get('host') or 'host not set'}, table {d.get('table')})"
    if d.get("kind") == "file":
        return f"the file {d.get('file')}"
    return d.get("kind", "?")


def summary_lines(c, seconds=None) -> list:
    pct = lambda v: "-" if v is None else f"±{v:.1f}%"
    return [f"  rows read ....................... {c.get('rows_read', 0):,}",
            f"  matched app players ............. {c.get('matched', 0):,}",
            f"  skipped (no app player) ......... {c.get('skipped_no_app_player', 0):,}",
            f"  no market price ................. {c.get('no_market_price', 0):,}",
            f"  unclustered ..................... {c.get('unclustered', 0):,}",
            f"  anomalies ....................... {c.get('anomalies', 0):,}",
            f"  app players without a score ..... {c.get('without_score', 0):,}",
            f"  largest gap cross-check diff .... {c.get('gap_check_max_diff', 0):.4f} percentage points",
            f"  typical model error ............. median {pct(c.get('typical_error_median'))}, "
            f"{c.get('band_percentile', 80)}th percentile {pct(c.get('typical_error_band'))}",
            f"  seconds ......................... {c.get('seconds', seconds) or 0:.2f}"]


def print_status(st) -> int:
    local, remote = st["local"], st["remote"]
    if local:
        print(f"Local copy : {local['version']} (scored {local['scored_at']}), synced {local['synced_at']} from "
              f"{local['source']}, {local['counts'].get('matched', 0):,} players")
    else:
        print("Local copy : none yet")
    where = describe(remote["source"])
    if remote["state"] == "ok":
        print(f"Remote     : ok - {remote['version']} (scored {remote['scored_at']}) on {where}")
    else:
        print(f"Remote     : {remote['state']} - {remote['message']} [{where}]")
    print(f"Update available: {'yes' if st['update_available'] else 'no'}")
    if st.get("update_refused"):
        print(f"Note: {st['update_refused']['version']} was refused: {st['update_refused']['reason']}")
    return 0 if remote["state"] == "ok" else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sync the recruitment scores (the owner's Databricks model output).")
    ap.add_argument("--status", action="store_true", help="show the local copy and the remote version")
    ap.add_argument("--from-file", metavar="CSV", help="sync from a CSV with the same 13 columns")
    ap.add_argument("--db", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    db_path = args.db or str(config.DB_PATH)
    db.prepare(db_path)
    if not args.status:
        try:                                     # the catalogue (and the one-time copy) before the first sync
            Bootstrap(db_path, WebApp(config.MAIN_URL, signing.secret_from_env())).ensure()
        except Unavailable as e:
            print(f"The web app could not be asked for the player catalogue ({e}). Start the web app, check "
                  f"TFA_MAIN_URL and {signing.SECRET_ENV}, and try again.")
            return 2
    source = FileSource(args.from_file) if args.from_file else source_from_env()
    runtime = Runtime(lambda: source)
    conn = connect(db_path)
    try:
        svc = RecruitmentService(conn, db_path, runtime)
        if args.status:
            return print_status(svc.status(force=True))
        job_id, created = store.start_job(conn, None, source.kind)
        if not created:
            print("A sync is already running (started from the web page). Try again when it has finished.")
            return 2
        print(f"Syncing from {describe(source.describe())} ...")

        def on_stage(stage, info):
            if stage == "reading":
                print(f"  newest version: {info['version']} (scored {info['scored_at']}); reading rows ...")
            elif stage == "saving":
                print(f"  {info['rows']:,} rows read; validating and saving ...")

        job = sync.run(db_path, job_id, source, runtime.sync_timeout, on_stage)
        if job["status"] == "done":
            print(f"Synced {job['version']} (scored {job['scored_at']}) from {job['source']}:")
            print("\n".join(summary_lines(job["summary"] or {}, job.get("seconds"))))
            return 0
        if job["status"] == "refused":
            print(f"Refused {job['version']}: {job['error_message']} The saved copy was kept.")
            if job.get("summary"):
                print("\n".join(summary_lines(job["summary"], job.get("seconds"))))
            return 1
        print(f"Failed ({job['error_category']}): {job['error_message']} The saved copy was kept.")
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
