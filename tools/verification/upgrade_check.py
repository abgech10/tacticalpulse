"""
Upgrade a database made by the PREVIOUS build with THIS build, and show that nothing was lost (chunk 6A; v6-C7 checks;
v6-C7d: schema 10, old seasons keep their tier, championship rows kept but hidden and not locking, links to the removed
Simulation page opened on the report page, email gone from the Account page, the email_settings rows kept).

    python -m tools.verification.upgrade_check <folder of the previous build's tfa_website>
    python -m tools.verification.upgrade_check --copy-of <path to your football.db>

The second form (v6-C7d) upgrades a COPY of an existing database (yours) in a temporary folder and prints the row
count of every table before and after, the championship rows among the leagues, and the schema version. The file
you name is only read, never changed.

1. In a subprocess, the previous build's own code creates a fresh database and uses it: one coach plays a whole
   league season (and saves a lineup and an email address); another builds a squad, creates a championship, plays
   matchday 1 and runs a projection; a third starts a league and leaves a live match paused.
2. This build opens a copy of that file (what `python run.py` does) and the script compares row counts table by
   table, logs in, and reads everything back.
Nothing here touches backend/db/football.db.
"""
import json
import logging
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

OLD_SIDE = r'''
import json, sys, time
from pathlib import Path
from backend import config
from backend.db.seed_from_csv import seed_database
from backend.main import create_app
from tests.test_championships import coach
db = Path(sys.argv[1])
seed_database(config.PLAYERS_CSV, db)
app = create_app(db_path=db, auto_seed=False)
a = coach(app, "oldleague")
a.put("/api/lineup", json={"formation": "4-4-2"})
a.put("/api/account/email", json={"address": "old@example.com", "season_over": True})
a.post("/api/league/join", json={}); a.post("/api/league/start", json={})
while (nf := a.get("/api/league").get_json()["next_fixture"]):
    a.post(f"/api/fixtures/{nf['id']}/play", json={})
b = coach(app, "oldchamp")
clubs = [t["id"] for t in b.get("/api/teams?league=English Premier League").get_json()][:5]
cid = b.post("/api/championships", json={"club_ids": clubs, "legs": 1}).get_json()["championship"]["id"]
b.post(f"/api/championships/{cid}/start", json={})
b.post(f"/api/championships/{cid}/play-next", json={"matchday": 1})
b.post(f"/api/championships/{cid}/projection", json={})
for _ in range(600):
    job = b.get(f"/api/championships/{cid}/projection").get_json()["job"]
    if job and job["status"] != "running":
        break
    time.sleep(0.1)
l = coach(app, "oldlive")
l.post("/api/league/join", json={}); l.post("/api/league/start", json={})
lf = l.get("/api/league").get_json()["next_fixture"]["id"]
live = l.post(f"/api/fixtures/{lf}/live/start", json={}).get_json()
print(json.dumps({"build": config.BUILD, "championship": cid, "job": job["status"] if job else None,
                  "live": {"fixture": lf, "status": live["status"], "minute": (live.get("pause") or {}).get("minute")}}))
'''


def counts(db):
    conn = sqlite3.connect(db)
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                        "ORDER BY name")]
    out = {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
    conn.close()
    return version, out


def championship_rows(db):
    conn = sqlite3.connect(db)
    try:
        return conn.execute("SELECT COUNT(*) FROM fantasy_leagues WHERE kind = 'championship'").fetchone()[0]
    finally:
        conn.close()


def copy_of(path):
    """Upgrade a copy of an existing database and compare the row counts (the original is only read)."""
    src = Path(path).resolve()
    if not src.is_file():
        print(f"No such file: {src}")
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "copy.db"
        shutil.copy(src, db)
        v_before, before = counts(db)
        champ_before = championship_rows(db)
        from backend import config
        from backend.db.database import SCHEMA_VERSION, migrate
        steps = migrate(db)
        v_after, after = counts(db)
        print(f"Copy of {src} upgraded by build {config.BUILD}: schema {v_before} -> {v_after}")
        for step in steps:
            print(f"  step: {step}")
        lost = {t: (n, after.get(t)) for t, n in before.items() if after.get(t) != n}
        for t in sorted(before):
            print(f"    {t:22} {before[t]:>7} -> {after.get(t)}")
        print(f"    {'championship rows':22} {champ_before:>7} -> {championship_rows(db)}")
        print(f"  new tables: {sorted(set(after) - set(before))}")
        ok = not lost and v_after == str(SCHEMA_VERSION) and champ_before == championship_rows(db)
        print("RESULT:", "upgrade kept every row" if ok else f"PROBLEM {lost}")
        return 0 if ok else 1


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) == 2 and argv[0] == "--copy-of":
        return copy_of(argv[1])
    if len(argv) != 1:
        print(__doc__)
        return 2
    old = Path(argv[0]).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        made = Path(tmp) / "previous.db"
        t = time.perf_counter()
        res = subprocess.run([sys.executable, "-c", OLD_SIDE, str(made)], cwd=old, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stderr[-3000:])
            return 1
        info = json.loads(res.stdout.strip().splitlines()[-1])
        print(f"Previous build {info['build']}: database made and used in {time.perf_counter() - t:.0f} s "
              f"(projection job: {info['job']})")
        db = Path(tmp) / "upgraded.db"
        shutil.copy(made, db)
        v_before, before = counts(db)

        from backend import config
        from backend.db.database import SCHEMA_VERSION
        from backend.main import create_app
        lines = []
        handler = logging.Handler()
        handler.emit = lambda r: lines.append(r.getMessage())
        root = logging.getLogger()
        root.addHandler(handler)
        root.setLevel(logging.INFO)
        app = create_app(db_path=db)                         # what run.py does
        root.removeHandler(handler)
        v_after, after = counts(db)
        print(f"This build {config.BUILD}: schema {v_before} -> {v_after}")
        for line in lines:
            if any(w in line.lower() for w in ("upgrade", "build", "attributes extended")):
                print(f"  log: {line}")
        lost = {t: (n, after.get(t)) for t, n in before.items() if after.get(t) != n}
        print(f"  tables compared: {len(before)}; rows before = rows after in every one: {not lost}")
        for t in ("users", "squad_players", "lineups", "fantasy_leagues", "fixtures", "season_records", "championships",
                  "projection_jobs", "projections", "projection_pairs", "notifications", "email_settings", "live_matches"):
            print(f"    {t:18} {before.get(t, '-'):>6} -> {after.get(t, '-')}")
        conn = sqlite3.connect(db)
        champ_rows = conn.execute("SELECT COUNT(*) FROM fantasy_leagues WHERE kind = 'championship'").fetchone()[0]
        champ_fixtures = conn.execute("SELECT COUNT(*) FROM fixtures f JOIN fantasy_leagues l ON l.id = f.league_id "
                                      "WHERE l.kind = 'championship'").fetchone()[0]
        records = conn.execute("SELECT tier, division FROM season_records").fetchall()
        conn.close()
        print(f"    championship rows (fantasy_leagues kind 'championship'): {champ_rows}, their fixtures {champ_fixtures}")
        print(f"  new tables: {sorted(set(after) - set(before))}")
        ok = not lost and v_after == str(SCHEMA_VERSION)
        c = app.test_client()
        login = c.post("/api/auth/login", json={"username": "oldleague", "password": "secret1"}).status_code
        view = c.get("/api/league").get_json()
        h = c.get("/api/achievements").get_json()
        squad_a = len(c.get("/api/squad").get_json()["players"])
        print(f"  league coach: login {login}, league {view['league']['status']} shown as '{view['league']['division_name']}', "
              f"seasons {h['summary']['seasons']} (season records tier/division {records}), squad {squad_a} players, "
              f"titles '{h['summary']['titles_text']}', earlier titles {h['summary']['earlier_titles']}")
        ok = ok and login == 200 and view["league"]["status"] == "finished" and h["summary"]["seasons"] == 1 \
            and all(d is None for _, d in records) and view["league"]["division"] is None
        lu = c.get("/api/lineup").get_json()
        print(f"  saved lineup kept: {lu['saved']} ({lu['formation']}, {len(lu['starter_ids'])} starters)")
        ok = ok and lu["saved"] and lu["formation"] == "4-4-2"
        ms = c.get("/api/messages").get_json()["messages"]
        results = [m for m in ms if m["kind"] == "result"]
        print(f"  old result messages: {len(results)}, link kept '{results[0]['link']}', opens '{results[0]['href']}'")
        ok = ok and results and all(m["link"].startswith("simulation.html?fixture=") and m["href"].startswith("match.html?fixture=")
                                    for m in results)
        acc = c.get("/api/account").get_json()
        email_put = c.put("/api/account/email", json={"address": "x@example.com"}).status_code
        print(f"  account: no email section {'email' not in acc}, PUT /api/account/email -> {email_put}; "
              f"email_settings rows kept {before.get('email_settings')} -> {after.get('email_settings')}")
        ok = ok and "email" not in acc and email_put == 404 and before.get("email_settings") == after.get("email_settings")
        new = c.post("/api/league/new-season", json={}).get_json()["league"]
        print(f"  new season: '{new['name']}', move {new['move']} (the last season was in an old tier)")
        ok = ok and new["name"].startswith("Division ") and new["move"] is None
        c2 = app.test_client()
        c2.post("/api/auth/login", json={"username": "oldchamp", "password": "secret1"})
        cid = info["championship"]
        gone = [c2.get(f"/api/championships/{cid}").status_code, c2.get(f"/api/championships/{cid}/projection").status_code,
                c2.post(f"/api/championships/{cid}/play-next", json={}).status_code]
        squad = c2.get("/api/squad").get_json()
        sold = c2.post("/api/squad/sell", json={"player_id": squad["players"][0]["id"]}).status_code
        print(f"  championship coach: championship routes {gone}, squad locked {squad['locked']}, selling a player -> {sold}")
        ok = ok and gone == [404, 404, 404] and not squad["locked"] and sold == 200
        c3 = app.test_client()
        c3.post("/api/auth/login", json={"username": "oldlive", "password": "secret1"})
        lf = info["live"]["fixture"]
        state = c3.get(f"/api/fixtures/{lf}/live").get_json()
        lv = c3.get("/api/messages?group=live").get_json()["messages"]
        home = c3.get("/")
        print(f"  paused live match: before {info['live']['status']} at {info['live']['minute']}', after "
              f"{state['status']} at {(state.get('pause') or {}).get('minute')}'; Live messages {[m['link'] for m in lv]}; "
              f"home -> {home.status_code} {home.headers.get('Location')} (no saved lineup: My Team)")
        ok = ok and state["status"] == "paused" and (state.get("pause") or {}).get("minute") == info["live"]["minute"] \
            and [m["link"] for m in lv] == [f"live.html?fixture={lf}&minute={info['live']['minute']}"]
        print("RESULT:", "upgrade kept everything" if ok else "PROBLEM")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
