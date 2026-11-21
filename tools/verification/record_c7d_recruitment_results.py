"""Record what the v6-C7d monolith answers to a fixed set of Recruitment requests (run it in the v6-C7d tree: it imports the monolith's backend.recruitment, which v6-C8 moved out).
The C8 integration test asks the split services the same and compares (volatile fields removed)."""
import json
import sys
import tempfile
from pathlib import Path

from backend import config
from backend.db.database import connect
from backend.db.seed_from_csv import seed_database
from backend.main import create_app
from backend.recruitment import fixture, store, sync
from backend.recruitment.source import FakeSource

VOLATILE = {"synced_at", "added_at", "seconds", "checked_at", "started_at", "finished_at"}


def scrub(x):
    if isinstance(x, dict):
        return {k: scrub(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [scrub(v) for v in x]
    return x


def main(out):
    rows = fixture.build_rows()
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "t.db"
        seed_database(config.PLAYERS_CSV, db)
        src = FakeSource({"FIXTURE-synthetic-1": rows})
        app = create_app(db_path=db, auto_seed=False, recruitment_source=lambda: src)
        conn = connect(db)
        job_id, _ = store.start_job(conn, None, src.kind)
        conn.close()
        assert sync.run(db, job_id, src, 10)["status"] == "done"
        c = app.test_client()
        c.post("/api/auth/register", json={"username": "integration", "password": "secret1", "club_name": "Integration FC"})
        young = c.get("/api/recruitment/players?preset=young").get_json()
        card_id = young["rows"][0]["player_id"]
        requests = [
            ("GET", "/api/recruitment/players?preset=young", None),
            ("GET", "/api/recruitment/players?preset=all&page=2", None),
            ("GET", "/api/recruitment/players?preset=all&role=Defender&sort=market&order=asc&max_price=", None),
            ("GET", "/api/recruitment/players?preset=all&q=silva&max_price=", None),
            ("GET", "/api/recruitment/scatter?preset=young", None),
            ("GET", f"/api/recruitment/players/{card_id}", None),
            ("POST", "/api/recruitment/shortlist", {"player_id": card_id, "note": "integration check"}),
            ("PUT", f"/api/recruitment/shortlist/{card_id}", {"note": "integration check, edited"}),
            ("GET", "/api/recruitment/shortlist", None),
            ("GET", "/api/recruitment/sync", None),
            ("GET", "/api/recruitment/players?preset=young&role=Nope", None),
        ]
        results = []
        for method, path, body in requests:
            r = c.open(path, method=method, json=body) if body is not None else c.open(path, method=method)
            results.append({"method": method, "path": path, "body": body, "status": r.status_code,
                            "json": scrub(r.get_json())})
    Path(out).write_text(json.dumps({"made_by": f"build {config.BUILD} (the monolith), FakeSource with "
                                                f"fixture.build_rows(), a fresh coach", "results": results},
                                    indent=1, sort_keys=True))
    print("wrote", out, [(r["path"], r["status"]) for r in results])


if __name__ == "__main__":
    main(sys.argv[1])
