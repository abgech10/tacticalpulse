"""v6-C7b browser checklist, steps 1-5 (step 6 is walk_c7.py, walk_c2.py and walk_recruitment_6b.py). The server must be
running with a recruitment score file (see README.txt).

    python -m tools.verification.walk_c7b http://127.0.0.1:5001 shots

1 shortlist: clicking a name (and Enter on it) opens the player card
2 shortlist: edit a note on the row, Save ("Note saved"), reload: it stays, and the card shows the same note
3 live match, first pause from 60' on: Change a player, a defender off and a defender on, Confirm: verdict and momentum
4 a defender for a midfielder: refused with a message (in the picker, and by the server); Cancel changes nothing
5 the report's decision list and Tactics impact show the change (live page and replay page)
Exit code 1 if a check fails.
"""
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:5001"
SHOTS = Path(sys.argv[2] if len(sys.argv) > 2 else "shots")
SHOTS.mkdir(parents=True, exist_ok=True)
NAME = "c7bwalk" + str(int(time.time()) % 100000)
fails = []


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
  await j('/api/lineup', 'PUT', {formation: '3-4-3', tactics: {defensive_line: 'high'}});   // a back three: 2 defenders on the bench
  await j('/api/league/join', 'POST', {});
  await j('/api/league/start', 'POST', {});
  const id = (await j('/api/league')).j.next_fixture.id;
  await j(`/api/fixtures/${id}/live/start`, 'POST', {});              // the live match, as the league page's Live button
  return id;
}"""

DECIDED = "document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden"


def pair_index(page, out_role, in_role):
    """Indexes in the picker's lists of an eligible starter of out_role and an available bench player of in_role."""
    return page.evaluate("""([o, i]) => { const ch = lv.state.pause.change;
        const a = ch.off.findIndex((p) => p.role === o), b = ch.on.findIndex((p) => p.available && p.role === i);
        return a < 0 || b < 0 ? null : {off: a, on: b, out: ch.off[a], inn: ch.on[b]}; }""", [out_role, in_role])


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1366, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
            if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text and "400" not in m.text else None)
    page.goto(BASE + "/login.html")
    fixture = page.evaluate(SETUP, NAME)

    # ---- 1. the shortlist name opens the card
    page.goto(BASE + "/recruitment.html")
    page.wait_for_function("document.querySelectorAll('#rc-rows tr').length > 0", timeout=120000)   # first open syncs
    page.click("#rc-rows .rc-name-btn")
    page.wait_for_selector("#rc-card[open]")
    player = page.inner_text("#rc-card-title")
    page.click('#rc-card button:has-text("Add to shortlist")')
    page.wait_for_function("document.querySelector('#rc-tab-short').textContent.includes('(1)')")
    page.click("#rc-card-close")
    page.click("#rc-tab-short")
    page.wait_for_selector("#rc-sl-rows tr")
    name_btn = page.locator("#rc-sl-rows .rc-name-btn").first
    name_btn.click()
    page.wait_for_selector("#rc-card[open]")
    check(page.inner_text("#rc-card-title") == player, f"1. clicking {player} on the shortlist opens his card")
    page.click("#rc-card-close")
    name_btn.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#rc-card[open]")
    check(page.inner_text("#rc-card-title") == player, "1. Enter on the focused name opens the same card")
    page.click("#rc-card-close")

    # ---- 2. the note on the row
    note = 'Scout again: "left foot" & <b>pace</b>'
    page.fill("#rc-sl-rows .rc-row-note textarea", note)
    page.click("#rc-sl-rows .rc-row-note button")
    page.wait_for_function("document.querySelector('.rc-row-note-status').textContent === 'Note saved'")
    check(True, "2. Save on the row shows 'Note saved'")
    page.locator("#rc-view-shortlist").screenshot(path=str(SHOTS / "c7b_02_row_note.png"))
    page.reload()
    page.wait_for_selector("#rc-sl-rows tr")
    kept = page.input_value("#rc-sl-rows .rc-row-note textarea")
    check(kept == note, f"2. after a reload the row still has the note: {kept!r}")
    page.click("#rc-sl-rows .rc-name-btn")
    page.wait_for_selector("#rc-card[open]")
    check(page.input_value("#rc-note") == note, "2. the card shows the same note")
    page.fill("#rc-note", "Changed on the card")
    page.click('#rc-card button:has-text("Save note")')
    page.wait_for_timeout(800)
    page.click("#rc-card-close")
    page.wait_for_timeout(300)
    check(page.input_value("#rc-sl-rows .rc-row-note textarea") == "Changed on the card",
          "2. a note saved on the card shows on the row")
    check(page.locator("#rc-sl-rows b").count() == 0, "2. the note is text, not markup")
    too_long = page.evaluate(f"async () => (await fetch('/api/recruitment/shortlist/' + rc.shortlist.items[0].player_id, "
                             "{method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({note: 'x'.repeat(201)})})).status")
    check(too_long == 400 and page.get_attribute("#rc-sl-rows .rc-row-note textarea", "maxlength") == "200",
          f"2. over 200 characters: the field stops at 200 and the server refuses ({too_long})")

    # ---- 3/4. live match: Change a player at the first pause from 60' on
    page.goto(BASE + f"/live.html?fixture={fixture}")
    page.wait_for_function(DECIDED, timeout=60000)
    while page.locator("#coach[open]").count() and page.evaluate("lv.state.pause.minute") < 60:
        page.locator(".lv-option", has_text="Keep as is").click()
        page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
        page.click("#coach-continue")
        page.wait_for_function(DECIDED, timeout=120000)
    if not page.locator("#coach[open]").count():
        check(False, "3. the match reached full time without a pause from 60' on")
    else:
        minute = page.evaluate("lv.state.pause.minute")
        used = page.evaluate("lv.state.pause.change.used")
        change_btn = page.locator("#coach-change")
        check(change_btn.is_enabled() and f"Substitutions used: {used} of 5" in change_btn.inner_text(),
              f"3. the {minute}' pause offers 'Change a player' ({used} of 5 used)")
        page.locator("#coach").screenshot(path=str(SHOTS / "c7b_03_pause_options.png"))
        # Cancel leaves the match unchanged
        change_btn.click()
        check(page.evaluate("document.activeElement.id") == "pick-off", "3. the picker opens with focus on 'Take off'")
        d = pair_index(page, "Defender", "Defender") or pair_index(page, "Midfielder", "Midfielder")
        page.select_option("#pick-off", str(d["off"]))
        page.select_option("#pick-on", str(d["on"]))
        page.click("#pick-cancel")
        state = page.evaluate("async (id) => (await (await fetch(`/api/fixtures/${id}/live`)).json())", fixture)
        check(page.locator("#coach-options").is_visible() and state["pause"]["minute"] == minute and
              len(state["decisions"]) == len(page.evaluate("lv.state.decisions")),
              "4. Cancel goes back to the options and changes nothing (same pause, no new decision)")
        # a defender for a midfielder (or, if the engine used the bench midfielder, for an attacker): refused
        change_btn.click()
        m = pair_index(page, "Defender", "Midfielder") or pair_index(page, "Defender", "Attacker")
        page.select_option("#pick-off", str(m["off"]))
        page.select_option("#pick-on", str(m["on"]))
        refusal = page.inner_text("#pick-error")
        check(page.locator("#pick-error").is_visible() and refusal.startswith("Same line only:") and page.is_disabled("#pick-confirm"),
              f"4. {m['out']['name']} (defender) for {m['inn']['name']} ({m['inn']['role'].lower()}) is refused: '{refusal}'")
        page.locator("#coach").screenshot(path=str(SHOTS / "c7b_04_refused.png"))
        server = page.evaluate("""async ([id, minute, out, inn]) => { const r = await fetch(`/api/fixtures/${id}/live/decide`,
            {method: 'POST', headers: {'Content-Type': 'application/json'},
             body: JSON.stringify({option_id: 'change', minute, change: {out, in: inn}})}); return [r.status, (await r.json()).error]; }""",
            [fixture, minute, m["out"]["name"], m["inn"]["name"]])
        check(server[0] == 400 and server[1] == refusal, f"4. the server refuses it with the same words ({server[0]})")
        # a defender for a defender: Confirm
        d = pair_index(page, "Defender", "Defender")
        line = "defender for a defender"
        if d is None:
            print("NOTE  no bench defender was free at this pause (the engine used him); a same-line pair instead")
            d, line = pair_index(page, "Midfielder", "Midfielder") or pair_index(page, "Attacker", "Attacker"), "same-line pair"
        page.select_option("#pick-off", str(d["off"]))
        page.select_option("#pick-on", str(d["on"]))
        preview = page.inner_text("#pick-preview")
        check(not page.locator("#pick-error").is_visible() and page.is_enabled("#pick-confirm")
              and f"{d['out']['rating']} -> {d['inn']['rating']} rating" in preview and "plays in" in preview,
              f"3. a {line}: the picker shows the rating change and the line: '{preview}'")
        page.locator("#coach").screenshot(path=str(SHOTS / "c7b_03_picker.png"))
        page.click("#pick-confirm")
        page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
        call, mom = page.inner_text("#coach-call"), page.inner_text("#lv-mom")
        check(call.split(".")[0] in ("Good call", "Fair call", "Poor call") and bool(mom.strip()),
              f"3. Confirm: verdict '{call[:70]}' | momentum line '{mom[:70]}'")
        page.locator("#coach").screenshot(path=str(SHOTS / "c7b_03_verdict.png"))
        label = f"Change: {d['inn']['name']} on for {d['out']['name']}"
        page.click("#coach-continue")
        page.wait_for_function(DECIDED, timeout=120000)
        check(label in page.inner_text("#lv-decisions"), f"3. after Continue, 'Your decisions' lists '{label}'")
        sub = [l for l in page.inner_text("#lv-feed").splitlines() if "Coach's change for" in l]
        check(bool(sub), f"3. the commentary shows the substitution: '{sub[0] if sub else ''}'")
        while page.locator("#coach[open]").count():
            page.locator(".lv-option", has_text="Keep as is").click()
            page.wait_for_selector("#coach-verdict:not([hidden])", timeout=120000)
            page.click("#coach-continue")
            page.wait_for_function(DECIDED, timeout=120000)
        # ---- 5. the report
        decisions, impact = page.inner_text("#lv-report-decisions"), page.inner_text("#lv-impact")
        check(label in decisions, "5. the live report's decision list shows the change")
        check(f"Coach's change, {minute}': {d['inn']['name']} on for {d['out']['name']}" in impact,
              f"5. the live report's Tactics impact shows it: '{next((l for l in impact.splitlines() if 'Coach' in l), '')[:120]}'")
        page.locator("#lv-report").screenshot(path=str(SHOTS / "c7b_05_report.png"))
        page.goto(BASE + f"/simulation.html?fixture={fixture}")
        page.wait_for_selector("#tactics-report:not([hidden])", timeout=30000)
        tr = page.inner_text("#tactics-report")
        check(label in tr and "Coach's change" in tr, "5. the replay page's Tactics impact and Live decisions show it too")
        page.locator("#tactics-report").screenshot(path=str(SHOTS / "c7b_05_replay.png"))
        # the greyed-out state (five substitutions used): drawn from a pause the server marks unavailable
        page.goto(BASE + "/live.html?fixture=" + str(fixture))
        page.wait_for_selector("#lv-report:not([hidden])")
        page.evaluate("""() => { const pause = {minute: 80, situation: 'Check', options: [{id: 'keep', label: 'Keep as is', detail: '', preview: ''}],
            change: {available: false, reason: 'All 5 substitutions are used.', used: 5, limit: 5, off: [], on: []}};
            lv.state = {...lv.state, pause}; openDialog(pause); }""")
        greyed = page.locator("#coach-change")
        check(greyed.is_disabled() and "All 5 substitutions are used." in greyed.inner_text(),
              "3. with five substitutions used the option is greyed out with the reason")
        page.locator("#coach").screenshot(path=str(SHOTS / "c7b_03_greyed.png"))
    check(not errors, f"no page errors {errors[:3]}")
    browser.close()

print(f"\n{len(fails)} failed" if fails else "\nall checks passed")
sys.exit(1 if fails else 0)
