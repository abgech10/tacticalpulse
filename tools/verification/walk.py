import glob, json, re, sys
from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:5000'
log = []
def note(msg): print(msg); log.append(msg)

SETUP = """
async () => {
  const j = (u, m='GET', b) => fetch(u, {method:m, headers:{'Content-Type':'application/json'}, body: b?JSON.stringify(b):undefined}).then(async r => ({s:r.status, j: await r.json().catch(()=>null)}));
  const name = 'walk' + Math.floor(Math.random()*1e6);
  let r = await j('/api/auth/register','POST',{username:name,password:'secret1',club_name:name+' FC'});
  if (r.s !== 200 && r.s !== 201) return {err:'register', r};
  const rules = {Goalkeeper:2, Defender:5, Midfielder:5, Attacker:4};
  const roles = await j('/api/squad');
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
  const lg = (await j('/api/league')).j;
  return {name, join: jo.s, start: st.s, fixture: lg.next_fixture && lg.next_fixture.id};
}
"""

with sync_playwright() as p:
    exe = (sorted(glob.glob('/opt/pw-browsers/chromium-*/chrome-linux*/chrome')) or [None])[-1]   # whichever build is installed
    b = p.chromium.launch(executable_path=exe, args=['--no-sandbox'])
    ctx = b.new_context(viewport={'width': 1280, 'height': 900})
    page = ctx.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
    page.on('console', lambda m: errors.append(f'console.{m.type}: {m.text}') if m.type == 'error' and 'fonts.g' not in m.text and 'ERR_' not in m.text else None)
    page.goto(BASE + '/login.html', wait_until='domcontentloaded')
    res = page.evaluate(SETUP)
    note(f'setup: {res}')
    fx = res['fixture']
    page.goto(BASE + '/league.html', wait_until='domcontentloaded'); page.wait_for_timeout(1500)
    page.screenshot(path='shots/01_league.png', full_page=True)
    btns = page.get_by_text('Coach live')
    note(f'Coach live button visible: {btns.count()}  Play instantly: {page.get_by_text("Play instantly").count()}')
    btns.first.click()
    page.wait_for_url(re.compile('live.html'))
    page.wait_for_selector('#coach[open]', timeout=60000)
    page.screenshot(path='shots/02_first_pause.png')
    pauses = []
    n = 0
    while page.locator('#coach[open]').count():
        n += 1
        minute = page.locator('#lv-min').inner_text()
        situation = page.locator('#coach-situation').inner_text()
        opts = page.locator('.lv-option')
        labels = [opts.nth(i).inner_text().replace('\n', ' | ') for i in range(opts.count())]
        note(f'PAUSE {n} at {minute}\' | {situation} | options={len(labels)}')
        for l in labels: note('   - ' + l)
        # refresh mid-pause must resume the same pause
        if n == 1:
            page.reload(wait_until='domcontentloaded')
            page.wait_for_selector('#coach[open]', timeout=60000)
            note(f'  after refresh: minute={page.locator("#lv-min").inner_text()} situation same={page.locator("#coach-situation").inner_text()==situation} options={page.locator(".lv-option").count()}')
            page.screenshot(path='shots/03_after_refresh.png')
        pick = opts.count() - 1 if n % 2 else 0
        opts.nth(pick).click()
        page.wait_for_selector('#coach-verdict:not([hidden])', timeout=120000)
        note(f'  verdict: {page.locator("#coach-call").inner_text()} | {page.locator("#coach-reason").inner_text()} | momentum line: {page.locator("#lv-mom").inner_text()}')
        page.screenshot(path=f'shots/04_verdict_{n}.png')
        page.click('#coach-continue')
        # the page plays the next minutes out first: wait for the next pause or the final report
        page.wait_for_function("document.querySelector('#coach').open || !document.querySelector('#lv-report').hidden", timeout=180000)
        if n > 6: note('too many pauses?'); break
    page.wait_for_selector('#lv-report:not([hidden])', timeout=60000)
    page.screenshot(path='shots/05_report.png', full_page=True)
    note('FINAL: ' + page.locator('#lv-final').inner_text())
    note('REPORT DECISIONS: ' + ' || '.join(page.locator('#lv-report-decisions li').all_inner_texts()))
    note('IMPACT: ' + ' || '.join(page.locator('#lv-impact li').all_inner_texts()))
    # replay page and league standings
    page.click('#lv-replay'); page.wait_for_load_state('domcontentloaded'); page.wait_for_timeout(2500)
    page.screenshot(path='shots/06_replay.png', full_page=True)
    page.goto(BASE + '/league.html', wait_until='domcontentloaded'); page.wait_for_timeout(1500)
    page.screenshot(path='shots/07_league_after.png', full_page=True)
    # a finished live match: reopening the live page should show the report, not a pause
    page.goto(f'{BASE}/live.html?fixture={fx}', wait_until='domcontentloaded'); page.wait_for_timeout(2500)
    note(f'reopen finished live page: report visible={page.locator("#lv-report").is_visible()} dialog open={page.locator("#coach[open]").count()}')
    note('JS errors: ' + json.dumps(errors))
    b.close()
