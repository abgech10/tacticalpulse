"""Project configuration (paths and the formations offered by the UI)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent          # tfa_website/
FRONTEND_DIR = BASE_DIR / "frontend"
DB_PATH = Path(os.environ.get("TFA_DB", BASE_DIR / "backend" / "db" / "football.db"))
PLAYERS_CSV = Path(os.environ.get("PLAYERS_CSV", BASE_DIR / "dataset" / "dataset" / "players_21.csv"))

# defenders-midfielders-attackers (the engine reads the formation as 3 numbers)
FORMATIONS = ["4-4-2", "4-3-3", "3-5-2", "5-3-2", "4-5-1", "3-4-3"]
DEFAULT_FORMATION = "4-3-3"
BENCH_SIZE = 7

# Shown in every page footer and logged at start, so the owner can tell which build runs.
BUILD = "v6-C8c"

# v6-C8: Recruitment runs as its own service. Where it answers (Docker Compose: http://recruitment:5001). Both services
# sign their calls to each other with TFA_INTERNAL_SECRET, read from the environment only (shared/signing.py).
RECRUITMENT_URL = os.environ.get("TFA_RECRUITMENT_URL", "http://127.0.0.1:5001")
HOST = os.environ.get("TFA_HOST", "127.0.0.1")       # run.py; Docker: 0.0.0.0
PORT = int(os.environ.get("TFA_PORT", "5000"))

# ------------------------------------------------------------------ v6-C7d (chunk 7c): seasons, divisions, growth
# Every number below is a GUESS, kept in this one place so the balance can be tuned later.
# Divisions A (top) to E by team rating = squad_strength(): the mean overall of the best XI.
# A team exactly on a cut point is in the higher division. Measured with tools/verification/divisions_measure.py.
DIVISION_CUTS = [("A", 75.0), ("B", 71.0), ("C", 68.5), ("D", 66.0), ("E", 0.0)]   # quintiles of the 681 real clubs (fresh seed)   # measured, see README v6-C7d
DIVISION_GAP = 1.5                 # GUESS: each division's average at least this far above the next one down
DIVISION_TITLE_POINTS = {"A": 5, "B": 4, "C": 3, "D": 2, "E": 1}                  # GUESS: points per title
FRIENDLY_PER_DAY = 5               # GUESS: friendlies per manager per day (UTC day)

# Growth and ageing, once per season at the season-end step (backend/growth.py). Simple, documented rules of this
# project, not FIFA's own. Changes are in overall points (1-99); the engine reads rating = overall / 10.
GROW_YOUNG = 3.0                   # GUESS: age 21 and under (the table starts at 18; younger players count as 18-21)
GROW_PRIME = 1.0                   # GUESS: age 22 to 25
DECLINE_EARLY = 1.0                # GUESS: age 30 to 33 (taken off)
DECLINE_LATE = 2.0                 # GUESS: age 34 and 35
DECLINE_OLD = 3.0                  # GUESS: age 36 and over
GROW_GOAL = 0.15                   # GUESS: per league goal in the season
GROW_ASSIST = 0.08                 # GUESS: per league assist in the season
GROW_PERF_CAP = 2.0                # GUESS: goals and assists together add at most this much
DIVISION_GROWTH_STEP = 0.3         # GUESS: per division above E (A = 4 steps)
RETIRE_FROM_AGE = 36               # GUESS: players this old may retire at the end of a season
RETIRE_CHANCE = 0.15               # GUESS: chance at 36 ...
RETIRE_CHANCE_STEP = 0.10          # GUESS: ... plus this much for every year over 36
RATING_MIN, RATING_MAX = 1, 99     # the existing overall range
# v6-C8c: the whole player pool ages and grows at the season end (backend/pool.py). Pool season 0 is the dataset as
# shipped; every CSV age matches its dob on this date (measured: all 18,944 rows), so pool season N is this date plus
# N years and an age from the birthdate is the dataset age plus N.
POOL_START_DATE = "2020-07-01"
