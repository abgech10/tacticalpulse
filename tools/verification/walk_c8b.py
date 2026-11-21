"""v6-C8b browser checklist 0-6 (the web app; the recruitment service must run too, with scores, for step 6):

    python -m tools.verification.walk_c8b http://127.0.0.1:5000 shots

0 Messages, Live: one entry per match, its latest pause; a finished match's entry leaves the Live group
1 My Team: the team rating is the largest figure, with the division and the change since season start
2 sign a player: the rating changes without a reload
3 sell a player: the rating changes
4 the squad list: growth figures coloured, ages with their change after a season, the best XI marker
5 a season ends and a new one starts: the message gives the old and the new rating and the division
6 Simulate, Recruitment, Messages, League and Account still work
Also: My Team at 360 px has no sideways scroll. Exit code 1 if a check fails.
"""
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5000").rstrip("/")
SHOTS = Path(sys.argv[2] if len(sys.argv) > 2 else "shots")
SHOTS.mkdir(parents=True, exist_ok=True)
STAMP = str(int(time.time()) % 100000)
fails = []


def check(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg, flush=True)
    if not ok:
        fails.append(msg)


J = """const j = async (u, m = 'GET', b) => { const r = await fetch(u, {method: m, headers: {'Content-Type': 'application/json'},
    body: b ? JSON.stringify(b) : undefined}); let body = null; try { body = await r.json(); } catch (_) {} return {s: r.status, j: body}; };"""
BUY = J + """
  const rules = {Goalkeeper: 2, Defender: 5, Midfielder: 5, Attacker: 4};
  const have = {}; for (const p of (await j('/api/squad')).j.players) have[p.role] = (have[p.role] || 0) + 1;
  for (const [role, n] of Object.entries(rules)) { let got = have[role] || 0, off = 0;
    while (got < n && off < 2000) { const list = (await j(`/api/players?role=${role}&sort=value&limit=40&offset=${off}`)).j;
      for (const p of list) { if (got < n && (await j('/api/squad/buy', 'POST', {player_id: p.id})).s === 200) got++; } off += 40; } }
  return (await j('/api/squad')).j.complete;"""
REST = J + """
  let n = 0; for (;;) { const nf = (await j('/api/league')).j.next_fixture; if (!nf) return n;
    const r = await j(`/api/fixtures/${nf.id}/play`, 'POST', {}); if (r.s !== 200) return -1; n++; }"""
DECIDED = "document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden"


def api(page, url, method="GET", body=None):
    return page.evaluate("async ([u, m, b]) => { " + J + " return await j(u, m, b); }", [url, method, body])


def my_team(page):
    page.goto(BASE + "/squad.html")
    page.wait_for_load_state("networkidle")
    page.wait_for_function("document.querySelector('#sum-strength').textContent !== '-' || "
                           "document.querySelector('#sum-change').textContent.length > 0")


def rating(page):
    return page.inner_text("#sum-strength")


def market(page, sort, role, max_price):
    """Set the market filters and wait for the list they ask for (the price box waits 300 ms before it asks)."""
    asked = lambda r: "/api/players?" in r.url and all(f"{k}={v}&" in r.url + "&" for k, v in
                                                        (("role", role), ("max_price", max_price), ("sort", sort)))
    with page.expect_response(asked, timeout=30000):
        page.select_option("#f-sort", sort)
        page.select_option("#f-role", role)
        page.fill("#f-max", max_price)
    page.wait_for_function("document.querySelectorAll('#market-body button.mg-buy').length > 0", timeout=30000)
    page.wait_for_timeout(500)                                    # the list is drawn from that answer


def live_entries(page):
    page.goto(BASE + "/message.html?group=live")
    page.wait_for_selector("#ms-list li")
    return page.evaluate("""[...document.querySelectorAll('#ms-list li')].map(li => {
        const a = li.querySelector('a'); return {text: li.textContent.trim(), href: a ? a.getAttribute('href') : null}; })""")


def answer_pause(page):
    page.wait_for_function(DECIDED, timeout=120000)
    if page.locator("#coach[open]").count():
        page.locator(".lv-option", has_text="Keep as is").click()
        page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
        page.click("#coach-continue")
        page.wait_for_function(DECIDED, timeout=120000)
        return True
    return False


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors = []
    ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
            if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text and "status of" not in m.text else None)

    name = "walk8b" + STAMP
    page.goto(BASE + "/login.html#register")
    page.fill("#reg-username", name)
    page.fill("#reg-club", f"{name} FC")
    page.fill("#reg-password", "secret1")
    page.click("#register-form button")
    page.wait_for_url("**/squad.html", timeout=30000)
    page.wait_for_load_state("networkidle")
    check("Build v6-C8b" in page.inner_text("footer"), "footer shows Build v6-C8b")
    check(page.inner_text("#sum-change") == "No season played yet", f"new club: '{page.inner_text('#sum-change')}'")

    # ---------------------------------------------------------------- 2. sign: the rating changes without a reload
    market(page, "rating_desc", "", "12")                         # a strong player first
    page.locator("#market-body button.mg-buy:not([disabled])").first.click()
    page.wait_for_function("document.querySelector('#sum-strength').textContent !== '-'", timeout=30000)
    first = rating(page)
    market(page, "price_asc", "Goalkeeper", "")                   # then a cheap goalkeeper
    page.locator("#market-body button.mg-buy:not([disabled])").first.click()
    page.wait_for_function(f"document.querySelector('#sum-strength').textContent !== '{first}'", timeout=30000)
    second = rating(page)
    check(first != second and float(first) > 0, f"2. two signings, no reload: rating '-' -> {first} -> {second}")
    page.screenshot(path=str(SHOTS / "c8b_02_signed.png"))

    # ---------------------------------------------------------------- 3. sell: the rating changes
    row = page.locator("#squad-list .mg-row", has_text="(").filter(has=page.locator(".mg-sell")).first
    row.locator(".mg-sell").click()
    page.wait_for_function(f"document.querySelector('#sum-strength').textContent !== '{second}'", timeout=30000)
    check(rating(page) != second, f"3. sold one: rating {second} -> {rating(page)}")

    # ---------------------------------------------------------------- the team, then 1 (before any season)
    check(page.evaluate("async () => { " + BUY + " }"), "squad completed through the market")
    my_team(page)
    page.click("#lineup-save")
    page.wait_for_function("document.querySelector('#lineup-state').textContent.startsWith('Saved')", timeout=30000)
    sizes = page.evaluate("""(() => { const big = parseFloat(getComputedStyle(document.querySelector('#sum-strength')).fontSize);
        const others = [...document.querySelectorAll('.mg-summary b')].filter(b => b.id !== 'sum-strength')
          .map(b => parseFloat(getComputedStyle(b).fontSize)); return [big, Math.max(...others)]; })()""")
    check(sizes[0] > sizes[1], f"1. the rating is the largest figure ({sizes[0]}px, the next {sizes[1]}px)")
    check(page.is_visible("#sum-division"), f"1. the division is shown next to it ('{page.inner_text('#sum-division')}')")

    # ---------------------------------------------------------------- 0. Messages, Live
    page.goto(BASE + "/league.html")
    page.click("#join-btn")
    page.wait_for_selector("#start-btn:visible", timeout=30000)
    page.click("#start-btn")
    page.wait_for_selector("#pitch circle, #pitch g", timeout=60000)
    page.goto(BASE + "/")
    page.wait_for_url("**/live.html?fixture=*", timeout=30000)
    page.wait_for_selector("#lv-kickoff:not([hidden])", timeout=30000)
    page.click("#lv-kickoff-live")
    page.wait_for_function(DECIDED, timeout=120000)
    fixture = re.search(r"fixture=(\d+)", page.url).group(1)
    minutes = []
    for _ in range(2):                                            # the first two pauses, each looked up in Messages
        if not page.locator("#coach[open]").count():
            break
        entries = live_entries(page)
        mine = [e for e in entries if e["href"] and f"fixture={fixture}&" in e["href"]]
        minute = re.search(r"minute=(\d+)", mine[0]["href"]).group(1) if mine else None
        minutes.append(minute)
        check(len(mine) == 1 and len(entries) == 1, f"0. Live group: one entry for the match, the pause at {minute}' "
                                                    f"({len(entries)} entr{'y' if len(entries) == 1 else 'ies'})")
        page.goto(BASE + "/" + mine[0]["href"])                       # the entry still opens its live pause
        page.wait_for_function(DECIDED, timeout=60000)
        answer_pause(page)
    check(len(minutes) == 2 and minutes[0] != minutes[1], f"0. after a decision the entry shows the later pause: {minutes}")
    page.screenshot(path=str(SHOTS / "c8b_00_live_page.png"))
    while page.locator("#coach[open]").count():
        answer_pause(page)
    page.wait_for_selector("#lv-report:not([hidden])", timeout=120000)
    page.goto(BASE + "/message.html?group=live")
    page.wait_for_selector("#ms-list li")
    check(page.locator("#ms-list li.ms-empty").count() == 1, f"0. the finished match left the Live group: "
                                                              f"'{page.inner_text('#ms-list')[:60]}'")
    check("Live" in page.inner_text("#ms-tab-live") and not page.is_visible("#ms-tab-live .ms-count"),
          "0. the Live tab has no unread count")
    page.screenshot(path=str(SHOTS / "c8b_00_messages_live.png"))

    # ---------------------------------------------------------------- the rest of the season, then 4 and 1
    played = page.evaluate("async () => { " + REST + " }")
    check(played > 0, f"the rest of the season played ({played} matches)")
    my_team(page)
    colours = page.evaluate("""[...document.querySelectorAll('#squad-list .mg-growth')].map(g =>
        [g.className, getComputedStyle(g).color])""")
    ups = {c for cls, c in colours if "is-up" in cls}
    downs = {c for cls, c in colours if "is-down" in cls}
    check(colours and ups <= {"rgb(21, 128, 61)"} and downs <= {"rgb(185, 28, 28)"},
          f"4. growth figures coloured: {len(ups and [1] or [])} green set {ups}, red set {downs}")
    aged = page.locator("#squad-list .mg-aged").all_inner_texts()
    rows = page.locator("#squad-list .mg-row").count()
    check(len(aged) == rows > 0 and {t.strip() for t in aged} == {"(+1)"},
          f"4. ages show their change after a season: {len(aged)} of {rows} players {sorted({t.strip() for t in aged})}")
    check(page.locator("#squad-list .mg-xi").count() == 11, f"4. best XI marker on {page.locator('#squad-list .mg-xi').count()} players")
    change = page.inner_text("#sum-change")
    cls = page.get_attribute("#sum-change", "class")
    status = api(page, "/api/squad")["j"]["rating"]
    expect = ("No change this season" if status["change"] == 0 else
              f"{'▲ +' if status['change'] > 0 else '▼ −'}{abs(status['change']):.1f} since season start")
    check(change == expect, f"1. change since season start: '{change}' ({cls}; start {status['season_start']}, now {status['value']})")
    colour = page.evaluate("getComputedStyle(document.querySelector('#sum-change')).color")
    check({"is-up": "rgb(21, 128, 61)", "is-down": "rgb(185, 28, 28)", "is-same": "rgb(180, 83, 9)"}.get(cls.split()[-1]) == colour,
          f"1. its status colour: {colour}")
    page.screenshot(path=str(SHOTS / "c8b_04_my_team_after_season.png"), full_page=True)

    # ---------------------------------------------------------------- 5. a new season and its message
    page.goto(BASE + "/league.html")
    page.locator("button", has_text="Start next season").click()
    page.wait_for_load_state("networkidle")
    time.sleep(0.5)
    page.goto(BASE + "/message.html?group=news")
    page.wait_for_selector("#ms-list li")
    newest = page.locator("#ms-list li").first.inner_text()
    m = re.search(r"New season: your team rating is (\d+\.\d) \(was (\d+\.\d), ([+-]\d+\.\d|no change)\)\. "
                  r"You are in Division ([A-E])\.", newest)
    check(bool(m) and float(m.group(2)) == status["season_start"] and float(m.group(1)) == status["value"],
          f"5. the new-season message: '{m.group(0) if m else newest[:120]}'")
    page.screenshot(path=str(SHOTS / "c8b_05_new_season_message.png"))
    my_team(page)
    check(page.inner_text("#sum-change") == "No change this season", f"5. a new season starts at no change: "
                                                                     f"'{page.inner_text('#sum-change')}'")
    check(page.locator("#squad-list .mg-aged").count() == 0, "5. and the ages show no change in the new season")

    # ---------------------------------------------------------------- 6. the rest of the site
    page.goto(BASE + "/league.html")
    page.wait_for_load_state("networkidle")
    if page.locator("#start-btn:visible").count():
        page.click("#start-btn")
        page.wait_for_load_state("networkidle")
    page.wait_for_function("document.querySelector('#league-title').textContent.startsWith('Division')", timeout=30000)
    check(True, f"6. League opens: '{page.inner_text('#league-title')}'")
    my_team(page)
    page.click("#simulate-btn")
    page.wait_for_url(re.compile(r".*/(live|match)\.html\?.*"), timeout=60000)
    check(bool(re.search(r"/(live|match)\.html\?", page.url)), f"6. Simulate opens {page.url[len(BASE):]}")
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=120000)
    check(page.locator("#rc-rows tr").count() > 0, f"6. Recruitment lists {page.locator('#rc-rows tr').count()} rows")
    page.goto(BASE + "/message.html")
    page.wait_for_selector("#ms-list li")
    check(page.locator("#ms-list li").count() > 0, "6. Messages lists its entries")
    page.goto(BASE + "/account.html")
    page.wait_for_function("document.querySelector('#ac-club').textContent !== '-'", timeout=30000)
    check(page.inner_text("#ac-club") == f"{name} FC", f"6. Account shows the club '{page.inner_text('#ac-club')}'")
    check(not errors, f"no page errors {errors[:3]}")

    phone = browser.new_context(viewport={"width": 360, "height": 800}, storage_state=ctx.storage_state())
    small = phone.new_page()
    small.goto(BASE + "/squad.html")
    small.wait_for_load_state("networkidle")
    widths = small.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    check(widths[0] <= widths[1], f"My Team at 360 px: no sideways scroll ({widths[0]} <= {widths[1]})")
    small.screenshot(path=str(SHOTS / "c8b_360_my_team.png"))
    browser.close()

print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
raise SystemExit(1 if fails else 0)
