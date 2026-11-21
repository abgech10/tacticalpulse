"""
Browser walkthrough of the Recruitment page (chunk 6A) against tools/verification/walk_server.py.

    python -m tools.verification.walk_recruitment <work folder> <screenshot folder>

Follows the brief's "Done when (6A)" list and prints what it saw; every number printed is read from the page.
"""
import glob
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5000"
work, shots = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
shots.mkdir(parents=True, exist_ok=True)
csv_path = work / "recruitment_scores_FIXTURE.csv"
out = []


def note(msg):
    print(msg, flush=True)
    out.append(msg)


def mode(m):
    (work / "mode.txt").write_text(m)


def append_version(*args):
    subprocess.run([sys.executable, "-m", "backend.recruitment.fixture", "--out", str(csv_path), "--append", *args],
                   check=True, capture_output=True)


def syncs():
    conn = sqlite3.connect(work / "walk.db")
    rows = conn.execute("SELECT id, status, version, error_category FROM recruitment_syncs ORDER BY id").fetchall()
    conn.close()
    return rows


with sync_playwright() as p:
    exe = (sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")) or [None])[-1]
    browser = p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors, requests = [], []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    t0 = [0.0]
    page.on("request", lambda r: requests.append((round((time.perf_counter() - t0[0]) * 1000), r.url.split("5000")[1]))
            if "/api/recruitment" in r.url else None)

    page.goto(BASE + "/login.html")
    page.evaluate("""() => fetch('/api/auth/register', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({username: 'scout' + Date.now(), password: 'secret1', club_name: 'Scouting FC'})})""")

    count = lambda: page.locator("#rc-summary b").inner_text() if page.locator("#rc-summary b").count() else "(none)"
    banner = lambda: page.locator("#rc-banner").inner_text().replace("\n", " | ") if page.locator("#rc-banner").is_visible() else "(hidden)"

    # 1. no saved copy and Databricks not configured: the empty state
    mode("unconfigured")
    page.goto(BASE + "/recruitment.html")
    page.wait_for_selector("#rc-banner.is-info", timeout=15000)
    note(f"1 empty state: {banner()}")
    page.screenshot(path=str(shots / "c6a_01_not_configured.png"), full_page=True)

    # 2. the source becomes available: Check again starts the first sync automatically, with visible progress
    mode("slow")
    page.get_by_role("button", name="Check again").click()
    page.wait_for_selector("#rc-banner.is-sync", timeout=15000)
    page.wait_for_function("() => (document.querySelector('#rc-banner') || {}).innerText.includes('rows so far')", timeout=20000)
    note(f"2 first sync: {banner()}")
    page.screenshot(path=str(shots / "c6a_02_first_sync_progress.png"))
    page.wait_for_selector("#rc-rows tr", timeout=30000)
    page.wait_for_timeout(500)
    note(f"  list after the sync: {count()}; footer: {page.locator('#rc-meta').inner_text()}")
    note(f"  price note: {page.locator('#rc-price-note').inner_text()}")
    note(f"  summary: {page.locator('#rc-summary').inner_text()}")
    note(f"  first row: {page.locator('#rc-rows tr').first.inner_text()[:220]!r}")
    page.screenshot(path=str(shots / "c6a_03_list_young_talents.png"), full_page=True)

    # 3. each filter and preset changes the count
    def after(action, label):
        before = count()
        action()
        page.wait_for_function("(b) => { const e = document.querySelector('#rc-summary b'); return e && e.innerText !== b; }",
                               arg=before, timeout=10000)
        note(f"3 {label}: {before} -> {count()}")

    after(lambda: page.locator(".rc-preset[data-preset=all]").click(), "preset All players")
    each = [(lambda: page.select_option("select[name=role]", "Defender"), "role Defender"),
            (lambda: page.fill("input[name=max_price]", "6"), "max squad price 6.0M"),
            (lambda: page.fill("input[name=min_age]", "30"), "age from 30"),
            (lambda: page.fill("input[name=max_age]", "21"), "age to 21"),
            (lambda: page.select_option("select[name=cluster]", "3"), "cluster 3"),
            (lambda: page.fill("input[name=min_market]", "10000000"), "market value over EUR 10,000,000"),
            (lambda: page.check("input[name=positive_gap]"), "positive gap only"),
            (lambda: page.fill("input[name=q]", "silva"), "search 'silva'")]
    for action, label in each:                        # each filter on its own, from All players
        page.locator(".rc-preset[data-preset=all]").click()
        page.wait_for_function("() => (document.querySelector('#rc-summary b') || {}).innerText === '18,719 players'",
                               timeout=10000)
        after(action, label)
    page.locator(".rc-preset[data-preset=all]").click()
    page.wait_for_timeout(500)
    for action, label in [(lambda: page.select_option("select[name=role]", "Defender"), "role Defender"),
                          (lambda: page.fill("input[name=max_age]", "23"), "+ age to 23"),
                          (lambda: page.check("input[name=positive_gap]"), "+ positive gap only")]:
        after(action, f"combined: {label}")
    page.screenshot(path=str(shots / "c6a_04_filters.png"), full_page=True)
    url_before, count_before = page.url, count()
    page.reload()
    page.wait_for_selector("#rc-rows tr", timeout=15000)
    page.wait_for_timeout(400)
    note(f"4 refresh keeps the state: url kept {page.url == url_before}, count {count_before} -> {count()}, "
         f"role {page.input_value('select[name=role]')}, max price {page.input_value('input[name=max_price]')}")
    after(lambda: page.locator(".rc-preset[data-preset=young]").click(), "preset Young talents")
    t0[0] = time.perf_counter()
    requests.clear()
    page.reload()
    page.wait_for_selector("#rc-rows tr", timeout=15000)
    rows_ms = round((time.perf_counter() - t0[0]) * 1000)
    page.wait_for_timeout(800)
    note(f"  page open: rows visible after {rows_ms} ms; recruitment requests (ms after navigation): {requests[:4]}")

    # 4. a second version in the source: banner, then Update (double click) switches to it with one job
    append_version("--version", "FIXTURE-synthetic-2", "--scored-at", "2026-02-01T09:00:00", "--seed", "2")
    page.wait_for_timeout(15500)                      # "Check now": at most once every 15 s
    page.locator("#rc-check").click()
    page.wait_for_selector("#rc-banner.is-update", timeout=15000)
    note(f"5 update banner: {banner()}")
    page.screenshot(path=str(shots / "c6a_05_update_banner.png"))
    jobs_before = len(syncs())
    page.get_by_role("button", name="Update").dblclick()
    page.evaluate("""() => Promise.all([1, 2].map(() => fetch('/api/recruitment/sync', {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: '{}'})))""")
    page.wait_for_function("() => document.querySelector('#rc-meta').innerText.includes('FIXTURE-synthetic-2')", timeout=30000)
    page.wait_for_timeout(600)
    note(f"6 double click + two extra POSTs created {len(syncs()) - jobs_before} job(s); footer: "
         f"{page.locator('#rc-meta').inner_text()}; banner: {banner()}; {count()}")
    page.screenshot(path=str(shots / "c6a_06_updated.png"), full_page=True)

    # 5. a version that fails validation is refused with a reason; the old copy stays
    append_version("--version", "FIXTURE-broken-3", "--scored-at", "2026-03-01T09:00:00", "--break", "truncate")
    page.wait_for_timeout(15500)
    page.locator("#rc-check").click()
    page.wait_for_selector("#rc-banner.is-update", timeout=15000)
    page.get_by_role("button", name="Update").click()
    page.wait_for_function("() => document.querySelector('#rc-banner').innerText.includes('refused')", timeout=30000)
    page.wait_for_timeout(600)
    note(f"7 refused: {banner()}; footer: {page.locator('#rc-meta').inner_text()}; {count()}")
    page.screenshot(path=str(shots / "c6a_07_refused.png"))

    # 6. Databricks unreachable: the saved copy and the notice
    mode("dbx_down")
    page.wait_for_timeout(15500)
    t = time.perf_counter()
    page.reload()
    page.wait_for_selector("#rc-rows tr", timeout=15000)
    note(f"8 unreachable source: rows visible after {round((time.perf_counter() - t) * 1000)} ms")
    page.wait_for_selector("#rc-banner.is-warn", timeout=20000)
    note(f"  notice after {round((time.perf_counter() - t) * 1000)} ms: {banner()}")
    page.screenshot(path=str(shots / "c6a_08_unreachable.png"))
    html = page.content()
    note(f"  fake token in the page: {'not-a-real-token' in html}; full host in the page: {'7f3a9c2e' in html}")

    # 7. phone width
    phone = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, device_scale_factor=2)
    phone.add_cookies(ctx.cookies())
    pp = phone.new_page()
    pp.goto(BASE + "/recruitment.html")
    pp.wait_for_selector("#rc-rows tr", timeout=15000)
    pp.wait_for_timeout(800)
    sw = pp.evaluate("() => [document.documentElement.scrollWidth, window.innerWidth]")
    note(f"9 phone 390 px: page width {sw[0]} for a {sw[1]} px screen")
    pp.screenshot(path=str(shots / "c6a_09_phone.png"))

    note(f"syncs table: {syncs()}")
    note(f"browser errors: {errors or 'none'}")
    browser.close()
(shots / "walk_6a.txt").write_text("\n".join(out))
