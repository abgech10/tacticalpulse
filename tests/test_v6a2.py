"""v6-A2 fixes: one decision-log row per pause under concurrency, dedupe migration, 3+ options per pause."""
import json
import random
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from backend import coaching as C
from backend import config
from backend import engine as E
from backend.db.database import DECISION_UNIQUE_INDEX
from backend.db.seed_from_csv import seed_database
from backend.main import create_app
from backend.services.squad_service import SQUAD_RULES
from tests.test_tactics import bench, xi


def build_manager(app, name):
    c = app.test_client()
    c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
    for role, n in SQUAD_RULES.items():
        have, off = 0, 0
        while have < n:
            for p in c.get(f"/api/players?role={role}&sort=value&limit=40&offset={off}").get_json():
                if have < n and c.post("/api/squad/buy", json={"player_id": p["id"]}).status_code == 200:
                    have += 1
            off += 40
    c.post("/api/league/join", json={})
    c.post("/api/league/start", json={})
    return c


class WithDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "t.db"
        seed_database(config.PLAYERS_CSV, cls.db)
        cls.app = create_app(db_path=cls.db, auto_seed=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def clone(self, client):
        """A second HTTP client with the same session (a second browser tab of the same manager)."""
        other = self.app.test_client()
        other.set_cookie("session", client.get_cookie("session").value)
        return other


class DecideRace(WithDb):
    def race(self, name, pick):
        c = build_manager(self.app, name)
        fid = c.get("/api/league").get_json()["next_fixture"]["id"]
        st = c.post(f"/api/fixtures/{fid}/live/start", json={}).get_json()
        options = [o["id"] for o in st["pause"]["options"]]
        statuses, bodies = [], []

        minute = st["pause"]["minute"]                # chunk 6B: each request says which pause it answers, as the page does

        def go(i):
            r = self.clone(c).post(f"/api/fixtures/{fid}/live/decide", json={"option_id": pick(options, i), "minute": minute})
            statuses.append(r.status_code)
            bodies.append(r.get_json())
        threads = [threading.Thread(target=go, args=(i,)) for i in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        conn = sqlite3.connect(self.db)
        rows = conn.execute("SELECT minute FROM tactical_decisions WHERE fixture_id = ? AND phase = 'live'", (fid,)).fetchall()
        stored = json.loads(conn.execute("SELECT decisions FROM live_matches WHERE fixture_id = ?", (fid,)).fetchone()[0])
        conn.close()
        return statuses, bodies, rows, stored, options

    def test_ten_identical_requests_give_one_row(self):
        statuses, bodies, rows, stored, _ = self.race("racesame", lambda opts, i: "keep")
        self.assertNotIn(500, statuses)
        self.assertEqual(set(statuses), {200})                     # idempotent: every request sees the same verdict
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(stored), len(rows))
        self.assertEqual(len({json.dumps(b["verdict"], sort_keys=True) for b in bodies}), 1)

    def test_ten_different_requests_give_one_row_and_409s(self):
        statuses, bodies, rows, stored, options = self.race("racediff", lambda opts, i: opts[i % len(opts)])
        self.assertNotIn(500, statuses)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(stored), 1)
        winner = stored[0]["option_id"]
        expected_ok = sum(1 for i in range(10) if options[i % len(options)] == winner)
        self.assertEqual(statuses.count(200), expected_ok)
        self.assertEqual(statuses.count(409), 10 - expected_ok)

    def test_a_late_request_never_decides_the_next_pause(self):
        """Chunk 6B fix, the cause of the intermittent failure above: a request for a pause that another request has
        already decided arrives after that decision was saved. Sent one after the other, so it is deterministic."""
        c = build_manager(self.app, "racelate")
        fid = c.get("/api/league").get_json()["next_fixture"]["id"]
        st = c.post(f"/api/fixtures/{fid}/live/start", json={}).get_json()
        first, options = st["pause"]["minute"], [o["id"] for o in st["pause"]["options"]]
        url = f"/api/fixtures/{fid}/live/decide"
        won = c.post(url, json={"option_id": options[0], "minute": first})
        self.assertEqual(won.status_code, 200)
        nxt = won.get_json().get("pause")
        late_other = c.post(url, json={"option_id": options[1], "minute": first})       # another option: 409
        self.assertEqual(late_other.status_code, 409)
        late_same = c.post(url, json={"option_id": options[0], "minute": first})        # the same option: same verdict
        self.assertEqual(late_same.status_code, 200)
        self.assertEqual(late_same.get_json()["verdict"], won.get_json()["verdict"])
        conn = sqlite3.connect(self.db)
        minutes = [r[0] for r in conn.execute("SELECT minute FROM tactical_decisions WHERE fixture_id = ? AND phase = 'live'", (fid,))]
        conn.close()
        self.assertEqual(minutes, [first])                                              # the next pause is still open
        if nxt:                                                                          # ... and can be decided normally
            self.assertEqual(c.post(url, json={"option_id": "keep", "minute": nxt["minute"]}).status_code, 200)
        self.assertEqual(c.post(url, json={"option_id": "keep", "minute": "12"}).status_code, 400)
        self.assertEqual(c.post(url, json={"option_id": "keep", "minute": True}).status_code, 400)

    def test_the_database_refuses_duplicates(self):
        conn = sqlite3.connect(self.db)
        self.assertIsNotNone(conn.execute("SELECT name FROM sqlite_master WHERE name = ?", (DECISION_UNIQUE_INDEX,)).fetchone())
        conn.close()


class DedupeMigration(unittest.TestCase):
    def test_v6a_database_with_duplicate_rows_is_cleaned_and_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "v6a.db"
            seed_database(config.PLAYERS_CSV, db)
            app = create_app(db_path=db, auto_seed=False)
            c = build_manager(app, "olddup")
            fid = c.get("/api/league").get_json()["next_fixture"]["id"]
            c.post(f"/api/fixtures/{fid}/live/start", json={})
            c.post(f"/api/fixtures/{fid}/live/decide", json={"option_id": "keep"})
            # turn it into a v6A file: no unique index, and the duplicate rows the race used to write
            conn = sqlite3.connect(db)
            conn.execute(f"DROP INDEX {DECISION_UNIQUE_INDEX}")
            row = conn.execute("SELECT * FROM tactical_decisions WHERE phase = 'live'").fetchone()
            cols = [d[1] for d in conn.execute("PRAGMA table_info(tactical_decisions)") if d[1] != "id"]
            src = conn.execute(f"SELECT {', '.join(cols)} FROM tactical_decisions WHERE id = ?", (row[0],)).fetchone()
            for _ in range(2):
                conn.execute(f"INSERT INTO tactical_decisions({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", src)
            conn.commit()
            users_before = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tactical_decisions WHERE phase = 'live'").fetchone()[0], 3)
            conn.close()

            create_app(db_path=db, auto_seed=True)                         # what run.py does
            conn = sqlite3.connect(db)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tactical_decisions WHERE phase = 'live'").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT MIN(id) FROM tactical_decisions WHERE phase = 'live'").fetchone()[0], row[0])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], users_before)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(f"INSERT INTO tactical_decisions({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", src)
            conn.close()
            self.assertEqual(create_app(db_path=db, auto_seed=True).name, "backend.main")   # second start: no-op


class OptionCount(unittest.TestCase):
    """At least 3 distinct, legal options at nearly every pause (full 200-state run: tools/verification/options.py)."""

    def states(self, formation, n):
        out = []
        for seed in range(1, 400):
            if len(out) >= n:
                break
            r = random.Random(seed)
            h = {"name": "H", "formation": formation, "starters": xi(rb_ath=r.randint(40, 85), attackers_ath=r.randint(50, 85)),
                 "bench": bench()}
            a = {"name": "A", "formation": "4-3-3", "starters": xi(attackers_ath=r.randint(55, 90)), "bench": bench()}
            m = E.build_match(h, a, "balanced", seed=seed,
                              home_tactics={"pressing": r.choice(["low", "medium", "high"]),
                                            "defensive_line": r.choice(["low", "medium", "high"])})
            if C.next_pause(m, "home", []) is not None:
                out.append(m)
        return out

    def test_back_four_and_back_three(self):
        from backend.tactics import Tactics
        for formation, need in (("4-3-3", 0.95), ("4-4-2", 0.95), ("3-5-2", 0.90)):
            states = self.states(formation, 25)
            counts = []
            for m in states:
                opts = C.options_for(m, "home")
                self.assertEqual(opts, C.options_for(m, "home"))                       # deterministic
                for o in opts:
                    if "tactics" in o["change"]:
                        t = Tactics.from_dict(o["change"]["tactics"])
                        if formation.startswith("3"):
                            self.assertEqual(t.fullback_left, "default")
                counts.append(len(opts) - 1)
                if len(opts) - 1 < 3:
                    self.assertGreaterEqual(len(opts) - 1, 2)
                    self.assertIn("why_fewer", opts[0])
            self.assertGreaterEqual(sum(n >= 3 for n in counts) / len(counts), need, (formation, counts))


if __name__ == "__main__":
    unittest.main()
