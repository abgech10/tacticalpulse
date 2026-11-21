"""Run the app on a given database file and port (a verification aid; the app itself never uses this file).

    RECRUITMENT_SOURCE_FILE=<csv> python -m tools.verification.serve <db file> <port>
"""
import logging
import sys

from backend.main import create_app

logging.basicConfig(level=logging.INFO)          # as run.py does, so the build line and the upgrade log are shown

app = create_app(db_path=sys.argv[1])
app.run(host="127.0.0.1", port=int(sys.argv[2]), threaded=True)
