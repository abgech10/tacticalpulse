"""
Browser walkthrough of the Recruitment page, slice 6B (scatter plot, player card, shortlist, signing).

    RECRUITMENT_SOURCE_FILE=<work>/recruitment_scores_FIXTURE.csv python -m tools.verification.serve <work>/walk.db 5001 &
    python -m tools.verification.walk_recruitment_6b http://127.0.0.1:5001 <screenshot folder>

Follows the brief's "Done when (6B)" list and prints what it saw; every number printed is read from the page.
"""
import glob
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
shots = Path(sys.argv[2]).resolve()
shots.mkdir(parents=True, exist_ok=True)
errors = []
RUN = str(int(time.time()) % 100000)          # unique account names, so the script can run again on the same database

FILL = """async () => {
  const post = (u, b) => fetch(u, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(b)});
  const rules = {Goalkeeper: 2, Defender: 5, Midfielder: 5, Attacker: 4};
  for (const [role, n] of Object.entries(rules)) { let have = 0, off = 0;
    while (have < n) { const list = await (await fetch(`/api/players?role=${role}&sort=value&limit=40&offset=${off}`)).json();
      for (const pl of list) { if (have >= n) break; if ((await post('/api/squad/buy', {player_id: pl.id})).ok) have++; } off += 40; } }
  const pl = await (await fetch('/api/teams?league=English%20Premier%20League')).json();
  const r = await post('/api/championships', {name: 'Locked Cup', club_ids: pl.slice(0, 3).map(t => t.id), legs: 1});
  return r.status; }"""


def note(msg):
    print(msg, flush=True)


def register(page, name):
    page.goto(BASE + "/login.html")
    page.fill("#reg-username", name)
    page.fill("#reg-club", f"{name} FC")
    page.fill("#reg-password", "secret123")
    page.click("#register-form button")
    page.wait_for_url("**/squad.html")


def click_point(page, index=0):
    """Click the index-th plotted point at its real screen position (the plot is scrolled into view first)."""
    page.evaluate("document.getElementById('rc-plot').scrollIntoView({block: 'center', behavior: 'instant'})")
    page.wait_for_timeout(150)
    xy = page.evaluate("""(i) => { const q = rc.plotPts[i]; const svg = document.getElementById('rc-plot');
        const r = svg.getBoundingClientRect(); const s = r.width / Number(svg.getAttribute('width'));
        return {x: r.left + q.px * s, y: r.top + q.py * s, id: q.p.id, name: q.p.n}; }""", index)
    page.mouse.move(xy["x"], xy["y"])
    page.wait_for_selector("#rc-tip:not([hidden])", timeout=5000)
    tip = page.inner_text("#rc-tip").replace("\n", " ")
    hovered = page.inner_text("#rc-tip b")          # overlapping points: the nearest one is hovered and opened
    page.mouse.click(xy["x"], xy["y"])
    page.wait_for_selector("#rc-card[open]", timeout=10000)
    page.wait_for_function("(n) => document.getElementById('rc-card-title').textContent === n", arg=hovered)
    xy["name"] = hovered
    return xy, tip


with sync_playwright() as p:
    exe = (sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")) or [None])[-1]
    b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 1000})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "fonts.g" not in m.text and "ERR_NAME" not in m.text else None)
    register(page, "scout" + RUN)
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=60000)   # first open syncs
    page.click('.rc-preset[data-preset="young"]')
    page.wait_for_function("rc.scatter && rc.scatter.filters.preset === 'young' && rc.plotPts.length > 0", timeout=15000)
    note(f"1. footer: {page.inner_text('.build-tag')} | meta: {page.inner_text('#rc-meta')[:120]}")
    note(f"   young talents: {page.inner_text('#rc-summary')[:60]} | plot note: {page.inner_text('#rc-plot-note')[:140]}")
    note(f"   legend: {page.inner_text('#rc-legend').replace(chr(10), ' | ')}")
    page.locator("#rc-plot-card").screenshot(path=str(shots / "c6b_01_scatter_young.png"))
    xy, tip = click_point(page, 0)
    note(f"2. hover tooltip: {tip}")
    note(f"   card opened for {xy['name']}: {page.inner_text('#rc-card-body').replace(chr(10), ' | ')[:520]}")
    note(f"   Sign enabled: {page.is_enabled('#rc-sign')}")
    page.screenshot(path=str(shots / "c6b_02_player_card.png"))
    page.fill("#rc-note", 'Fast <b>left</b> winger & "ready"')
    page.click("#rc-add")
    page.wait_for_selector(".rc-on-list", timeout=10000)
    note(f"3. after Add to shortlist: {page.inner_text('.rc-on-list')} | tab: {page.inner_text('#rc-tab-short')} | note box: {page.input_value('#rc-note')}")
    before = page.evaluate("rc.shortlist.summary")
    squad_before = page.evaluate("async () => (await (await fetch('/api/squad')).json()).players.length")
    page.click("#rc-sign")
    page.wait_for_function("document.getElementById('rc-fit').textContent.includes('already in your squad')", timeout=10000)
    squad_after = page.evaluate("async () => (await (await fetch('/api/squad')).json()).players.map(x => x.name)")
    note(f"4. after Sign: fit '{page.inner_text('#rc-fit')}' | Sign enabled: {page.is_enabled('#rc-sign')} | toast: {page.inner_text('#toast')}")
    note(f"   My Team: {squad_before} -> {len(squad_after)} players; contains {xy['name']}: {xy['name'] in squad_after}")
    page.click("#rc-card-close")
    page.click("#rc-tab-short")
    page.wait_for_function("document.querySelectorAll('#rc-sl-rows tr').length === 1")
    after = page.evaluate("rc.shortlist.summary")
    note(f"5. shortlist summary before signing: to sign {before['to_sign']}, squad price {before['squad_price_to_sign']}M, budget left {before['budget_left']}M")
    note(f"   after signing: {page.inner_text('#rc-sl-summary').replace(chr(10), ' | ')}")
    note(f"   row: {page.inner_text('#rc-sl-rows tr').replace(chr(10), ' | ').replace(chr(9), ' | ')[:300]}")
    note(f"   the note is text, not markup: {page.locator('#rc-sl-rows b').count() == 0}")
    page.screenshot(path=str(shots / "c6b_03_shortlist.png"), full_page=True)
    page.reload()
    page.wait_for_function("document.querySelectorAll('#rc-sl-rows tr').length === 1", timeout=15000)
    note(f"6. refresh keeps the shortlist view and its row: {page.locator('#rc-view-shortlist').is_visible()}")
    page.click("#rc-tab-players")
    page.click('.rc-preset[data-preset="all"]')
    page.fill('#rc-filters input[name="max_price"]', "")
    page.wait_for_function("rc.scatter && rc.scatter.filters.preset === 'all' && rc.scatter.filters.max_price === null && rc.scatter.sampled", timeout=15000)
    note(f"7. all players: {page.inner_text('#rc-plot-note')[:160]}")
    page.locator("#rc-plot-card").screenshot(path=str(shots / "c6b_04_scatter_all_sampled.png"))
    # a coach whose squad is locked (complete squad and an unfinished championship)
    lock = b.new_page(viewport={"width": 1280, "height": 1000})
    lock.on("pageerror", lambda e: errors.append(str(e)))
    register(lock, "locked" + RUN)
    status = lock.evaluate(FILL)
    lock.goto(BASE + "/recruitment.html?preset=young&max_price=")
    lock.wait_for_function("rc.plotPts && rc.plotPts.length > 0", timeout=20000)
    click_point(lock, 3)
    note(f"8. locked coach (championship created: HTTP {status}): Sign enabled: {lock.is_enabled('#rc-sign')} | "
         f"reason: '{lock.inner_text('#rc-fit')}' | link: {lock.get_attribute('#rc-fit a', 'href')}")
    lock.screenshot(path=str(shots / "c6b_05_locked_sign.png"))
    phone = b.new_page(viewport={"width": 390, "height": 860})
    phone.context.add_cookies(page.context.cookies())
    phone.goto(BASE + "/recruitment.html?preset=young")
    phone.wait_for_function("rc.plotPts && rc.plotPts.length > 0", timeout=20000)
    over = phone.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    phone.screenshot(path=str(shots / "c6b_06_phone_plot.png"))
    click_point(phone, 1)
    over_card = phone.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    phone.screenshot(path=str(shots / "c6b_07_phone_card.png"))
    note(f"9. phone 390px: page overflow {over}, with the card open {over_card}")
    # 10. two overlapping filter changes where the OLDER answers arrive last: the page must keep the newer one
    page.goto(BASE + "/recruitment.html?preset=young")
    page.wait_for_function("rc.plotPts && rc.plotPts.length > 0", timeout=20000)
    page.evaluate("""() => { window.__done = []; const orig = window.fetch;
      window.fetch = async (u, o) => { const r = await orig(u, o); const s = String(u);
        if (/\\/api\\/recruitment\\/(players|scatter)\\?/.test(s)) {
          if (!s.includes('role=Defender')) await new Promise((res) => setTimeout(res, 1500));
          window.__done.push(s.includes('role=Defender') ? 'defender' : 'older'); }
        return r; }; }""")
    page.click('.rc-preset[data-preset="all"]')            # its answers are held back 1.5 s
    page.select_option("select[name=role]", "Defender")     # its answers arrive first
    page.wait_for_function("window.__done.filter((x) => x === 'older').length >= 1 && window.__done.length >= 3", timeout=15000)
    page.wait_for_timeout(1800)                             # every held-back answer is in by now
    st = page.evaluate("""() => ({order: window.__done.join(' > '), summary: document.querySelector('#rc-summary b').innerText,
      total: rc.data.total.toLocaleString(), form_role: document.querySelector('select[name=role]').value,
      list_role: rc.data.filters.role, plot_role: rc.scatter.filters.role, url_role: new URLSearchParams(location.search).get('role')})""")
    ok = st["form_role"] == st["list_role"] == st["plot_role"] == st["url_role"] == "Defender" and st["summary"].startswith(st["total"])
    note(f"10. overlapping filter changes, older answers last ({st['order']}): summary '{st['summary']}', form {st['form_role']}, "
         f"list {st['list_role']}, plot {st['plot_role']}, address {st['url_role']} -> newer answer kept: {ok}")
    if not ok:
        errors.append("an older answer overwrote a newer one")
    b.close()
note(f"console/page errors: {errors}")
sys.exit(1 if "an older answer overwrote a newer one" in errors else 0)
