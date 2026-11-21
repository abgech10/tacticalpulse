"""v6-C7d browser checklist 1-9 (and the C7b, C7c and C7d checks behind them). The server must be running with a
recruitment score file (see README.txt), on a database of this build:

    RECRUITMENT_SOURCE_FILE=<csv> python -m tools.verification.serve <db> 5001
    python -m tools.verification.walk_c7d http://127.0.0.1:5001 shots

1 live match at 60': "Change a player" enabled at 0 to 4 substitutions (the real pauses, then 2 and 4 drawn from server
  states), disabled with the reason at 5; from the second pause on the picker is usable (the C7b bug)
2 a defender for a defender: allowed, verdict and momentum; a defender for a midfielder: refused (picker and server)
3 the report: the change in the decision list and in "Tactics impact" (live page and match.html)
4 log in with no team: My Team (Simulate disabled with the reason); log in with a team in a league: the next match
5 Simulate plays a friendly against a bot when no fixture is due (and a friendly against a chosen club of another
  division leaves the league table unchanged; the opponent list is bots only)
6 divisions: Division B and Division C show visibly different average ratings; a promotion message at a new season;
  titles per division with the weighted total on the league and Account pages
7 Championships and Simulation are gone from every navbar (Articles and Live Score kept); their URLs say "Not found"
8 Account: no email section; sign out works
9 Messages, Recruitment (the shortlist name opens the card, the row note is saved), Tactics, League, Analysis, Live Score
  and Articles still work
Exit code 1 if a check fails.
"""
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:5001"
SHOTS = Path(sys.argv[2] if len(sys.argv) > 2 else "shots")
SHOTS.mkdir(parents=True, exist_ok=True)
STAMP = str(int(time.time()) % 100000)
fails = []
NAV = ["Home", "My Team", "League", "Recruitment", "Analysis", "Live Score", "Articles", "Messages"]


def check(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg, flush=True)
    if not ok:
        fails.append(msg)


J = """const j = async (u, m = 'GET', b) => { const r = await fetch(u, {method: m, headers: {'Content-Type': 'application/json'},
    body: b ? JSON.stringify(b) : undefined}); let body = null; try { body = await r.json(); } catch (_) {} return {s: r.status, j: body}; };"""

BUY = J + """
  const rules = {Goalkeeper: 2, Defender: 5, Midfielder: 5, Attacker: 4};
  for (const [role, n] of Object.entries(rules)) { let have = 0, off = 0;
    while (have < n && off < 2000) { const list = (await j(`/api/players?role=${role}&sort=${sort}&limit=40&offset=${off}${extra}`)).j;
      for (const p of list) { if (have < n && (await j('/api/squad/buy', 'POST', {player_id: p.id})).s === 200) have++; } off += 40; } }
  return (await j('/api/squad')).j.complete;"""

DECIDED = "document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden"


def api(page, url, method="GET", body=None):
    return page.evaluate("async ([u, m, b]) => { " + J + " return await j(u, m, b); }", [url, method, body])


def buy_squad(page, sort="value", extra=""):
    return page.evaluate("async ([sort, extra]) => { " + BUY + " }", [sort, extra])


def pair_index(page, out_role, in_role):
    return page.evaluate("""([o, i]) => { const ch = lv.state.pause.change;
        const a = ch.off.findIndex((p) => p.role === o), b = ch.on.findIndex((p) => p.available && p.role === i);
        return a < 0 || b < 0 ? null : {off: a, on: b, out: ch.off[a], inn: ch.on[b]}; }""", [out_role, in_role])


def keep(page):
    page.locator(".lv-option", has_text="Keep as is").click()
    page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
    page.click("#coach-continue")
    page.wait_for_function(DECIDED, timeout=120000)


def register(page, name):
    page.goto(BASE + "/login.html#register")
    page.fill("#reg-username", name)
    page.fill("#reg-club", f"{name} FC")
    page.fill("#reg-password", "secret1")
    page.click("#register-form button")


def login(page, name):
    page.goto(BASE + "/login.html#login")
    page.fill("#login-username", name)
    page.fill("#login-password", "secret1")
    page.click("#login-form button")


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors = []

    def new_page():
        ctx = browser.new_context(viewport={"width": 1366, "height": 900})
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
              if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text and "status of 4" not in m.text else None)
        return pg

    # ---------------------------------------------------------------- 4a. no team: My Team, Simulate disabled
    page = new_page()
    name = "walkd" + STAMP
    register(page, name)
    page.wait_for_url("**/squad.html", timeout=30000)
    check(page.url.endswith("/squad.html"), f"4. a new manager with no team lands on My Team ({page.url[len(BASE):]})")
    page.wait_for_function("document.querySelector('#simulate-reason').textContent.length > 0")
    check(page.is_disabled("#simulate-btn") and page.inner_text("#simulate-reason") ==
          "Build your team first: a complete squad and a saved lineup",
          f"4. Simulate is disabled with the reason: '{page.inner_text('#simulate-reason')}'")
    page.locator("#play-card").screenshot(path=str(SHOTS / "c7d_04_no_team.png"))
    page.goto(BASE + "/")
    check(page.url.endswith("/squad.html"), "4. Home sends him to My Team as well")

    # ---------------------------------------------------------------- 5. Simulate: a friendly when no fixture is due
    check(buy_squad(page), "5. squad bought (the market, 16 players)")
    page.goto(BASE + "/squad.html")
    page.wait_for_function("document.querySelector('#lineup-state').textContent.length > 0")
    check(page.is_disabled("#simulate-btn"), "5. complete squad, no lineup yet: Simulate still disabled")
    page.select_option("#lineup-formation", "3-4-3")                 # a back three: two defenders on the bench
    page.click("#lineup-save")
    page.wait_for_function("!document.querySelector('#simulate-btn').disabled", timeout=30000)
    check("Saved: 3-4-3" in page.inner_text("#lineup-state"), f"5. 'Save the best XI' saves the lineup: '{page.inner_text('#lineup-state')[:60]}'")
    check("friendly against a club of your division" in page.inner_text("#play-next"),
          f"5. no league match due: '{page.inner_text('#play-next')[:110]}'")
    badge = page.evaluate("document.querySelector('#sum-division').textContent")      # upper case by CSS
    check(badge.startswith("Division E"), f"5. My Team shows the division by rating: '{badge}'")
    page.locator("#play-card").screenshot(path=str(SHOTS / "c7d_05_ready.png"))
    page.click("#simulate-btn")
    page.wait_for_url("**/match.html?friendly=*", timeout=60000)
    page.wait_for_selector("#scoreboard:not([hidden])")
    page.click('[data-speed="0"]')
    page.wait_for_selector("#tactics-report:not([hidden])", timeout=30000)
    seed = page.inner_text("#sb-seed")
    check(page.inner_text("#mt-title") == "Friendly" and f"{name} FC" in page.inner_text("#sb-home") and seed.isdigit(),
          f"5. Simulate played a friendly: {page.inner_text('#sb-home')} v {page.inner_text('#sb-away')}, seed {seed}")
    page.screenshot(path=str(SHOTS / "c7d_05_friendly_report.png"), full_page=False)
    fid = int(re.search(r"friendly=(\d+)", page.url).group(1))
    stored = api(page, f"/api/friendlies/{fid}")["j"]
    check(str(stored["seed"]) == seed and stored["meta"]["friendly"]["division"] == "E",
          f"5. stored with its seed, against a Division E bot ({stored['meta']['friendly']['opponent']})")
    opp = api(page, "/api/friendlies/opponents")["j"]
    clubs = [o for d in opp["divisions"] for o in d["opponents"]]
    check(len(clubs) == 681 and all(o["is_bot"] for o in clubs), f"5. the opponent list is bots only ({len(clubs)} real clubs)")

    # ---------------------------------------------------------------- 4b. a team in a league: straight to the next match
    page.goto(BASE + "/league.html")
    page.click("#join-btn")
    page.wait_for_selector("#start-btn:visible", timeout=30000)
    page.click("#start-btn")
    page.wait_for_selector("#league-main:not([hidden])", timeout=30000)
    league = api(page, "/api/league")["j"]
    before_table = league["standings"]
    # friendly against a chosen club of another division (A): the table does not change
    page.goto(BASE + "/squad.html")
    page.wait_for_function("document.querySelector('#fr-club').options.length > 0")
    page.select_option("#fr-division", "A")
    page.wait_for_timeout(200)
    chosen = page.evaluate("document.querySelector('#fr-club').selectedOptions[0].textContent")
    page.click("#fr-play")
    page.wait_for_url("**/match.html?friendly=*", timeout=60000)
    after_table = api(page, "/api/league")["j"]["standings"]
    check(after_table == before_table, f"5. a friendly against {chosen} (Division A) leaves the league table unchanged")
    page.click("#nav-account") if False else None
    page.evaluate("async () => { await fetch('/api/auth/logout', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}); }")
    login(page, name)
    page.wait_for_url("**/live.html?fixture=*", timeout=30000)
    fixture = int(re.search(r"fixture=(\d+)", page.url).group(1))
    check(fixture == league["next_fixture"]["id"], f"4. log in with a team in a league: straight to the next match ({page.url[len(BASE):]})")
    page.wait_for_selector("#lv-kickoff:not([hidden])", timeout=30000)
    check("Matchday 1" in page.inner_text("#lv-kickoff-heading"), f"4. the match is ready to kick off: '{page.inner_text('#lv-kickoff-text')}'")
    page.locator("#lv-kickoff").screenshot(path=str(SHOTS / "c7d_04_next_match.png"))
    page.click("#lv-kickoff-live")
    page.wait_for_function(DECIDED, timeout=60000)

    # ---------------------------------------------------------------- 1-3. live coaching
    while page.locator("#coach[open]").count() and page.evaluate("lv.state.pause.minute") < 60:
        keep(page)
    if not page.locator("#coach[open]").count():
        check(False, "1. the match reached full time without a pause from 60' on")
    else:
        minute = page.evaluate("lv.state.pause.minute")
        used = page.evaluate("lv.state.pause.change.used")
        btn = page.locator("#coach-change")
        check(btn.is_enabled() and f"Substitutions used: {used} of 5" in btn.inner_text(),
              f"1. the {minute}' pause: 'Change a player' enabled at {used} of 5")
        btn.click()
        m = pair_index(page, "Defender", "Midfielder") or pair_index(page, "Defender", "Attacker")
        page.select_option("#pick-off", str(m["off"]))
        page.select_option("#pick-on", str(m["on"]))
        refusal = page.inner_text("#pick-error")
        check(page.locator("#pick-error").is_visible() and refusal.startswith("Same line only:") and page.is_disabled("#pick-confirm"),
              f"2. a defender for a {m['inn']['role'].lower()} is refused: '{refusal[:90]}'")
        server = page.evaluate("""async ([id, minute, out, inn]) => { const r = await fetch(`/api/fixtures/${id}/live/decide`,
            {method: 'POST', headers: {'Content-Type': 'application/json'},
             body: JSON.stringify({option_id: 'change', minute, change: {out, in: inn}})}); return [r.status, (await r.json()).error]; }""",
            [fixture, minute, m["out"]["name"], m["inn"]["name"]])
        check(server[0] == 400 and server[1] == refusal, f"2. the server refuses it with the same words ({server[0]})")
        d = pair_index(page, "Defender", "Defender")
        line = "defender for a defender"
        if d is None:
            print("NOTE  no bench defender was free at this pause; a same-line pair instead")
            d, line = pair_index(page, "Midfielder", "Midfielder") or pair_index(page, "Attacker", "Attacker"), "same-line pair"
        page.select_option("#pick-off", str(d["off"]))
        page.select_option("#pick-on", str(d["on"]))
        check(page.is_enabled("#pick-confirm") and not page.locator("#pick-error").is_visible(),
              f"2. a {line} ({d['out']['name']} off, {d['inn']['name']} on): Confirm enabled")
        page.click("#pick-confirm")
        page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
        call, mom = page.inner_text("#coach-call"), page.inner_text("#lv-mom")
        check(call.split(".")[0] in ("Good call", "Fair call", "Poor call") and bool(mom.strip()),
              f"2. verdict '{call[:60]}' and momentum '{mom[:60]}'")
        page.locator("#coach").screenshot(path=str(SHOTS / "c7d_02_verdict.png"))
        label = f"Change: {d['inn']['name']} on for {d['out']['name']}"
        page.click("#coach-continue")
        page.wait_for_function(DECIDED, timeout=120000)
        if page.locator("#coach[open]").count():                    # the next pause (75' or a goal against)
            used2 = page.evaluate("lv.state.pause.change.used")
            btn = page.locator("#coach-change")
            check(btn.is_enabled() and f"Substitutions used: {used2} of 5" in btn.inner_text(),
                  f"1. the next pause ({page.evaluate('lv.state.pause.minute')}'): still enabled at {used2} of 5")
            btn.click()
            usable = page.evaluate("""() => ['pick-off', 'pick-on', 'pick-cancel'].map((id) => {
                const e = document.getElementById(id); return !e.disabled && getComputedStyle(e).cursor !== 'not-allowed'; })""")
            check(all(usable), f"1. the picker of the second pause is usable (Take off, Bring on, Cancel: {usable}); the C7b bug is fixed")
            check(page.is_disabled("#pick-confirm"), "1. Confirm stays disabled until both players are chosen")
            page.locator("#coach").screenshot(path=str(SHOTS / "c7d_01_second_pause.png"))
            page.click("#pick-cancel")
            keep(page)
        while page.locator("#coach[open]").count():
            keep(page)
        decisions, impact = page.inner_text("#lv-report-decisions"), page.inner_text("#lv-impact")
        check(label in decisions, "3. the live report's decision list shows the change")
        check("Coach's change" in impact and d["inn"]["name"] in impact, "3. the live report's Tactics impact shows it")
        page.locator("#lv-report").screenshot(path=str(SHOTS / "c7d_03_report.png"))
        page.click("#lv-replay")
        page.wait_for_url(f"**/match.html?fixture={fixture}")
        page.click('[data-speed="0"]')
        page.wait_for_selector("#tactics-report:not([hidden])", timeout=30000)
        tr = page.inner_text("#tactics-report")
        check(label in tr and "Coach's change" in tr, "3. 'Watch the full match' opens match.html: Tactics impact and Live decisions show it")
        page.locator("#tactics-report").screenshot(path=str(SHOTS / "c7d_03_match_page.png"))
        # 0 to 4 enabled, 5 disabled with the reason: server pause states drawn in the dialog
        page.goto(BASE + f"/live.html?fixture={fixture}")
        page.wait_for_selector("#lv-report:not([hidden])")
        states = {}
        for n in (0, 2, 4, 5):
            states[n] = page.evaluate("""(n) => { const pause = {minute: 80, situation: 'Check', options: [{id: 'keep', label: 'Keep as is', detail: '', preview: ''}],
                change: {available: n < 5, reason: n < 5 ? null : 'All 5 substitutions are used.', used: n, limit: 5, off: [], on: []}};
                lv.state = {...lv.state, pause}; openDialog(pause); const b = document.querySelector('#coach-change');
                const r = [b.disabled, b.innerText]; document.querySelector('#coach').close(); return r; }""", n)
        check(all(not states[n][0] for n in (0, 2, 4)), "1. at 0, 2 and 4 substitutions the option is enabled")
        check(states[5][0] and "Substitution limit reached: 5 of 5 used" in states[5][1],
              f"1. at 5 it is disabled with the reason: '{states[5][1].splitlines()[1] if len(states[5][1].splitlines()) > 1 else states[5][1]}'")

    # ---------------------------------------------------------------- 6. divisions, promotion, titles
    for _ in range(20):
        nf = api(page, "/api/league")["j"]["next_fixture"]
        if not nf:
            break
        api(page, f"/api/fixtures/{nf['id']}/play", "POST", {})
    page.goto(BASE + "/league.html")
    page.wait_for_selector("#divisions-card:not([hidden])")
    rows = page.evaluate("""() => [...document.querySelectorAll('#dv-list li')].map((li) => [li.querySelector('b').textContent,
                              Number(li.querySelector('.dv-avg').textContent)])""")
    avg = dict(rows)
    check(avg.get("Division B", 0) - avg.get("Division C", 0) >= 1.5,
          f"6. Division B and Division C show visibly different averages: {avg.get('Division B')} v {avg.get('Division C')}")
    page.locator("#divisions-card").screenshot(path=str(SHOTS / "c7d_06_divisions.png"))
    honours = api(page, "/api/achievements")["j"]["summary"]
    check(page.inner_text("#hon-titles").startswith(honours["titles_text"]),
          f"6. the trophy cabinet shows titles per division and the total: '{page.inner_text('#hon-titles')}'")
    squad = api(page, "/api/squad")["j"]
    for pl in squad["players"]:                                      # a better squad between seasons
        api(page, "/api/squad/sell", "POST", {"player_id": pl["id"]})
    buy_squad(page, "rating_desc", "&max_price=6.3")
    rating = api(page, "/api/squad")["j"]["strength"]
    page.goto(BASE + "/squad.html")
    page.click("#lineup-save")
    page.wait_for_timeout(500)
    new = api(page, "/api/league/new-season", "POST", {})["j"]
    msg = [m["text"] for m in api(page, "/api/messages?group=news")["j"]["messages"] if m["text"].startswith(("Promoted", "Relegated"))]
    check(new["league"]["move"] == "up" and msg and msg[0].startswith(f"Promoted to Division {new['league']['division']}: you move up from Division E"),
          f"6. new season with a better squad (rating {rating}): '{msg[0] if msg else 'no message'}'")
    page.goto(BASE + "/league.html")
    page.wait_for_selector("#tier-badge:not([hidden])")
    shown = page.evaluate("document.querySelector('#tier-badge').textContent")       # (the badge is upper case by CSS)
    check(shown.startswith(f"Division {new['league']['division']}↑") and page.get_attribute("#tier-badge", "title").startswith("Promoted from Division E"),
          f"6. the league page shows the division and the arrow: '{shown}' (title '{page.get_attribute('#tier-badge', 'title')}')")
    page.locator(".mg-hero").screenshot(path=str(SHOTS / "c7d_06_promoted.png"))

    # ---------------------------------------------------------------- 7. navbar and removed pages
    for url in ("/squad.html", "/league.html", "/recruitment.html", "/analysis.html", "/lifescore.html", "/articles.html",
                "/message.html", "/account.html", "/live.html", "/match.html", "/login.html", "/start.html"):
        page.goto(BASE + url)
        labels = page.evaluate("[...document.querySelectorAll('#nav-links a')].map((a) => a.textContent.trim().replace(/\\s*\\d+$/, ''))")
        if labels[:8] != NAV or labels[8] not in ("Account", "Sign in"):
            check(False, f"7. navbar on {url}: {labels}")
            break
    else:
        check(True, f"7. every page's navbar: {', '.join(NAV)}, Account (no Championships, no Simulation)")
    for url in ("/simulation.html", "/championships.html"):
        r = page.goto(BASE + url)
        check(r.status == 404 and "Not found" in page.inner_text("h1"), f"7. {url} shows 'Not found' ({r.status})")
    page.screenshot(path=str(SHOTS / "c7d_07_not_found.png"))

    # ---------------------------------------------------------------- 9. the other pages still work
    page.goto(BASE + "/message.html")
    page.wait_for_selector("#ms-list li")
    items = page.inner_text("#ms-list")
    check("Friendly:" in items and "FRIENDLY" in items.upper(), "9. Messages > Matches lists the friendlies, tagged Friendly")
    page.click("#ms-tab-news")
    page.wait_for_function("document.querySelector('#ms-list').textContent.includes('Promoted')")
    check(True, "9. Messages > League news has the promotion message")
    scout = new_page()                                                # a second manager: no squad, the whole budget to look at
    register(scout, "walkr" + STAMP)
    scout.wait_for_url("**/squad.html", timeout=30000)
    main_page, page = page, scout
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=120000)
    page.click("#rc-rows .rc-name-btn")
    page.wait_for_selector("#rc-card[open]")
    player = page.inner_text("#rc-card-title")
    page.click('#rc-card button:has-text("Add to shortlist")')
    page.wait_for_function("document.querySelector('#rc-tab-short').textContent.includes('(1)')")
    page.click("#rc-card-close")
    page.click("#rc-tab-short")
    page.wait_for_selector("#rc-sl-rows tr")
    page.locator("#rc-sl-rows .rc-name-btn").first.click()
    page.wait_for_selector("#rc-card[open]")
    check(page.inner_text("#rc-card-title") == player, f"9. Recruitment: the shortlist name opens {player}'s card")
    page.click("#rc-card-close")
    page.fill("#rc-sl-rows .rc-row-note textarea", "Watch again")
    page.click("#rc-sl-rows .rc-row-note button")
    page.wait_for_function("document.querySelector('.rc-row-note-status').textContent === 'Note saved'")
    check(True, "9. Recruitment: the note on the row is saved")
    page = main_page
    page.goto(BASE + "/league.html")
    page.wait_for_selector("#open-league:not([hidden]), #league-main:not([hidden])", timeout=30000)
    check(page.is_visible("#pitch") or page.locator("#open-league").is_visible(), "9. League page (the open league) loads")
    api(page, "/api/league/start", "POST", {})
    page.reload()
    page.wait_for_selector("#pitch circle, #pitch g", timeout=30000)
    check(page.locator("#pitch").is_visible() and page.locator("#lu-players input").count() == 16,
          "9. Tactics: the pitch and the lineup picker load (16 players)")
    page.goto(BASE + "/analysis.html")
    page.wait_for_function("document.querySelector('#an-subtitle').textContent.length > 0", timeout=30000)
    check("Division" in page.inner_text("#an-subtitle") or "season" in page.inner_text("#an-subtitle").lower(),
          f"9. Analysis loads: '{page.inner_text('#an-subtitle')[:80]}'")
    for url, sel in (("/lifescore.html", "main"), ("/articles.html", "main")):
        r = page.goto(BASE + url)
        check(r.status == 200 and page.locator(sel).is_visible(), f"9. {url} loads")

    # ---------------------------------------------------------------- 8. account
    page.goto(BASE + "/account.html")
    page.wait_for_function("document.querySelector('#ac-username').textContent !== '-'")
    body = page.inner_text("main")
    check("Email" not in body and page.locator("#ac-email-form").count() == 0,
          "8. Account: no email section")
    check(page.inner_text("#ac-club") == f"{name} FC" and page.inner_text("#ac-titles") == honours["titles_text"],
          f"8. Account: club details and titles ('{page.inner_text('#ac-titles')}')")
    page.locator("main").screenshot(path=str(SHOTS / "c7d_08_account.png"))
    page.click("#ac-signout")
    page.wait_for_url("**/index.html", timeout=30000)
    check('data-page="start"' in page.content() and api(page, "/api/auth/me")["j"]["user"] is None,
          "8. Sign out works: the start page, signed out")
    check(not errors, f"no page errors {errors[:3]}")
    browser.close()

print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
sys.exit(1 if fails else 0)
