"""
Browser check: a new score version keeps the shortlist, and a shortlisted player who has no score in the new
version stays on it, marked "no score in this version" (slices 6A and 6B together).

    python -m backend.recruitment.fixture --out <work>/recruitment_scores_FIXTURE.csv
    RECRUITMENT_SOURCE_FILE=<work>/recruitment_scores_FIXTURE.csv python -m tools.verification.serve <work>/walk.db 5002 &
    python -m tools.verification.walk_recruitment_update http://127.0.0.1:5002 <work>/recruitment_scores_FIXTURE.csv <work>/walk.db <shots>

The script APPENDS a version FIXTURE-synthetic-2 to the CSV (a copy of version 1 without the first shortlisted
player), so use a work copy of the fixture, never a file you want to keep. Every number printed is read from the page.
"""
import csv
import glob
import sqlite3
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
CSV_PATH = Path(sys.argv[2])
DB_PATH = sys.argv[3]
shots = Path(sys.argv[4]).resolve()
shots.mkdir(parents=True, exist_ok=True)
RUN = str(int(time.time()) % 100000)
NEW_VERSION = "FIXTURE-synthetic-2"
errors = []


def note(msg):
    print(msg, flush=True)


def shortlist_from_card(page, nth):
    page.click(f".rc-name-btn >> nth={nth}")
    page.wait_for_selector("#rc-card[open]")
    name = page.inner_text("#rc-card-title")
    page.click("#rc-add")
    page.wait_for_selector(".rc-on-list", timeout=10000)
    page.click("#rc-card-close")
    return name


def append_version_without(sofifa_id):
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    fields = list(rows[0].keys())
    if any(r["model_version"] == NEW_VERSION for r in rows):
        raise SystemExit(f"{CSV_PATH} already has {NEW_VERSION}; start from a fresh fixture copy")
    v1 = [r for r in rows if r["model_version"] == "FIXTURE-synthetic-1"]
    new = [{**r, "model_version": NEW_VERSION, "scored_at": "2026-11-20T09:00:00"} for r in v1 if int(r["sofifa_id"]) != sofifa_id]
    with CSV_PATH.open("a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=fields).writerows(new)
    return len(new)


with sync_playwright() as p:
    exe = (sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")) or [None])[-1]
    b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 1000})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/login.html")
    page.fill("#reg-username", "upd" + RUN)
    page.fill("#reg-club", f"upd{RUN} FC")
    page.fill("#reg-password", "secret123")
    page.click("#register-form button")
    page.wait_for_url("**/squad.html")
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=60000)
    page.wait_for_function("document.getElementById('rc-meta').textContent.includes('FIXTURE-synthetic-1')", timeout=30000)
    a = shortlist_from_card(page, 0)
    bname = shortlist_from_card(page, 1)
    ids = page.evaluate("async () => (await (await fetch('/api/recruitment/shortlist')).json()).items.map(i => [i.player_id, i.name])")
    a_id = next(pid for pid, n in ids if n == a)
    with sqlite3.connect(DB_PATH) as db:
        a_sofifa = db.execute("SELECT sofifa_id FROM recruitment_scores WHERE player_id = ?", (a_id,)).fetchone()[0]
    note(f"1. shortlisted from the card: {a} and {bname} | tab: {page.inner_text('#rc-tab-short')} | meta: {page.inner_text('#rc-meta')[:60]}")
    n = append_version_without(a_sofifa)
    note(f"2. appended {NEW_VERSION} to the score file: {n} rows, without {a} (sofifa_id {a_sofifa})")
    page.click("#rc-check")
    page.wait_for_function("document.getElementById('rc-banner').textContent.includes('New scores available')", timeout=20000)
    note(f"3. after Check now: banner '{page.inner_text('#rc-banner').replace(chr(10), ' ')[:160]}'")
    page.screenshot(path=str(shots / "c6b_08_update_banner.png"))
    page.click("#rc-banner button:has-text('Update')")
    page.wait_for_function(f"document.getElementById('rc-meta').textContent.includes('{NEW_VERSION}')", timeout=60000)
    note(f"4. after Update: meta '{page.inner_text('#rc-meta')[:70]}' | tab: {page.inner_text('#rc-tab-short')}")
    page.click("#rc-tab-short")
    page.wait_for_function("document.querySelectorAll('#rc-sl-rows tr').length === 2", timeout=15000)
    rows = page.locator("#rc-sl-rows tr")
    for i in range(rows.count()):
        note(f"   shortlist row {i + 1}: {rows.nth(i).inner_text().replace(chr(10), ' | ').replace(chr(9), ' | ')[:200]}")
    flagged = page.locator("#rc-sl-rows tr", has_text=a).locator(".rc-flag").all_inner_texts()
    other = page.locator("#rc-sl-rows tr", has_text=bname).locator(".rc-flag").all_inner_texts()
    note(f"5. {a}: flags {flagged} | {bname}: flags {other}")
    note(f"   summary: {page.inner_text('#rc-sl-summary').replace(chr(10), ' | ')}")
    page.screenshot(path=str(shots / "c6b_09_no_score_in_this_version.png"), full_page=True)
    b.close()
note(f"page errors: {errors}")
