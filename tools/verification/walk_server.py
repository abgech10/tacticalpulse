"""
Walkthrough server for chunk 6 (a verification aid; the app itself never uses this file).

    python -m tools.verification.walk_server <work folder>

Runs the real app on <work>/walk.db (created on the first start) at http://127.0.0.1:5000 with a score source
that can be switched while it runs, by writing one word to <work>/mode.txt:

    unconfigured   Databricks with no variables set (the empty state)
    slow           <work>/recruitment_scores_FIXTURE.csv, read slowly so the sync stages can be seen
    file           the same CSV at full speed
    dbx_down       a fake Databricks whose host cannot be reached (fails after 2 s; no network is used)

The fake Databricks values below are made up; the token is never shown, logged or stored by the app.
"""
import logging
import sys
import time
from pathlib import Path

from backend.main import create_app
from backend.recruitment.source import DatabricksSource, FileSource

FAKE_HOST = "dbc-7f3a9c2e-41d8.cloud.databricks.com"
FAKE_PATH = "/sql/1.0/warehouses/0123456789abcdef"
FAKE_TOKEN = "not-a-real-token-walkthrough-only"


class SlowFile(FileSource):
    """The CSV source, slowed down like a warehouse that is waking up (1 s) and a read in six batches."""

    def latest_version(self, timeout):
        time.sleep(1.0)
        return super().latest_version(timeout)

    def fetch(self, version, timeout, on_progress=None):
        rows = super().fetch(version, timeout)
        step = max(1, len(rows) // 6)
        for done in range(step, len(rows) + step, step):
            time.sleep(0.7)
            if on_progress:
                on_progress(min(done, len(rows)))
        return rows


def unreachable(**_):
    time.sleep(2.0)
    raise ConnectionError(f"HTTPSConnectionPool(host='{FAKE_HOST}', port=443): Max retries exceeded "
                          "(NewConnectionError: Name or service not known)")


def main():
    work = Path(sys.argv[1]).resolve()
    csv_path = work / "recruitment_scores_FIXTURE.csv"
    mode_file = work / "mode.txt"
    sources = {"unconfigured": DatabricksSource.from_env({}), "slow": SlowFile(csv_path), "file": FileSource(csv_path),
               "dbx_down": DatabricksSource(FAKE_HOST, FAKE_PATH, FAKE_TOKEN, connect=unreachable)}

    def factory():
        mode = mode_file.read_text().strip() if mode_file.exists() else "file"
        return sources[mode]

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    create_app(db_path=work / "walk.db", recruitment_source=factory).run(host="127.0.0.1", port=5000, debug=False,
                                                                        threaded=True)


if __name__ == "__main__":
    main()
