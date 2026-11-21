"""
Build the SQLite database from players_21.csv.

    python -m backend.db.seed_from_csv            # seed if the database is empty
    python -m backend.db.seed_from_csv --force    # rebuild from scratch

How CSV columns become engine inputs
    rating        = overall / 10                       (0-10)
    price         = services/pricing.py (ability 70% + market value 30%, 4.0M-14.0M)
    stamina       = power_stamina / 10                 (0-10; the raw value is 0-100)
    aggression    = mentality_aggression > 75          (same rule as the original notebook)
    injury_prone  = 'Injury Prone' in player_traits    (same rule as the original notebook)
    conduct       = 1 for everybody                    (same as the original notebook)
    role          = from the FIRST position in player_positions (see POSITION_TO_ROLE)
Coaches and referees use the same data as the original notebook.
"""
from __future__ import annotations

import argparse
import csv
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from backend import config
from backend.db.database import connect, create_schema, is_seeded, store_fit_thresholds
from backend.services.attributes import player_columns
from backend.services.pricing import initial_price

# The original notebook tested "is 'LW' / 'ST' / 'CB' ... a substring of the whole
# position string". That tagged every wing-back (LWB/RWB contain 'LW'/'RW') as an
# Attacker and any player with one attacking position as an Attacker. The first
# listed position is the player's main one, so it is used instead.
POSITION_TO_ROLE = {
    "GK": "Goalkeeper",
    "CB": "Defender", "LB": "Defender", "RB": "Defender", "LWB": "Defender", "RWB": "Defender",
    "CDM": "Midfielder", "CM": "Midfielder", "CAM": "Midfielder", "LM": "Midfielder", "RM": "Midfielder",
    "ST": "Attacker", "CF": "Attacker", "LW": "Attacker", "RW": "Attacker",
}

ELITE_COACHES = {
    "FC Barcelona": ("Ronald Koeman", 8), "Juventus": ("Andrea Pirlo", 7),
    "Atlético Madrid": ("Diego Simeone", 9), "FC Bayern München": ("Hansi Flick", 9),
    "Paris Saint-Germain": ("Mauricio Pochettino", 8), "Manchester City": ("Pep Guardiola", 10),
    "Liverpool": ("Jürgen Klopp", 10), "Real Madrid": ("Zinedine Zidane", 9),
    "Tottenham Hotspur": ("José Mourinho", 10), "Inter": ("Antonio Conte", 9),
    "Chelsea": ("Frank Lampard", 7), "Borussia Dortmund": ("Edin Terzić", 7),
    "Manchester United": ("Ole Gunnar Solskjær", 7), "Arsenal": ("Mikel Arteta", 7),
    "Napoli": ("Gennaro Gattuso", 7),
}

# (name, rating, original patience score) - patience >= 7 means patient
RAW_REFEREES = [
    ("Felix Brych", 10, 6), ("Björn Kuipers", 10, 9), ("Daniele Orsato", 9, 5),
    ("Cüneyt Çakır", 9, 4), ("Michael Oliver", 8, 8), ("Clément Turpin", 8, 7),
    ("Anthony Taylor", 8, 6), ("Antonio Mateu Lahoz", 9, 10), ("Damir Skomina", 9, 7),
    ("Danny Makkelie", 8, 8),
]


def role_from_positions(positions: str) -> str:
    first = positions.split(",")[0].strip().upper()
    return POSITION_TO_ROLE.get(first, "Midfielder")


def _int(value, default=0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _date(value):
    """The CSV's dob as YYYY-MM-DD, or None when it is missing or unreadable (v6-C8c: the pool's ages)."""
    try:
        return date.fromisoformat((value or "").strip()).isoformat()
    except ValueError:
        return None


def seed_database(csv_path=config.PLAYERS_CSV, db_path=config.DB_PATH, force: bool = False) -> dict:
    csv_path, db_path = Path(csv_path), Path(db_path)
    if not csv_path.exists():
        raise FileNotFoundError(f"Players CSV not found: {csv_path}")
    if not force and is_seeded(db_path):
        return {"seeded": False}
    # Rebuild when forced or when the file holds an older schema (version 1 had no accounts yet,
    # so nothing is lost). Later schema changes should migrate instead of rebuilding.
    if db_path.exists():
        db_path.unlink()

    with open(csv_path, newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if (r.get("club_name") or "").strip()]

    # league strength = mean overall of every player in the league / 10
    league_overalls = defaultdict(list)
    club_league = defaultdict(Counter)
    club_players = defaultdict(list)
    for r in rows:
        league = (r.get("league_name") or "").strip() or "Unknown League"
        club = r["club_name"].strip()
        overall = _int(r["overall"])
        league_overalls[league].append(overall)
        club_league[club][league] += 1
        club_players[club].append((r, overall))

    conn = connect(db_path)
    try:
        create_schema(conn)
        cur = conn.cursor()

        league_ids = {}
        for league, values in sorted(league_overalls.items()):
            cur.execute("INSERT INTO leagues(name, strength) VALUES (?, ?)",
                        (league, round(statistics.mean(values) / 10.0, 3)))
            league_ids[league] = cur.lastrowid

        player_count = 0
        for club in sorted(club_players):
            league = club_league[club].most_common(1)[0][0]
            squad = club_players[club]
            top11 = sorted((o for _, o in squad), reverse=True)[:11]
            cur.execute("INSERT INTO teams(name, league_id, avg_overall) VALUES (?, ?, ?)",
                        (club, league_ids[league], round(statistics.mean(top11), 2)))
            team_id = cur.lastrowid

            players = []
            for r, overall in squad:
                traits = r.get("player_traits") or ""
                players.append((
                    team_id,
                    (r.get("short_name") or r.get("long_name") or "Unknown").strip(),
                    max(16, _int(r["age"], 24)),
                    (r.get("nationality") or "Unknown").strip(),
                    role_from_positions(r.get("player_positions") or ""),
                    ((r.get("player_positions") or "").split(",")[0].strip()),
                    round(overall / 10.0, 2),
                    round(max(0.0, min(100.0, _int(r.get("power_stamina"), 70))) / 10.0, 2),
                    1 if _int(r.get("mentality_aggression")) > 75 else 0,
                    1 if "Injury Prone" in traits else 0,
                    1,
                    _int(r.get("team_jersey_number"), 99) or 99,
                    overall,
                    _int(r.get("value_eur"), 0),
                    initial_price(overall, _int(r.get("value_eur"), 0)),
                    *(lambda c: (c["positions"], c["height_cm"], c["attrs"], c["ath_score"], c["tech_score"],
                                 c["def_score"], c["sofifa_id"]))(player_columns(r)),
                    overall, max(16, _int(r["age"], 24)), _date(r.get("dob")),     # v6-C8c: where the pool starts
                ))
            cur.executemany(
                "INSERT INTO players(team_id, name, age, nationality, role, source_position, rating, stamina,"
                " aggression, injury_prone, conduct, shirt_number, overall, value_eur, price,"
                " positions, height_cm, attrs, ath_score, tech_score, def_score, sofifa_id, base_overall, base_age,"
                " birthdate) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", players)
            player_count += len(players)

            name, rating = ELITE_COACHES.get(club, (f"Coach of {club}", 7))
            cur.execute("INSERT INTO coaches(team_id, name, rating) VALUES (?, ?, ?)", (team_id, name, rating))

        cur.executemany("INSERT INTO referees(name, rating, patience) VALUES (?, ?, ?)",
                        [(n, r, 1 if p >= 7 else 0) for n, r, p in RAW_REFEREES])
        store_fit_thresholds(conn)
        conn.commit()
        return {"seeded": True, "leagues": len(league_ids), "teams": len(club_players),
                "players": player_count, "referees": len(RAW_REFEREES)}
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed the football database from players_21.csv")
    parser.add_argument("--force", action="store_true", help="delete and rebuild the database")
    args = parser.parse_args()
    summary = seed_database(force=args.force)
    print(summary if summary.get("seeded") else "Database already seeded (use --force to rebuild).")
    sys.exit(0)
