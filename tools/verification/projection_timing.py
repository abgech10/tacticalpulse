"""Chunk 5B timing: python -m tools.verification.projection_timing [clubs ...]
Builds a championship with N clubs (home and away), plays it to mid-season, then times the projection
cold (no cached pairings) and warm (re-run after one more matchday: most pairings cached)."""
import sys, tempfile, time
from pathlib import Path
sys.path.insert(0, '.')
from backend import config
from backend.db.seed_from_csv import seed_database
from backend.main import create_app
from backend.services.squad_service import SQUAD_RULES

def wait(c, cid):
    t = time.perf_counter(); seen = []
    while True:
        v = c.get(f'/api/championships/{cid}/projection').get_json()
        seen.append(v['job']['progress'])
        if v['job']['status'] != 'running':
            return v, time.perf_counter() - t, len(set(seen))
        time.sleep(0.5)

tmp = tempfile.mkdtemp(); db = Path(tmp) / 't.db'
seed_database(config.PLAYERS_CSV, db)
app = create_app(db_path=db, auto_seed=False); c = app.test_client()
c.post('/api/auth/register', json={'username': 'timing', 'password': 'secret1', 'club_name': 'Pulse FC'})
for role, n in SQUAD_RULES.items():
    have, off = 0, 0
    while have < n:
        for p in c.get(f'/api/players?role={role}&sort=value&limit=40&offset={off}').get_json():
            if have < n and c.post('/api/squad/buy', json={'player_id': p['id']}).status_code == 200: have += 1
        off += 40
pool = [t['id'] for t in c.get('/api/teams?league=Spain Primera Division').get_json()]
for clubs in [int(x) for x in sys.argv[1:]] or [8, 20]:
    cid = c.post('/api/championships', json={'club_ids': pool[:clubs - 1], 'legs': 2}).get_json()['championship']['id']
    c.post(f'/api/championships/{cid}/start', json={})
    half = clubs - 1
    for md in range(1, half + 1):
        c.post(f'/api/championships/{cid}/play-next', json={'matchday': md})
    c.post(f'/api/championships/{cid}/projection', json={})
    v, wall, updates = wait(c, cid)
    r = v['latest']['result']
    print(f"{clubs} clubs, after matchday {v['matchday']}: {r['remaining_fixtures']} fixtures left, {r['pairs_simulated']} pairings "
          f"x 60 = {r['pairs_simulated'] * 60} simulated matches + {r['runs']} seasons: {v['latest']['seconds']}s in the worker "
          f"({wall:.1f}s seen by the page, {updates} different progress values)")
    c.post(f'/api/championships/{cid}/play-next', json={'matchday': half + 1})
    c.post(f'/api/championships/{cid}/projection', json={})
    v, wall, _ = wait(c, cid)
    r = v['latest']['result']
    print(f"   re-run after matchday {v['matchday']}: {r['pairs_cached']} pairings cached, {r['pairs_simulated']} simulated: "
          f"{v['latest']['seconds']}s; previous projection kept: {v['previous'] is not None}")
