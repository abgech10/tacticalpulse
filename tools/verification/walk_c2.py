"""v6-C2 browser checklist, steps 1-7 (step 8 is walk_recruitment_6b.py). The server must be running.

    python -m tools.verification.walk_c2 http://127.0.0.1:5000 shots

1 the saved XI shows and each slot shows its role   2 a collision warning on the card
3 drag defender onto defender -> "Not saved yet" -> Save -> reload keeps the order
4 drag midfielder onto defender -> refused, back to the last saved state
5 keyboard only: Tab, Enter, Tab, Enter swaps       6 Reset to auto restores the automatic XI
7 live match: the pause shows the momentum message, the report names the interaction
Also: tap-to-swap on a phone-sized touch screen, no sideways scrolling there. Exit code 1 if a check fails.
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5000"
SHOTS = Path(sys.argv[2] if len(sys.argv) > 2 else "shots")
SHOTS.mkdir(parents=True, exist_ok=True)
fails = []


def check(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg)
    if not ok:
        fails.append(msg)


SETUP = """
async () => {
  const j = (u, m='GET', b) => fetch(u, {method:m, headers:{'Content-Type':'application/json'}, body: b?JSON.stringify(b):undefined}).then(async r => ({s:r.status, j: await r.json().catch(()=>null)}));
  const name = 'c2walk' + Math.floor(Math.random()*1e6);
  let r = await j('/api/auth/register','POST',{username:name,password:'secret1',club_name:name+' FC'});
  if (r.s !== 200 && r.s !== 201) return {err:'register', r};
  const rules = {Goalkeeper:2, Defender:5, Midfielder:5, Attacker:4};
  for (const [role,n] of Object.entries(rules)) {
    let have=0, off=0;
    while (have<n && off<400) {
      const ps = (await j(`/api/players?role=${role}&sort=value&limit=40&offset=${off}`)).j;
      for (const p of ps) { if (have<n) { const b = await j('/api/squad/buy','POST',{player_id:p.id}); if (b.s===200) have++; } }
      off += 40;
    }
  }
  const jo = await j('/api/league/join','POST',{});
  const st = await j('/api/league/start','POST',{});
  return {name, join: jo.s, start: st.s};
}
"""

SLOTS = """() => [...document.querySelectorAll('#tc-players .tc-player')].map(g => ({
  label: g.getAttribute('aria-label'), index: Number(g.dataset.index), id: g.dataset.playerId,
  job: g.querySelector('.job').textContent, letter: g.querySelector('.letter').textContent,
  transform: g.style.transform}))"""


def slots(page):
    return page.evaluate(SLOTS)


def name_at(page, spot):
    """Player name in a spot, from its accessible label ("Left back, Smith, ...")."""
    label = next(s["label"] for s in slots(page) if s["label"].startswith(spot + ","))
    return label.split(", ")[1]


def dot(page, spot):
    box = page.locator(f'#tc-players .tc-player[aria-label^="{spot},"] .dot').bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def drag(page, spot_from, spot_to):
    (x1, y1), (x2, y2) = dot(page, spot_from), dot(page, spot_to)
    page.mouse.move(x1, y1)
    page.mouse.down()
    page.mouse.move(x1 + 4, y1 + 4, steps=2)
    page.mouse.move(x2, y2, steps=12)
    page.mouse.up()


def api(page, url, method="GET", body=None):
    return page.evaluate("""async ([u, m, b]) => { const r = await fetch(u, {method: m,
        headers: {'Content-Type': 'application/json'}, body: b ? JSON.stringify(b) : undefined});
        return {s: r.status, j: await r.json().catch(() => null)}; }""", [url, method, body])


def unsaved(page):
    return page.evaluate("!document.getElementById('tc-unsaved').hidden")


def wait_pitch(page):
    page.wait_for_function("document.querySelectorAll('#tc-players .tc-player').length === 11", timeout=30000)
    page.wait_for_timeout(900)                                      # players run to their spots (0.6 s)


with sync_playwright() as p:
    browser = p.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
            if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text else None)
    page.goto(BASE + "/login.html", wait_until="domcontentloaded")
    setup = page.evaluate(SETUP)
    print("setup:", setup)
    page.goto(BASE + "/league.html", wait_until="domcontentloaded")
    wait_pitch(page)

    # ---- 2. collision warning on the card (choose the roles in the card, then save)
    page.select_option("#tc-fbl", "overlapping")
    page.select_option("#tc-wlw", "wide")
    page.wait_for_selector("#tc-warnings .tc-warn", timeout=10000)
    warn = page.locator("#tc-warnings .tc-warn").inner_text()
    check("Roles collide" in warn and "share the left lane" in warn, f"2. warning on the card: {warn!r}")
    page.select_option("#tc-dmp", "retain")
    page.select_option("#tc-cbd", "build_up")
    page.wait_for_selector("#tc-warnings .tc-combo", timeout=10000)
    print("      combination shown too:", page.locator("#tc-warnings .tc-combo").inner_text())
    page.locator("#tc-warnings").screenshot(path=str(SHOTS / "c2_02_warning.png"))
    page.click("#tc-save")
    page.wait_for_timeout(800)

    # ---- 1. the saved XI shows, each slot shows its role
    page.reload(wait_until="domcontentloaded")
    wait_pitch(page)
    lineup = api(page, "/api/lineup")["j"]
    s1 = slots(page)
    shown = {s["label"].split(", ")[1] for s in s1}
    saved_names = {pl["name"] for pl in lineup["players"] if pl["id"] in lineup["starter_ids"]}
    check(shown == saved_names and len(s1) == 11, "1. the 11 saved starters are on the pitch")
    for s in sorted(s1, key=lambda s: s["index"]):
        print(f"      {s['label']}  | tag: {s['job'] or '-'} | dot: {s['letter']}")
    check(all(s["job"] or s["letter"] for s in s1), "1. every slot shows its role (a role tag, or its position in the dot)")
    check(next(s for s in s1 if s["label"].startswith("Left back,"))["job"] == "Overlap"
          and next(s for s in s1 if s["label"].startswith("Left winger,"))["job"] == "Wide",
          "1. the saved roles show on their slots (LB Overlap, LW Wide)")
    check(page.locator("#tc-warnings .tc-warn").count() == 1, "2. the warning is still there after a reload")
    page.locator(".tc-pitch-wrap").screenshot(path=str(SHOTS / "c2_01_saved_xi.png"))

    # ---- 3. drag defender onto defender -> Not saved yet -> Save -> reload keeps the order
    lb, lcb = name_at(page, "Left back"), name_at(page, "Left centre-back")
    check(not unsaved(page), "3. before the drag: no 'Not saved yet'")
    drag(page, "Left back", "Left centre-back")
    page.wait_for_function("!document.getElementById('tc-unsaved').hidden", timeout=10000)
    page.wait_for_timeout(900)
    check((name_at(page, "Left back"), name_at(page, "Left centre-back")) == (lcb, lb),
          f"3. drag swapped {lb} and {lcb}; 'Not saved yet' shows")
    page.locator(".tc-pitch-wrap").screenshot(path=str(SHOTS / "c2_03_unsaved.png"))
    page.click("#tc-save-xi")
    page.wait_for_function("document.getElementById('tc-unsaved').hidden", timeout=10000)
    page.reload(wait_until="domcontentloaded")
    wait_pitch(page)
    lu = api(page, "/api/lineup")["j"]
    check((name_at(page, "Left back"), name_at(page, "Left centre-back")) == (lcb, lb) and lu["slot_order"] is True,
          f"3. after Save and a reload the order is kept (starter_ids in slot order, slot_order={lu['slot_order']})")
    saved_order = lu["starter_ids"]

    # ---- 4. drag midfielder onto defender -> refused, back to the last saved state
    lcm_before = next(s for s in slots(page) if s["label"].startswith("Left central midfielder,"))
    drag(page, "Left central midfielder", "Left back")
    page.wait_for_timeout(1000)
    caption = page.locator("#pitch-caption").inner_text()
    toast = page.locator("#toast").inner_text() if page.locator("#toast").count() else ""
    lcm_after = next(s for s in slots(page) if s["id"] == lcm_before["id"])
    order_now = page.evaluate("TacticsUI.order")
    check("can't take a defender's spot" in caption and "can't take a defender's spot" in toast,
          f"4. refused with a short message: {caption!r}")
    check(lcm_after["transform"] == lcm_before["transform"] and lcm_after["label"].startswith("Left central midfielder,"),
          "4. the midfielder snapped back to his spot")
    check(order_now == saved_order and not unsaved(page), "4. the pitch is the last saved state ('Not saved yet' hidden)")
    page.locator(".tc-pitch-wrap").screenshot(path=str(SHOTS / "c2_04_refused.png"))

    # ---- 5. keyboard only: Tab, Enter, Tab, Enter
    page.evaluate("document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0)")
    tabs = 0
    while tabs < 200:
        page.keyboard.press("Tab")
        tabs += 1
        if (page.evaluate("document.activeElement && document.activeElement.getAttribute('aria-label') || ''")
                .startswith("Left back,")):
            break
    first = page.evaluate("document.activeElement.getAttribute('aria-label')")
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    second = page.evaluate("document.activeElement.getAttribute('aria-label')")
    page.keyboard.press("Enter")
    page.wait_for_function("!document.getElementById('tc-unsaved').hidden", timeout=10000)
    page.wait_for_timeout(900)
    focus_after = page.evaluate("document.activeElement.getAttribute('aria-label') || document.activeElement.tagName")
    check(first.split(", ")[1] == name_at(page, "Left centre-back") and second.split(", ")[1] == name_at(page, "Left back"),
          f"5. keyboard swap after {tabs} Tabs: {first.split(', ')[:2]} <-> {second.split(', ')[:2]}")
    print(f"      focus stays on the moved player: {focus_after.split(', ')[:2]}")
    page.keyboard.press("Tab")
    print("      next Tab goes to:", page.evaluate("document.activeElement.getAttribute('aria-label') || ''").split(", ")[:2])

    # ---- 6. a bench player in (tap, tap), then Reset to auto restores the automatic XI
    bench_def = page.locator('#tc-bench [aria-label$=", defender"]').first
    bench_name = bench_def.get_attribute("aria-label").split(", ")[1]
    bench_def.click()
    x, y = dot(page, "Right back")
    page.mouse.click(x, y)
    page.wait_for_timeout(1200)
    check(name_at(page, "Right back") == bench_name, f"6. tap-tap brought {bench_name} in from the bench at right back")
    ticked = page.evaluate("""(n) => [...document.querySelectorAll('#lu-players label')].some(l =>
        l.textContent.startsWith(n + ' (') && l.querySelector('input').checked)""", bench_name)
    check(ticked, "6. the lineup card ticks him too")
    auto = api(page, "/api/tactics/preview", "POST", {"formation": "4-3-3", "tactics": {}, "starter_ids": None})["j"]
    auto_order = [s["player_id"] for s in sorted(auto["slots"], key=lambda s: s["index"])]
    page.click("#tc-reset")
    page.wait_for_timeout(1500)
    order_reset = page.evaluate("TacticsUI.order")
    check(order_reset == auto_order, "6. Reset to auto shows the automatic XI in the automatic spots")
    check(bench_name not in {s["label"].split(", ")[1] for s in slots(page)}, f"6. {bench_name} is back on the bench")
    check(unsaved(page), "6. Reset is not saved until Save ('Not saved yet')")
    page.click("#tc-save-xi")
    page.wait_for_function("document.getElementById('tc-unsaved').hidden", timeout=10000)
    page.reload(wait_until="domcontentloaded")
    wait_pitch(page)
    check(page.evaluate("TacticsUI.order") == auto_order, "6. saved: the automatic XI after a reload")
    page.screenshot(path=str(SHOTS / "c2_06_after_reset.png"), full_page=True)

    # ---- phone: tap one defender, then another; no sideways scrolling
    phone = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True,
                                has_touch=True, storage_state=ctx.storage_state())
    ph = phone.new_page()
    ph.goto(BASE + "/league.html", wait_until="domcontentloaded")
    wait_pitch(ph)
    check(ph.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "phone: no sideways scrolling")
    a, b = name_at(ph, "Left centre-back"), name_at(ph, "Right centre-back")
    ph.tap(f'#tc-players .tc-player[aria-label^="Left centre-back,"] .dot')
    ph.tap(f'#tc-players .tc-player[aria-label^="Right centre-back,"] .dot')
    ph.wait_for_timeout(1200)
    check((name_at(ph, "Left centre-back"), name_at(ph, "Right centre-back")) == (b, a) and unsaved(ph),
          "phone: tap, tap swaps two centre-backs; 'Not saved yet'")
    ph.locator(".tc-pitch-wrap").screenshot(path=str(SHOTS / "c2_phone_pitch.png"))
    phone.close()

    # ---- 7. live match: momentum message at the pause, tactics impact names the interaction
    page.goto(BASE + "/league.html", wait_until="domcontentloaded")
    wait_pitch(page)
    page.get_by_text("Coach live").first.click()
    page.wait_for_url("**/live.html*")
    pauses = 0
    while True:
        page.wait_for_function("document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden",
                               timeout=240000)
        if not page.locator("#coach[open]").count():
            break
        pauses += 1
        minute = page.locator("#lv-min").inner_text()
        page.locator(".lv-option", has_text="Keep as is").click()
        page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
        call = page.locator("#coach-call").inner_text()
        mom = page.locator("#lv-mom").inner_text()
        print(f"      pause {pauses} at {minute}: {call}  | momentum line: {mom}")
        if pauses == 1:
            check(any(w in call for w in ("confidence", "momentum", "respond", "Heads drop")),
                  f"7. the first pause ({minute}) shows the momentum message")
            page.locator("#coach").screenshot(path=str(SHOTS / "c2_07_pause.png"))
        page.click("#coach-continue")
        page.wait_for_timeout(500)
    page.wait_for_selector("#lv-report:not([hidden])", timeout=60000)
    impact = page.locator("#lv-impact li").all_inner_texts()
    for line in impact:
        print("      impact:", line)
    check(any(l.startswith("Role clash: Overlapping left-back and a wide left winger") for l in impact),
          "7. the report's Tactics impact names the interaction")
    page.locator("#lv-report").screenshot(path=str(SHOTS / "c2_07_report.png"))

    check(not errors, f"no page errors ({errors[:3]})")
    browser.close()

print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
sys.exit(1 if fails else 0)
