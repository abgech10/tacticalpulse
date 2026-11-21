"""Configuration of the recruitment service (v6-C8). Everything that differs between a laptop and Docker comes from
the environment; nothing secret is written here."""
import os
from pathlib import Path

SERVICE = "recruitment"

# Shown in the Recruitment page footer and in /api/meta, so the owner can tell which build of this service runs.
BUILD = "v6-C8"

PACKAGE_DIR = Path(__file__).resolve().parent                     # recruitment/
REPO_DIR = PACKAGE_DIR.parent                                     # tfa_website/ (in Docker: /app)

# This service's own database. No other service opens it, and this service opens no other service's file.
DB_PATH = Path(os.environ.get("TFA_RECRUITMENT_DB", PACKAGE_DIR / "data" / "recruitment.db"))

# Where the web app answers this service's signed calls (the squad, signing, the catalogue, the one-time copy).
# In Docker Compose: http://main:5000 (the service name on the shared network).
MAIN_URL = os.environ.get("TFA_MAIN_URL", "http://127.0.0.1:5000")

HOST = os.environ.get("TFA_HOST", "127.0.0.1")                   # Docker: 0.0.0.0
PORT = int(os.environ.get("TFA_PORT", "5001"))

# The FIFA 21 players file, read only by the synthetic score builder (recruitment/fixture.py, tests and demos).
# The running service never reads it: its player names, clubs and prices come from the web app.
PLAYERS_CSV = Path(os.environ.get("PLAYERS_CSV", REPO_DIR / "dataset" / "dataset" / "players_21.csv"))

WEBAPP_TIMEOUT_S = 10.0          # GUESS: deadline of one call to the web app (the catalogue is the largest, ~2 MB)
BOOTSTRAP_RETRY_S = (2, 4, 8, 15, 30, 60)   # GUESS: waits between start-up attempts while the web app is not up yet
EXPORT_PAGE = 5000               # GUESS: rows per page of the one-time copy from football.db
