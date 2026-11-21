"""
UI audit (v6-C7, pages updated for v6-C7d): text contrast (WCAG AA), horizontal scrolling at phone width, and visible keyboard focus, on every
page with real data. The server must be running; start it with a recruitment score file so Recruitment has data:

    RECRUITMENT_SOURCE_FILE=<csv> python -m tools.verification.serve <db> 5001 &
    python -m tools.verification.ui_audit http://127.0.0.1:5001 <out folder> [--phone 360]

It registers a new manager, builds a squad, starts a league, plays three matchdays, leaves a live match paused, then
visits each page. Writes <out>/ui_audit.json and screenshots, and prints a summary. Contrast: 4.5:1 for body text,
3:1 for large text (24px, or 18.66px bold); text over a gradient is checked against every colour stop (worst case);
text over a picture is listed as "not measured". Decorative (aria-hidden), disabled and screen-reader-only text is
skipped, as WCAG allows.
"""
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
OUT = Path(sys.argv[2]).resolve()
PHONE = int(sys.argv[sys.argv.index("--phone") + 1]) if "--phone" in sys.argv else 360
OUT.mkdir(parents=True, exist_ok=True)
RUN = str(int(time.time()) % 100000)

SETUP = """async (name) => {
  const j = async (u, m = 'GET', b) => { const r = await fetch(u, {method: m, headers: {'Content-Type': 'application/json'},
    body: b ? JSON.stringify(b) : undefined}); let body = null; try { body = await r.json(); } catch (_) {} return {s: r.status, j: body}; };
  let r = await j('/api/auth/register', 'POST', {username: name, password: 'secret1', club_name: name + ' FC'});
  if (r.s !== 200 && r.s !== 201) return {error: 'register ' + r.s};
  const rules = {Goalkeeper: 2, Defender: 5, Midfielder: 5, Attacker: 4};
  for (const [role, n] of Object.entries(rules)) { let have = 0, off = 0;
    while (have < n && off < 600) { const list = (await j(`/api/players?role=${role}&sort=value&limit=40&offset=${off}`)).j;
      for (const p of list) { if (have < n && (await j('/api/squad/buy', 'POST', {player_id: p.id})).s === 200) have++; } off += 40; } }
  await j('/api/lineup', 'PUT', {formation: '4-3-3', tactics: {fullback_left: 'overlapping', winger_left_width: 'wide'}});
  await j('/api/league/join', 'POST', {});
  await j('/api/league/start', 'POST', {});
  const played = [];
  for (let i = 0; i < 3; i++) { const nf = (await j('/api/league')).j.next_fixture; if (!nf) break;
    const res = await j(`/api/fixtures/${nf.id}/play`, 'POST', {}); played.push(nf.id); }
  const nf = (await j('/api/league')).j.next_fixture;
  let live = null;
  if (nf) { const s = await j(`/api/fixtures/${nf.id}/live/start`, 'POST', {}); live = s.s === 200 ? nf.id : null; }
  await j('/api/account/email', 'PUT', {address: name + '@example.com', season_over: true, placed: false, live_pause: false});
  return {played, live};
}"""

CONTRAST = r"""() => {
  const parse = (c) => { const m = /rgba?\(([^)]+)\)/.exec(c || ''); if (!m) return null;
    const p = m[1].split(/[\s,\/]+/).filter(Boolean).map(Number); return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1}; };
  const colours = (img) => (img.match(/rgba?\([^)]+\)/g) || []).map(parse);
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const over = (t, b) => ({r: t.r * t.a + b.r * (1 - t.a), g: t.g * t.a + b.g * (1 - t.a), b: t.b * t.a + b.b * (1 - t.a), a: 1});
  const hex = (c) => '#' + [c.r, c.g, c.b].map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
  const sel = (el) => { let s = el.tagName.toLowerCase(); if (el.id) s += '#' + el.id;
    const cls = (el.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean); if (cls.length) s += '.' + cls.join('.'); return s; };
  const path = (el) => { const parts = []; let n = el; for (let i = 0; n && n.nodeType === 1 && i < 3; i++, n = n.parentElement) parts.unshift(sel(n)); return parts.join(' > '); };
  function backdrop(el) {        // colour(s) behind el: a list (one per gradient stop), or null over a picture
    let layers = [], node = el;
    while (node && node.nodeType === 1) {
      const cs = getComputedStyle(node);
      if (cs.backgroundImage && cs.backgroundImage !== 'none') {
        if (/url\(/.test(cs.backgroundImage)) return {picture: sel(node)};
        layers.push({stops: colours(cs.backgroundImage)});
      }
      const c = parse(cs.backgroundColor);
      if (c && c.a > 0) { layers.push({colour: c}); if (c.a >= 1) break; }
      node = node.parentElement;
    }
    let bases = [{r: 255, g: 255, b: 255, a: 1}];
    for (let i = layers.length - 1; i >= 0; i--) {
      const L = layers[i];
      if (L.colour) bases = bases.map((b) => over(L.colour, b));
      else bases = L.stops.flatMap((s) => bases.map((b) => over(s, b)));
    }
    return {colours: bases};
  }
  const hiddenFor = (el) => el.closest('[aria-hidden="true"], .rc-sr, [disabled], [inert], dialog:not([open])');
  const out = [], seen = new Set(); let checked = 0;
  for (const el of document.querySelectorAll('body *')) {
    if (['SCRIPT', 'STYLE', 'OPTION', 'NOSCRIPT', 'TITLE'].includes(el.tagName)) continue;
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!own || hiddenFor(el)) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none' || !el.getClientRects().length) continue;
    let opacity = 1; for (let n = el; n && n.nodeType === 1; n = n.parentElement) opacity *= Number(getComputedStyle(n).opacity);
    if (opacity < 0.05) continue;
    const svg = el instanceof SVGElement;
    let fg = parse(svg ? cs.fill : cs.color); if (!fg) continue;
    fg = {...fg, a: fg.a * opacity};
    const size = parseFloat(cs.fontSize) * (svg ? (el.ownerSVGElement ? el.ownerSVGElement.getScreenCTM().a : 1) : 1);
    const weight = Number(cs.fontWeight) || 400;
    const large = size >= 24 || (size >= 18.66 && weight >= 700);
    const need = large ? 3 : 4.5;
    let back = null;
    if (svg) {        // SVG text: a filled shape right under it (a player's dot) is its background, else the SVG's own
      const r0 = el.getBoundingClientRect(), cx = r0.left + r0.width / 2, cy = r0.top + r0.height / 2;
      for (let sib = el.previousElementSibling; sib && !back; sib = sib.previousElementSibling) {
        if (!['circle', 'rect', 'path', 'ellipse', 'polygon'].includes(sib.tagName.toLowerCase())) continue;
        const r = sib.getBoundingClientRect(), f = parse(getComputedStyle(sib).fill);
        if (f && f.a >= 1 && cx >= r.left && cx <= r.right && cy >= r.top && cy <= r.bottom) back = {colours: [f]};
      }
      if (!back) back = backdrop(el.ownerSVGElement || el);
    } else back = backdrop(el);
    const text = el.textContent.trim().replace(/\s+/g, ' ').slice(0, 60);
    checked++;
    if (back.picture) { const key = 'pic|' + sel(el); if (!seen.has(key)) { seen.add(key); out.push({kind: 'picture', selector: path(el), text, over: back.picture}); } continue; }
    const ratios = back.colours.map((b) => ratio(over(fg, b), b));
    const worst = Math.min(...ratios);
    if (worst + 1e-6 < need) {
      const b = back.colours[ratios.indexOf(worst)];
      const stroke = svg && cs.paintOrder.includes('stroke') && parseFloat(cs.strokeWidth) > 0 ? parse(cs.stroke) : null;
      // text drawn over its own dark outline (paint-order: stroke): the outline is the colour right next to the letters
      const viaOutline = stroke && stroke.a > 0 ? Math.min(...back.colours.map((c) => { const h = over(stroke, c); return ratio(over(fg, h), h); })) : 0;
      const key = [sel(el), hex(fg), hex(b)].join('|');
      if (!seen.has(key)) { seen.add(key); out.push({kind: viaOutline >= need ? 'outline' : 'fail', selector: path(el), text,
        fg: hex(over(fg, b)), bg: hex(b), ratio: Math.round(worst * 100) / 100, outline_ratio: Math.round(viaOutline * 10) / 10, need,
        size: Math.round(size * 10) / 10, weight, gradient: back.colours.length > 1, halo: !!stroke}); }
    }
  }
  return {checked, findings: out};
}"""

OVERFLOW = r"""() => {
  const W = document.documentElement.clientWidth, out = [];
  const sel = (el) => { let s = el.tagName.toLowerCase(); if (el.id) s += '#' + el.id;
    const cls = (el.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean); if (cls.length) s += '.' + cls.slice(0, 2).join('.'); return s; };
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (!r.width || r.right <= W + 1) continue;
    let p = el.parentElement, clipped = false;
    while (p && p !== document.body) { const o = getComputedStyle(p).overflowX; if (o !== 'visible') { clipped = true; break; } p = p.parentElement; }
    if (!clipped && getComputedStyle(el).position !== 'fixed') out.push(`${sel(el)} (right edge ${Math.round(r.right)}px)`);
  }
  return {scrollWidth: document.documentElement.scrollWidth, clientWidth: W, culprits: out.slice(0, 12)};
}"""

FOCUS = r"""() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const cs = getComputedStyle(el.tagName === 'IFRAME' ? el.parentElement : el);    // focus inside a player: its frame's ring
  const r = el.getBoundingClientRect();
  return {tag: el.tagName.toLowerCase(), cls: (el.getAttribute('class') || '').split(' ')[0], text: (el.getAttribute('aria-label') || el.textContent || el.value || '').trim().slice(0, 30),
          outline: `${cs.outlineWidth} ${cs.outlineStyle} ${cs.outlineColor}`, visible: r.width > 0 && r.height > 0};
}"""


def audit(page, name, url, phone=None, ready=None, wait_ms=900):
    entry = {"page": name, "url": url}
    try:
        resp = page.goto(BASE + url, wait_until="domcontentloaded")
        entry["status"] = resp.status if resp else None
        if ready:
            try:
                page.wait_for_function(ready, timeout=60000)
            except Exception:
                entry["ready"] = "timed out"
        page.wait_for_timeout(wait_ms)
        entry["contrast"] = page.evaluate(CONTRAST)
        page.screenshot(path=str(OUT / f"desk_{name}.png"), full_page=True)
        # keyboard focus: Tab through the first 60 stops from the top of the page
        page.evaluate("document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0)")
        stops, missing = [], []
        for _ in range(60):
            page.keyboard.press("Tab")
            page.wait_for_timeout(40)
            f = page.evaluate(FOCUS)
            if f and f["tag"] == "iframe":             # the video box's ring is set by analysis.js within 0.4 s
                page.wait_for_timeout(450)
                f = page.evaluate(FOCUS)
            if not f or not f["visible"]:
                continue
            stops.append(f)
            if not f["outline"].startswith("2px solid rgb(249, 194, 60)"):
                missing.append(f)
        entry["focus"] = {"stops": len(stops), "without_gold_outline": missing[:12]}
    except Exception as exc:
        entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
    if phone is not None:
        try:
            phone.goto(BASE + url, wait_until="domcontentloaded")
            if ready:
                try:
                    phone.wait_for_function(ready, timeout=60000)
                except Exception:
                    pass
            phone.wait_for_timeout(wait_ms)
            entry["phone"] = phone.evaluate(OVERFLOW)
            phone.screenshot(path=str(OUT / f"phone_{name}.png"), full_page=True)
            menu = phone.locator(".hamburger")
            if menu.count() and menu.is_visible():
                menu.click()
                phone.wait_for_timeout(250)
                opened = phone.evaluate("getComputedStyle(document.querySelector('.nav-links')).display !== 'none'")
                entry["phone_menu_contrast"] = phone.evaluate(CONTRAST)["findings"] if opened else None
                phone.keyboard.press("Escape")
                phone.wait_for_timeout(150)
                closed = phone.evaluate("getComputedStyle(document.querySelector('.nav-links')).display === 'none'")
                entry["phone_menu"] = {"opens": opened, "escape_closes": closed}
        except Exception as exc:
            entry["phone_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return entry


with sync_playwright() as p:
    browser = p.chromium.launch()
    desk = browser.new_context(viewport={"width": 1280, "height": 900})
    page = desk.new_page()
    phone_ctx = browser.new_context(viewport={"width": PHONE, "height": 780}, is_mobile=True, has_touch=True)
    phone = phone_ctx.new_page()
    report = {"base": BASE, "phone_width": PHONE, "pages": []}
    # logged out
    for name, url in (("start", "/"), ("login", "/login.html")):
        report["pages"].append(audit(page, name, url, phone))
    page.goto(BASE + "/login.html")
    setup = page.evaluate(SETUP, "audit" + RUN)
    report["setup"] = setup
    phone_ctx.add_cookies(desk.cookies())
    played = (setup.get("played") or [None])[0]
    live = setup.get("live")
    # v6-C7d: no Championships or Simulation page; the report is match.html; "/" sends this manager to his match
    pages = [("home", "/", None), ("league", "/league.html", "document.querySelectorAll('#tc-players .tc-player').length === 11"),
             ("squad", "/squad.html", "document.querySelector('#play-next').textContent !== 'Loading...'"),
             ("recruitment", "/recruitment.html", "document.querySelectorAll('#rc-rows tr').length > 0"),
             ("replay", f"/match.html?fixture={played}", None) if played else None,
             ("not found", "/simulation.html", None),
             ("live", f"/live.html?fixture={live}", "document.querySelector('#coach') && document.querySelector('#coach').open") if live else None,
             ("analysis", "/analysis.html", None), ("messages", "/message.html", None), ("account", "/account.html", None),
             ("articles", "/articles.html", None), ("livescore", "/lifescore.html", None)]
    for item in pages:
        if item:
            name, url, ready = item
            report["pages"].append(audit(page, name, url, phone, ready, 2500 if name in ("replay", "recruitment") else 900))
    browser.close()

(OUT / "ui_audit.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
fails = overflow = focus_missing = 0
for e in report["pages"]:
    c = e.get("contrast", {})
    bad = [f for f in c.get("findings", []) if f["kind"] == "fail"]
    pics = [f for f in c.get("findings", []) if f["kind"] == "picture"]
    fails += len(bad)
    ph = e.get("phone") or {}
    wide = ph.get("scrollWidth", 0) > ph.get("clientWidth", 1)
    overflow += wide
    miss = (e.get("focus") or {}).get("without_gold_outline", [])
    focus_missing += len(miss)
    print(f"\n== {e['page']} {e['url']} (HTTP {e.get('status')}) {e.get('error', '')}")
    print(f"   contrast: {c.get('checked', 0)} text elements, {len(bad)} below AA, {len(pics)} over a picture (not measured)")
    for f in bad:
        print(f"     {f['selector']} '{f['text'][:40]}' {f['fg']} on {f['bg']} = {f['ratio']} (needs {f['need']}, "
              f"{f['size']}px/{f['weight']}{', gradient' if f['gradient'] else ''}{', halo' if f.get('halo') else ''})")
    for f in [f for f in c.get("findings", []) if f["kind"] == "outline"]:
        print(f"     passes on its dark outline: {f['selector']} '{f['text'][:30]}' {f['fg']}: {f['ratio']} on {f['bg']} alone, "
              f"{f['outline_ratio']} against the outline")
    print(f"   phone {PHONE}px: scroll width {ph.get('scrollWidth')} vs {ph.get('clientWidth')}"
          + (f" -> SIDEWAYS SCROLL: {ph.get('culprits')}" if wide else " (no sideways scroll)")
          + (f"; menu {e['phone_menu']}" if e.get("phone_menu") else ""))
    print(f"   focus: {(e.get('focus') or {}).get('stops', 0)} Tab stops, {len(miss)} without the 2px gold outline"
          + (f": {[(m['tag'], m['cls'], m['text'][:20], m['outline']) for m in miss[:5]]}" if miss else ""))
print(f"\nTOTAL: {fails} contrast failures, {overflow} pages with sideways scroll at {PHONE}px, "
      f"{focus_missing} focus stops without the gold outline")
