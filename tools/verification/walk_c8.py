"""v6-C8 browser checklist 1-6, against the two services (Docker Compose, or two processes). The recruitment service
needs scores first (README v6-C8: python -m recruitment.sync_cli --from-file <csv>).

    python -m tools.verification.walk_c8 http://127.0.0.1:5000 shots --stop "docker compose stop recruitment" \\
                                                                  --start "docker compose start recruitment"

1 both services answer: /healthz, and /api/meta shows the web app's and the recruitment service's builds
2 log in (a new manager): the home page (My Team)
3 Recruitment: the list, the scatter plot, the card, the shortlist and the note; the footer shows the service's build
4 sign a player from the card: the squad changes
5 the --stop command (recruitment stopped): My Team, League and Messages work, Recruitment shows "Recruitment is
  temporarily unavailable" and no saved shortlist; the --start command: Recruitment recovers (shortlist and note back)
6 the Tactics pitch, a live match (kick-off, a pause decision, the report) and Messages still work
Exit code 1 if a check fails.
"""
import argparse
import subprocess
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://127.0.0.1:5000")
ap.add_argument("shots", nargs="?", default="shots")
ap.add_argument("--stop", required=True, help="shell command that stops the recruitment service")
ap.add_argument("--start", required=True, help="shell command that starts it again")
args = ap.parse_args()
BASE = args.base.rstrip("/")
SHOTS = Path(args.shots)
SHOTS.mkdir(parents=True, exist_ok=True)
STAMP = str(int(time.time()) % 100000)
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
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
DECIDED = "document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden"


def api(page, url, method="GET", body=None):
    return page.evaluate("async ([u, m, b]) => { " + J + " return await j(u, m, b); }", [url, method, body])


def shell(cmd):
    out = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=180)
    return out.returncode, (out.stdout + out.stderr).strip()


def health(url):
    try:
        return NO_PROXY.open(url, timeout=3).status == 200
    except OSError:
        return False


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors = []
    ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
            if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text and "status of" not in m.text else None)

    # ---------------------------------------------------------------- 1. both services
    check(health(BASE + "/healthz"), "1. the web app answers /healthz")
    meta = page.goto(BASE + "/api/meta") and page.evaluate("JSON.parse(document.body.innerText)")
    check(meta["build"] == "v6-C8" and meta["recruitment"] == {"available": True, "build": "v6-C8", "configured": True},
          f"1. /api/meta: web app {meta['build']}, recruitment service {meta['recruitment']}")

    # ---------------------------------------------------------------- 2. log in: the home page
    name = "walk8" + STAMP
    page.goto(BASE + "/login.html#register")
    page.fill("#reg-username", name)
    page.fill("#reg-club", f"{name} FC")
    page.fill("#reg-password", "secret1")
    page.click("#register-form button")
    page.wait_for_url("**/squad.html", timeout=30000)
    page.goto(BASE + "/")
    check(page.url.endswith("/squad.html"), f"2. signed in, Home is My Team ({page.url[len(BASE):]})")
    check("Build v6-C8" in page.inner_text("footer"), "2. the footer shows Build v6-C8")

    # ---------------------------------------------------------------- 3. Recruitment
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=120000)
    rows = page.locator("#rc-rows tr").count()
    check(rows > 0, f"3. the list shows {rows} rows ({page.inner_text('#rc-summary')[:70]})")
    page.wait_for_selector("#rc-plot-card:not([hidden])", timeout=30000)
    marks = page.locator("#rc-plot path").count()
    check(marks > 10, f"3. the scatter plot draws {marks} marks")
    page.wait_for_function("document.querySelector('#rc-service-build').textContent.includes('v6-C8')", timeout=30000)
    check(page.inner_text("#rc-service-build") == "Recruitment service build v6-C8",
          f"3. the footer shows the recruitment service's build: '{page.inner_text('#rc-service-build')}'")
    page.screenshot(path=str(SHOTS / "c8_03_list.png"), full_page=False)
    page.locator("#rc-rows .rc-name-btn").first.click()
    page.wait_for_selector("#rc-card[open]")
    player = page.inner_text("#rc-card-title")
    check(page.locator("#rc-fit").count() == 1, f"3. the card opens for {player} with its squad fit: '{page.inner_text('#rc-fit')[:60]}'")
    page.fill("#rc-note", "first look")
    page.click("#rc-add")
    page.wait_for_function("document.querySelector('#rc-tab-short').textContent.includes('(1)')", timeout=30000)
    check(True, f"3. {player} added to the shortlist with a note")
    page.locator("#rc-card").screenshot(path=str(SHOTS / "c8_03_card.png"))
    page.click("#rc-card-close")
    page.click("#rc-tab-short")
    page.wait_for_selector("#rc-sl-rows tr")
    page.fill("#rc-sl-rows .rc-row-note textarea", "watch again on Saturday")
    page.click("#rc-sl-rows .rc-row-note button")
    page.wait_for_function("document.querySelector('.rc-row-note-status').textContent === 'Note saved'", timeout=30000)
    page.reload()
    page.wait_for_selector("#rc-sl-rows tr", timeout=30000)
    check(page.input_value("#rc-sl-rows .rc-row-note textarea") == "watch again on Saturday",
          "3. the shortlist note is saved on the row and kept after a reload")
    page.screenshot(path=str(SHOTS / "c8_03_shortlist.png"), full_page=False)

    # ---------------------------------------------------------------- 4. sign from the card
    page.click("#rc-tab-players")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 1")
    page.locator("#rc-rows .rc-name-btn").nth(1).click()
    page.wait_for_selector("#rc-card[open]")
    signed = page.inner_text("#rc-card-title")
    before = len(api(page, "/api/squad")["j"]["players"])
    check(page.is_enabled("#rc-sign"), f"4. Sign is enabled for {signed} (the squad allows it)")
    page.click("#rc-sign")
    page.wait_for_function("document.querySelector('#rc-fit') && document.querySelector('#rc-fit').textContent.includes('already in your squad')",
                           timeout=30000)
    squad = api(page, "/api/squad")["j"]["players"]
    check(len(squad) == before + 1 and any(pl["name"] == signed for pl in squad),
          f"4. signed {signed}: the squad went from {before} to {len(squad)} players")
    page.locator("#rc-card").screenshot(path=str(SHOTS / "c8_04_signed.png"))
    page.click("#rc-card-close")

    # ---------------------------------------------------------------- 5. recruitment stopped, then started again
    code, out = shell(args.stop)
    check(code == 0, f"5. stopped the recruitment service ({args.stop}): {out[-80:]}")
    for path, sel in (("/squad.html", "#sum-division"), ("/league.html", "main"), ("/message.html", "#ms-list")):
        r = page.goto(BASE + path)
        page.wait_for_selector(sel, state="attached", timeout=30000)
        check(r.status == 200, f"5. {path} works while Recruitment is down")
    check(len(api(page, "/api/squad")["j"]["players"]) == before + 1, "5. My Team's squad is there")
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("!document.querySelector('#rc-banner').hidden && document.querySelector('#rc-banner').textContent.includes('temporarily unavailable')",
                           timeout=60000)
    check("Recruitment is temporarily unavailable." in page.inner_text("#rc-banner"),
          f"5. Recruitment shows: '{page.inner_text('#rc-banner')[:80]}'")
    check(page.locator("#rc-sl-rows tr").count() == 0 and not page.is_visible("#rc-view-shortlist")
          and not page.is_visible("#rc-view-players") and not page.is_visible(".rc-tabs"),
          "5. no list and no saved shortlist on the page")
    check(page.inner_text("#rc-service-build") == "Recruitment service: unavailable",
          f"5. the footer says: '{page.inner_text('#rc-service-build')}'")
    page.screenshot(path=str(SHOTS / "c8_05_unavailable.png"), full_page=False)
    code, out = shell(args.start)
    check(code == 0, f"5. started it again ({args.start}): {out[-80:]}")
    for _ in range(90):
        if api(page, "/api/recruitment/meta")["s"] == 200:
            break
        time.sleep(1)
    page.click("#rc-banner button:has-text('Try again')")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=60000)
    page.wait_for_function("document.querySelector('#rc-tab-short').textContent.includes('(1)')", timeout=30000)
    page.click("#rc-tab-short")
    page.wait_for_selector("#rc-sl-rows tr")
    check(page.input_value("#rc-sl-rows .rc-row-note textarea") == "watch again on Saturday"
          and page.inner_text("#rc-service-build") == "Recruitment service build v6-C8",
          "5. after 'Try again' Recruitment is back: the list, the shortlist with its note, the footer build")
    page.screenshot(path=str(SHOTS / "c8_05_recovered.png"), full_page=False)

    # ---------------------------------------------------------------- 6. tactics, live match, messages
    check(page.evaluate("async () => { " + BUY + " }"), "6. squad completed through the market")
    page.goto(BASE + "/squad.html")
    page.wait_for_load_state("networkidle")               # the page has drawn the squad (a click before that is lost)
    page.wait_for_function("document.querySelector('#lineup-state').textContent.length > 0")
    page.click("#lineup-save")
    page.wait_for_function("document.querySelector('#lineup-state').textContent.startsWith('Saved')", timeout=30000)
    page.wait_for_function("!document.querySelector('#simulate-btn').disabled", timeout=30000)
    page.goto(BASE + "/league.html")
    page.click("#join-btn")
    page.wait_for_selector("#start-btn:visible", timeout=30000)
    page.click("#start-btn")
    page.wait_for_selector("#pitch circle, #pitch g", timeout=60000)
    check(page.locator("#pitch").is_visible() and page.locator("#lu-players input").count() == 16,
          "6. Tactics: the pitch and the lineup picker load (16 players)")
    page.locator("#pitch").screenshot(path=str(SHOTS / "c8_06_pitch.png"))
    page.goto(BASE + "/")
    page.wait_for_url("**/live.html?fixture=*", timeout=30000)
    page.wait_for_selector("#lv-kickoff:not([hidden])", timeout=30000)
    page.click("#lv-kickoff-live")
    page.wait_for_function(DECIDED, timeout=120000)
    decisions = 0
    while page.locator("#coach[open]").count():
        page.locator(".lv-option", has_text="Keep as is").click()
        page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
        page.click("#coach-continue")
        decisions += 1
        page.wait_for_function(DECIDED, timeout=120000)
    page.wait_for_selector("#lv-report:not([hidden])", timeout=120000)
    check(decisions > 0 and page.is_visible("#lv-report"),
          f"6. live match: kicked off, {decisions} pause decision(s), the report: '{page.inner_text('#lv-report')[:60]}'")
    page.locator("#lv-report").screenshot(path=str(SHOTS / "c8_06_live_report.png"))
    page.goto(BASE + "/message.html")
    page.wait_for_selector("#ms-list li", timeout=30000)
    check(page.locator("#ms-list li").count() > 0, f"6. Messages lists {page.locator('#ms-list li').count()} message(s)")
    page.screenshot(path=str(SHOTS / "c8_06_messages.png"), full_page=False)
    check(not errors, f"no page errors {errors[:3]}")
    browser.close()

print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
raise SystemExit(1 if fails else 0)
