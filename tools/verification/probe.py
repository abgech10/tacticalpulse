import requests, threading, json, random
B = 'http://127.0.0.1:5000'
def manager():
    s = requests.Session()
    name = f'probe{random.randint(0, 10**7)}'
    r = s.post(B + '/api/auth/register', json={'username': name, 'password': 'secret1', 'club_name': name + ' FC'})
    assert r.status_code in (200, 201), r.text
    for role, n in {'Goalkeeper': 2, 'Defender': 5, 'Midfielder': 5, 'Attacker': 4}.items():
        have, off = 0, 0
        while have < n:
            for p in s.get(f'{B}/api/players', params={'role': role, 'sort': 'value', 'limit': 40, 'offset': off}).json():
                if have < n and s.post(B + '/api/squad/buy', json={'player_id': p['id']}).status_code == 200: have += 1
            off += 40
    s.post(B + '/api/league/join', json={}); s.post(B + '/api/league/start', json={})
    return s
s = manager()
nf = s.get(B + '/api/league').json()['next_fixture']; fid = nf['id']
st = s.post(f'{B}/api/fixtures/{fid}/live/start', json={}).json()
print('start status:', st['status'], 'minute', st.get('minute'))
# 1. double submit race on the same pause
res = []
def go():
    r = s.post(f'{B}/api/fixtures/{fid}/live/decide', json={'option_id': 'keep'})
    res.append(r.status_code)
ts = [threading.Thread(target=go) for _ in range(3)]
[t.start() for t in ts]; [t.join() for t in ts]
print('3 simultaneous decide requests -> status codes:', sorted(res))
cur = s.get(f'{B}/api/fixtures/{fid}/live').json()
print('state after race: status', cur['status'], 'minute', cur.get('minute'), 'decisions logged:', len(cur['decisions']))
# finish the match
while cur['status'] == 'paused':
    cur = s.post(f'{B}/api/fixtures/{fid}/live/decide', json={'option_id': 'keep'}).json()
print('finished:', cur['status'], 'decisions:', len(cur['decisions']))
# 2. reopening a finished live match
r = s.get(f'{B}/api/fixtures/{fid}/live')
print('GET live after finish ->', r.status_code, (r.text[:200] if r.status_code != 200 else 'ok'))
r = s.post(f'{B}/api/fixtures/{fid}/live/start', json={})
print('POST live/start after finish ->', r.status_code, r.text[:120])
# 3. instant play on a live fixture (second fixture): start live, then try /play
nf2 = s.get(B + '/api/league').json()['next_fixture']
s.post(f"{B}/api/fixtures/{nf2['id']}/live/start", json={})
r = s.post(f"{B}/api/fixtures/{nf2['id']}/play", json={})
print('instant play while live ->', r.status_code, r.text[:100])
# 4. unauthenticated and malformed
print('anon live ->', requests.get(f'{B}/api/fixtures/{fid}/live').status_code)
r = s.post(f"{B}/api/fixtures/{nf2['id']}/live/decide", data='not json', headers={'Content-Type': 'text/plain'})
print('decide with non-JSON ->', r.status_code)
r = s.post(f"{B}/api/fixtures/{nf2['id']}/live/decide", json={'option_id': {'x': 1}})
print('decide with object option_id ->', r.status_code, r.text[:100])
r = s.post(f"{B}/api/fixtures/999999/live/start", json={})
print('live start on unknown fixture ->', r.status_code)
