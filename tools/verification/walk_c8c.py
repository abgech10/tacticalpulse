"""v6-C8c browser checklist 1-4 (the web app; the recruitment service must run too, with scores, for Recruitment):

    python -m tools.verification.walk_c8c http://127.0.0.1:5000 shots

1 finish a season: My Team shows each player's overall and its change this season
2 open a computer club on the League page: its players' ratings changed compared with before the season
3 next season: the bot clubs' rating and the team rating reflect the changes
4 the rating, divisions, friendlies, Simulate and Messages still work as in v6-C8b
Also: My Team and the club dialog at 360 px have no sideways scroll. Exit code 1 if a check fails.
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


def api(page, url, method="GET", body=None):
    return page.evaluate("async ([u, m, b]) => { " + J + " return await j(u, m, b); }", [url, method, body])["j"]


def my_team(page):
    page.goto(BASE + "/squad.html")
    page.wait_for_load_state("networkidle")
    page.wait_for_function("document.querySelector('#sum-strength').textContent !== '-' || "
                           "document.querySelector('#sum-change').textContent.length > 0")
    page.wait_for_function("document.querySelectorAll('#squad-list .mg-row').length > 0", timeout=30000)


def league_page(page):
    page.goto(BASE + "/league.html")
    page.wait_for_load_state("networkidle")
    page.wait_for_function("document.querySelector('#league-title').textContent.startsWith('Division')", timeout=30000)


def open_club(page, member_id):
    page.click(f".mg-club-open[data-member='{member_id}']")
    page.wait_for_selector("#club-dialog[open]", timeout=30000)
    page.wait_for_function("document.querySelectorAll('#club-players tr').length > 0", timeout=30000)
    rows = page.evaluate("""[...document.querySelectorAll('#club-players tr')].map(tr => {
        const c = tr.querySelectorAll('td'); const g = c[3].querySelector('.mg-growth');
        return {name: c[0].textContent.replace('In the best XI: ', '').replace(/^XI/, '').trim(),
                rating: parseFloat(c[3].textContent), change: g ? g.textContent.trim() : null,
                age: c[2].textContent.trim(), cls: g ? g.className : null, colour: g ? getComputedStyle(g).color : null}; })""")
    return rows, page.inner_text(".mg-club-sub")


def close_club(page):
    page.click("#club-close")
    page.wait_for_selector("#club-dialog:not([open])", state="attached", timeout=10000)


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors = []
    ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
            if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text and "status of" not in m.text else None)

    name = "walk8c" + STAMP
    page.goto(BASE + "/login.html#register")
    page.fill("#reg-username", name)
    page.fill("#reg-club", f"{name} FC")
    page.fill("#reg-password", "secret1")
    page.click("#register-form button")
    page.wait_for_url("**/squad.html", timeout=30000)
    page.wait_for_load_state("networkidle")
    check("Build v6-C8c" in page.inner_text("footer"), "footer shows Build v6-C8c")
    check(page.evaluate("async () => { " + BUY + " }"), "squad completed through the market")
    my_team(page)
    page.click("#lineup-save")
    page.wait_for_function("document.querySelector('#lineup-state').textContent.startsWith('Saved')", timeout=30000)

    # ---------------------------------------------------------------- 4. the rating and a friendly, before the season
    sizes = page.evaluate("""(() => { const big = parseFloat(getComputedStyle(document.querySelector('#sum-strength')).fontSize);
        const others = [...document.querySelectorAll('.mg-summary b')].filter(b => b.id !== 'sum-strength')
          .map(b => parseFloat(getComputedStyle(b).fontSize)); return [big, Math.max(...others)]; })()""")
    check(sizes[0] > sizes[1], f"4. the team rating is the largest figure ({sizes[0]}px, the next {sizes[1]}px)")
    start_rating = page.inner_text("#sum-strength")
    page.wait_for_function("document.querySelectorAll('#fr-club option').length > 0", timeout=30000)
    page.click("#fr-play")
    page.wait_for_url("**/match.html?friendly=*", timeout=60000)
    page.wait_for_function("document.querySelector('#mt-title').textContent === 'Friendly' && "
                           "document.querySelector('#sb-home').textContent.trim().length > 0", timeout=60000)
    check(True, f"4. a friendly plays: {page.inner_text('#sb-home')} v {page.inner_text('#sb-away')}")
    my_team(page)
    check(page.inner_text("#sum-strength") == start_rating, f"4. the friendly left the rating at {start_rating}")
    before_squad = {pl["id"]: pl for pl in api(page, "/api/squad")["players"]}

    # ---------------------------------------------------------------- a season, with a computer club opened first
    page.goto(BASE + "/league.html")
    page.click("#join-btn")
    page.wait_for_selector("#start-btn:visible", timeout=30000)
    page.click("#start-btn")
    league_page(page)
    page.wait_for_selector(".mg-club-open", timeout=30000)
    member = int(page.get_attribute(".mg-club-open >> nth=0", "data-member"))
    club_rows_before, club_sub_before = open_club(page, member)
    before_club = api(page, f"/api/league/clubs/{member}")
    check(len(club_rows_before) == len(before_club["players"]) > 11 and not any(r["change"] for r in club_rows_before)
          and "No change this season" in club_sub_before,
          f"2. before the season, {before_club['name']} lists {len(club_rows_before)} players, no change yet "
          f"('{club_sub_before}')")
    page.screenshot(path=str(SHOTS / "c8c_02_club_before.png"))
    close_club(page)
    divisions_before = {d["division"]: d["average"] for d in api(page, "/api/league")["divisions"]}
    market_before = {pl["id"]: pl["overall"] for pl in api(page, "/api/players?sort=rating_desc&limit=40")}
    played = page.evaluate("async () => { " + REST + " }")
    check(played > 0, f"the season played ({played} matches)")

    # ---------------------------------------------------------------- 1. My Team after the season
    my_team(page)
    squad = api(page, "/api/squad")
    shown = page.evaluate("""[...document.querySelectorAll('#squad-list .mg-row')].map(r => {
        const g = r.querySelector('.mg-growth'), a = r.querySelector('.mg-aged');
        return {text: r.textContent, change: g ? g.textContent.trim() : null, cls: g ? g.className : null,
                colour: g ? getComputedStyle(g).color : null, aged: a ? a.textContent.trim() : null}; })""")
    moved = [pl for pl in squad["players"] if pl["season_change"]]
    check(len(shown) == len(squad["players"]) and sum(1 for s in shown if s["change"]) == len(moved) > 0,
          f"1. My Team shows every player's overall and his change this season ({len(moved)} of {len(shown)} moved)")
    right = all(pl["season_change"] == round(pl["overall"] - before_squad[pl["id"]]["overall"], 1) for pl in squad["players"])
    check(right, "1. each change is the player's overall now minus before the season")
    ups = {s["colour"] for s in shown if s["cls"] and "is-up" in s["cls"]}
    downs = {s["colour"] for s in shown if s["cls"] and "is-down" in s["cls"]}
    check(ups <= {"rgb(21, 128, 61)"} and downs <= {"rgb(185, 28, 28)"} and (ups or downs),
          f"1. the change figures are coloured (green {ups}, red {downs})")
    check({s["aged"] for s in shown} == {"(+1)"}, f"1. and every age shows (+1): {sorted({str(s['aged']) for s in shown})}")
    page.screenshot(path=str(SHOTS / "c8c_01_my_team_after_season.png"), full_page=True)

    # ---------------------------------------------------------------- 2. the computer club after the season
    league_page(page)
    page.wait_for_selector(f".mg-club-open[data-member='{member}']", timeout=30000)
    club_rows_after, club_sub_after = open_club(page, member)
    old = {r["name"]: r["rating"] for r in club_rows_before}
    changed = [r for r in club_rows_after if r["name"] in old and r["rating"] != old[r["name"]]]
    check(len(changed) > 0 and len(club_rows_after) == len(club_rows_before),
          f"2. {before_club['name']}: {len(changed)} of {len(club_rows_after)} players' ratings changed since before the season")
    after_club = api(page, f"/api/league/clubs/{member}")
    marks = [r for r in club_rows_after if r["change"]]
    check(len(marks) == sum(1 for pl in after_club["players"] if pl["season_change"]) > 0
          and all(abs(r["rating"] - old[r["name"]] - float(r["change"].replace("−", "-"))) < 0.051 for r in marks),
          f"2. the coloured figures give each change ({len(marks)} shown)")
    check(re.search(r"(▲ \+|▼ −)\d+\.\d since the season start|No change this season", club_sub_after) is not None,
          f"2. the club rating line: '{club_sub_after}'")
    page.screenshot(path=str(SHOTS / "c8c_02_club_after.png"))
    close_club(page)
    market_after = {pl["id"]: pl["overall"] for pl in api(page, "/api/players?sort=rating_desc&limit=40")}
    common = set(market_before) & set(market_after)
    check(any(market_before[i] != market_after[i] for i in common), "the market's ratings changed too")

    # ---------------------------------------------------------------- 3. the next season
    page.locator("button", has_text="Start next season").click()
    page.wait_for_load_state("networkidle")
    time.sleep(0.5)
    league_page(page)
    if page.locator("#start-btn:visible").count():
        page.click("#start-btn")
        league_page(page)
    view = api(page, "/api/league")
    divisions_after = {d["division"]: d["average"] for d in view["divisions"]}
    check(divisions_after != divisions_before, f"3. the divisions' bot averages moved: {divisions_before} -> {divisions_after}")
    bots = [m for m in view["members"] if m["is_bot"]]
    clubs = [api(page, f"/api/league/clubs/{m['id']}") for m in bots]
    named = ", ".join("%s %s" % (b["name"], b["rating"]) for b in bots[:3])
    check(bots and all(c["rating"] == b["rating"] for c, b in zip(clubs, bots)),
          f"3. the new league's bots are rated on the new values ({named} ...)")
    club_rows_new, club_sub_new = open_club(page, bots[0]["id"])
    check("No change this season" in club_sub_new, f"3. a new season starts the club at no change: '{club_sub_new}'")
    close_club(page)
    my_team(page)
    squad = api(page, "/api/squad")
    message = next((x["text"] for x in api(page, "/api/messages?group=news")["messages"]
                    if x["text"].startswith("New season:")), "")
    m = re.search(r"New season: your team rating is (\d+\.\d) \(was (\d+\.\d), ([+-]\d+\.\d|no change)\)\. "
                  r"You are in Division ([A-E])\.", message)
    check(bool(m) and float(m.group(1)) == squad["rating"]["value"] == float(page.inner_text("#sum-strength"))
          and float(m.group(2)) == float(start_rating),
          f"3. the team rating reflects the changes: '{m.group(0) if m else message[:100]}' (My Team {page.inner_text('#sum-strength')})")
    check(page.inner_text("#sum-change") == "No change this season", f"3. My Team: '{page.inner_text('#sum-change')}'")
    check(page.is_visible("#sum-division"), f"4. the division shows: '{page.inner_text('#sum-division')}'")

    # ---------------------------------------------------------------- 4. Simulate and Messages
    page.click("#simulate-btn")
    page.wait_for_url(re.compile(r".*/(live|match)\.html\?.*"), timeout=60000)
    check(bool(re.search(r"/(live|match)\.html\?", page.url)), f"4. Simulate opens {page.url[len(BASE):]}")
    page.goto(BASE + "/message.html")
    page.wait_for_selector("#ms-list li")
    texts = page.locator("#ms-list li").all_inner_texts()
    news = [x["text"] for x in api(page, "/api/messages?group=news")["messages"]]
    development = next((x for x in news if x.startswith("Season development")), "")
    check(len(texts) > 0 and development.endswith("the bot clubs and the market included."),
          f"4. Messages lists its entries ({len(texts)}), with '{development[:70]}...'")
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=120000)
    check(page.locator("#rc-rows tr").count() > 0, f"4. Recruitment lists {page.locator('#rc-rows tr').count()} rows")
    check(not errors, f"no page errors {errors[:3]}")

    phone = browser.new_context(viewport={"width": 360, "height": 800}, storage_state=ctx.storage_state())
    small = phone.new_page()
    small.goto(BASE + "/squad.html")
    small.wait_for_load_state("networkidle")
    widths = small.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    check(widths[0] <= widths[1], f"My Team at 360 px: no sideways scroll ({widths[0]} <= {widths[1]})")
    small.goto(BASE + "/league.html")
    small.wait_for_selector(".mg-club-open", timeout=30000)
    small.click(".mg-club-open >> nth=0")
    small.wait_for_function("document.querySelectorAll('#club-players tr').length > 0", timeout=30000)
    widths = small.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    box = small.evaluate("(() => { const r = document.querySelector('#club-dialog').getBoundingClientRect(); "
                         "return [r.left, r.right]; })()")
    check(widths[0] <= widths[1] and box[0] >= 0 and box[1] <= 360,
          f"the club dialog at 360 px fits ({box[0]:.0f}-{box[1]:.0f}, page {widths[0]} <= {widths[1]})")
    small.screenshot(path=str(SHOTS / "c8c_360_club.png"))
    browser.close()

print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
raise SystemExit(1 if fails else 0)
