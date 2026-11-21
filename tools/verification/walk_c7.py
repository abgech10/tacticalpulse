"""v6-C7 browser checklist, steps 1-5 (step 6 is walk_c2.py and walk_recruitment_6b.py). The server must be running.

    python -m tools.verification.walk_c7 http://127.0.0.1:5000 shots

1 logged out: start page, both buttons work, keyboard focus is visible   2 log in: dashboard as before, footer = the build
3 messages: the three groups filter, unread counts update, each message links to its page
4 analysis: a season's results and table match the league page          5 phone 360px: no sideways scroll, menu opens/closes
Exit code 1 if a check fails.
"""
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from backend.config import BUILD

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:5000"
SHOTS = Path(sys.argv[2] if len(sys.argv) > 2 else "shots")
SHOTS.mkdir(parents=True, exist_ok=True)
NAME = "c7walk" + str(int(time.time()) % 100000)
fails = []
GOLD = "2px solid rgb(249, 194, 60)"


def check(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg, flush=True)
    if not ok:
        fails.append(msg)


SETUP = """async (name) => {
  const j = async (u, m = 'GET', b) => { const r = await fetch(u, {method: m, headers: {'Content-Type': 'application/json'},
    body: b ? JSON.stringify(b) : undefined}); let body = null; try { body = await r.json(); } catch (_) {} return {s: r.status, j: body}; };
  await j('/api/auth/register', 'POST', {username: name, password: 'secret1', club_name: name + ' FC'});
  const rules = {Goalkeeper: 2, Defender: 5, Midfielder: 5, Attacker: 4};
  for (const [role, n] of Object.entries(rules)) { let have = 0, off = 0;
    while (have < n && off < 600) { const list = (await j(`/api/players?role=${role}&sort=value&limit=40&offset=${off}`)).j;
      for (const p of list) { if (have < n && (await j('/api/squad/buy', 'POST', {player_id: p.id})).s === 200) have++; } off += 40; } }
  await j('/api/lineup', 'PUT', {formation: '4-3-3', tactics: {defensive_line: 'high'}});
  await j('/api/league/join', 'POST', {});
  await j('/api/league/start', 'POST', {});
  for (let i = 0; i < 2; i++) { const nf = (await j('/api/league')).j.next_fixture; await j(`/api/fixtures/${nf.id}/play`, 'POST', {}); }
  const nf = (await j('/api/league')).j.next_fixture;
  const live = await j(`/api/fixtures/${nf.id}/live/start`, 'POST', {});
  await j('/api/auth/logout', 'POST', {});
  return {live_fixture: nf.id, live_status: live.j && live.j.status};
}"""

PLAY_REST = """async () => {
  const j = async (u, m = 'GET', b) => (await fetch(u, {method: m, headers: {'Content-Type': 'application/json'},
    body: b ? JSON.stringify(b) : undefined})).json();
  for (;;) { const nf = (await j('/api/league')).next_fixture; if (!nf) break; await j(`/api/fixtures/${nf.id}/play`, 'POST', {}); }
  return (await j('/api/league')).league.status;
}"""


def outline(page, selector=None):
    js = "(s) => { const e = s ? document.querySelector(s) : document.activeElement; const c = getComputedStyle(e); return `${c.outlineWidth} ${c.outlineStyle} ${c.outlineColor}`; }"
    return page.evaluate(js, selector)


def tab_to(page, test, limit=80):
    """Press Tab until `test(active element description)` is true; returns the number of presses or None."""
    page.evaluate("document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0)")
    for i in range(1, limit + 1):
        page.keyboard.press("Tab")
        page.wait_for_timeout(30)
        d = page.evaluate("() => { const e = document.activeElement; return {id: e.id, text: (e.textContent || '').trim(), tag: e.tagName}; }")
        if test(d):
            return i
    return None


with sync_playwright() as p:
    browser = p.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
            if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text and "youtube" not in m.text.lower() else None)
    page.goto(BASE + "/login.html")
    setup = page.evaluate(SETUP, NAME)
    print("setup:", setup)

    # ---- 1. logged out: start page, both buttons, visible focus
    page.goto(BASE + "/")
    check(page.locator('body[data-page="start"]').count() == 1 and page.locator("h1").inner_text() == "TacticalPulse",
          "1. logged out, / shows the start page")
    steps = page.locator(".start-step h3").all_inner_texts()
    check(steps == ["Build a squad", "Pick a tactic", "Play a match"], f"1. the three things to do: {steps}")
    page.screenshot(path=str(SHOTS / "c7_01_start.png"))
    n = tab_to(page, lambda d: d["id"] == "start-signup")
    ring = outline(page)
    check(n is not None and ring.startswith(GOLD), f"1. keyboard: Sign up reached after {n} Tabs, focus ring '{ring}'")
    page.goto(BASE + "/")                                   # a fresh page: Tab starts from the top
    page.keyboard.press("Tab")
    check(page.evaluate("document.activeElement.className") == "skip-link" and outline(page).startswith(GOLD),
          "1. the first Tab shows the 'Skip to content' link with the gold ring")
    page.locator("#start-signup").focus()
    page.locator("#start-signup").screenshot(path=str(SHOTS / "c7_01_focus_signup.png"))
    page.click("#start-signup")
    page.wait_for_url("**/login.html#register")
    page.wait_for_timeout(300)
    check(page.evaluate("document.activeElement.id") == "reg-username", "1. Sign up opens the club form (focus in Username)")
    page.goto(BASE + "/")
    page.click("#start-login")
    page.wait_for_url("**/login.html#login")
    page.wait_for_timeout(300)
    check(page.evaluate("document.activeElement.id") == "login-username", "1. Log in opens the sign-in form (focus in Username)")

    # ---- 2. log in: dashboard as before, footer v6-C7
    page.fill("#login-username", NAME)
    page.fill("#login-password", "secret1")
    page.click("#login-form button")
    page.wait_for_url("**/league.html")
    check(True, "2. signing in goes to the league page, as before (complete squad)")
    page.goto(BASE + "/")
    check(page.locator('body[data-page="start"]').count() == 0 and "Experience Football" in page.locator("h1").inner_text(),
          "2. signed in, / shows the dashboard (home) as before")
    footer = page.locator(".build-tag").inner_text()
    check(footer == f"Build {BUILD}", f"2. footer: {footer}")                     # the build being checked (config.BUILD)
    page.wait_for_timeout(500)
    account = page.locator("#nav-account").inner_text()
    badge = page.locator('.nav-links a[href="message.html"] .nav-badge').inner_text()
    check(account == "Account" and badge.isdigit(), f"2. nav shows 'Account' and the unread count on Messages ({badge})")

    # ---- 3. messages: groups, counts, links
    page.goto(BASE + "/message.html")
    page.wait_for_selector("#ms-list li")
    counts = lambda: {g: page.locator(f'[data-count="{g}"]').inner_text() or "0" for g in ("matches", "live", "news")}
    before = counts()
    print("      unread before:", before)
    seen = {}
    for g in ("matches", "live", "news"):
        page.click(f"#ms-tab-{g}")
        page.wait_for_function(f"document.getElementById('ms-tab-{g}').getAttribute('aria-selected') === 'true'")
        page.wait_for_timeout(200)
        seen[g] = page.evaluate("[...document.querySelectorAll('#ms-list .ms-link')].map(a => [a.querySelector('.ms-text').textContent, a.getAttribute('href')])")
        print(f"      {g}: {[(t[:50], h) for t, h in seen[g]]}")
    check(seen["matches"] and all(t.startswith("You ") and h.startswith("simulation.html?fixture=") for t, h in seen["matches"]),
          "3. Matches: only results, each linking to its match report")
    check(len(seen["live"]) == 1 and "waits for your decision" in seen["live"][0][0]
          and seen["live"][0][1].startswith(f"live.html?fixture={setup['live_fixture']}&minute="),
          "3. Live: the paused live match, linking to its live pause")
    check(seen["news"] and all(h == "league.html" or h == "squad.html" or h.startswith("championships.html") for _, h in seen["news"]),
          "3. League news: season, league and welcome messages, linking to the league page (welcome: My Team)")
    page.screenshot(path=str(SHOTS / "c7_03_messages_news.png"), full_page=True)
    page.click("#ms-tab-live")
    page.wait_for_timeout(300)
    page.click("#ms-list .ms-link")
    page.wait_for_url("**/live.html?fixture=*")
    page.wait_for_function("document.querySelector('#coach') && document.querySelector('#coach').open", timeout=60000)
    check(True, "3. opening the live message goes to the live pause (decision dialog open)")
    page.goto(BASE + "/message.html?group=live")
    page.wait_for_selector("#ms-list li")
    after = counts()
    check(int(after["live"]) == int(before["live"]) - 1, f"3. Live unread count dropped after opening: {before['live']} -> {after['live']}")
    page.click("#ms-tab-matches")
    page.wait_for_timeout(300)
    first = page.locator("#ms-list .ms-link").first
    href = first.get_attribute("href")
    first.click()
    page.wait_for_url("**/simulation.html?fixture=*")
    check(href in page.url, f"3. opening a result goes to its match report ({href})")
    page.goto(BASE + "/message.html?group=matches")
    page.wait_for_selector("#ms-list li")
    later = counts()
    check(int(later["matches"]) == int(before["matches"]) - 1, f"3. Matches unread dropped: {before['matches']} -> {later['matches']}")
    page.click("#ms-read-all")
    page.wait_for_timeout(500)
    check(counts()["matches"] == "0", "3. 'Mark all as read' empties the Matches count")

    # ---- 4. analysis vs the league page, after the whole season
    page.goto(BASE + f"/live.html?fixture={setup['live_fixture']}")
    page.wait_for_function("document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden", timeout=60000)
    while page.locator("#coach[open]").count():
        page.locator(".lv-option", has_text="Keep as is").click()
        page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
        page.click("#coach-continue")
        page.wait_for_function("document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden", timeout=120000)
    status = page.evaluate(PLAY_REST)
    check(status == "finished", f"4. season played to the end (league {status})")
    page.goto(BASE + "/league.html")
    page.wait_for_selector("tr.is-you")
    you = page.evaluate("""() => { const r = document.querySelector('tr.is-you'); const cells = [...r.querySelectorAll('td')].map(td => td.textContent.trim());
        return cells; }""")
    print("      league table row:", you)
    page.goto(BASE + "/analysis.html")
    page.wait_for_selector("#an-season-view:not([hidden])")
    tiles = page.locator("#an-tiles .mg-tile b").all_inner_texts()
    rows = page.locator("#an-rows tr").count()
    results = page.locator("#an-results li").count()
    print("      analysis tiles:", tiles, "| rows:", rows, "| results:", results)
    pos = int("".join(ch for ch in tiles[0] if ch.isdigit()))
    check(str(pos) == you[0] and tiles[1] == you[7], f"4. analysis final position {tiles[0]} and points {tiles[1]} match the league table ({you[0]}, {you[7]} pts)")
    check(rows == 14 and results == 14, "4. 14 matchdays listed in order, each with its result")
    last_row = page.locator("#an-rows tr").last.locator("td").all_inner_texts()
    check(last_row[3] == tiles[0] and last_row[4] == tiles[1], f"4. the running table's last row ends on {last_row[3]}, {last_row[4]} pts, as the table")
    check(page.locator("#an-pos .an-dot").count() == 14 and page.locator("#an-goals path").count() >= 1, "4. both charts drawn")
    page.screenshot(path=str(SHOTS / "c7_04_analysis.png"), full_page=True)

    # ---- 5. phone width: every page, and the menu
    phone = browser.new_context(viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True,
                                storage_state=ctx.storage_state())
    ph = phone.new_page()
    pages = ["/", "/simulation.html", f"/simulation.html?fixture={setup['live_fixture']}", "/squad.html", "/league.html",
             f"/live.html?fixture={setup['live_fixture']}", "/championships.html", "/recruitment.html", "/articles.html",
             "/analysis.html", "/lifescore.html", "/message.html", "/account.html", "/login.html", "/start.html", "/index.html"]
    wide = []
    for url in pages:
        ph.goto(BASE + url)
        ph.wait_for_timeout(1200)
        w = ph.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        if w[0] > w[1]:
            wide.append((url, w))
    check(not wide, f"5. 360px: no sideways scroll on {len(pages)} pages {wide or ''}")
    ph.goto(BASE + "/league.html")
    ph.wait_for_timeout(800)
    shown = lambda: ph.evaluate("getComputedStyle(document.querySelector('.nav-links')).display !== 'none'")
    start = shown()
    ph.tap(".hamburger")
    ph.wait_for_timeout(200)
    opened, expanded = shown(), ph.get_attribute(".hamburger", "aria-expanded")
    ph.screenshot(path=str(SHOTS / "c7_05_phone_menu.png"))
    ph.tap(".hamburger")
    ph.wait_for_timeout(200)
    closed = not shown()
    ph.tap(".hamburger")
    ph.keyboard.press("Escape")
    ph.wait_for_timeout(200)
    check(not start and opened and expanded == "true" and closed and not shown(),
          "5. the menu button opens and closes the menu (tap, tap again, Escape)")
    phone.close()
    check(not errors, f"no page errors {errors[:3]}")
    browser.close()

print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
sys.exit(1 if fails else 0)
