# TacticalPulse — Football Analytics, Recruitment & Match Simulation Platform

Managers sign in, build a 16-player squad from the FIFA 21 database with a 100.0M budget, join a league of
8 clubs in their division (A to E), set their lineup and play their matches with the simulation engine, live or
instantly. The table and messages update after every match; players grow and age between seasons. My Team is home:
its Simulate button plays the next league match, or else a friendly against a bot. (The Simulation page, custom
championships and email sending were removed in v6-C7d.)

Since v6-C8 the site runs as **two services**, each with its own database: the **web app** (everything you see, port
5000, `football.db`) and the **recruitment service** (the Recruitment page's data, port 5001, `recruitment.db`). The
browser only talks to the web app, which forwards Recruitment's requests. The two services sign their calls to each
other with a shared secret, `TFA_INTERNAL_SECRET`, which comes from the environment only: it is never written to a
file, a database, a log or the zip. Any long random value works, as long as both services get the same one.

## Run it with Docker (recommended)

Docker Desktop (or Docker Engine with the Compose plugin) is the only thing to install. From the inner `tfa_website`
folder (the one with `docker-compose.yml`):

```bash
export TFA_INTERNAL_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
docker compose up --build
```

```powershell
# Windows PowerShell
$env:TFA_INTERNAL_SECRET = python -c "import secrets; print(secrets.token_hex(32))"
docker compose up --build
```

Open <http://127.0.0.1:5000> and click **Sign in** to create a club. The first start builds `football.db` from the
dataset inside the web app's volume (up to a minute); both containers then report `healthy` in `docker compose ps`.

| What | Command |
|---|---|
| start in the background | `docker compose up --build -d` |
| both services' logs, live | `docker compose logs -f` |
| the web app's logs | `docker compose logs -f main` |
| the recruitment service's logs | `docker compose logs -f recruitment` |
| status and health | `docker compose ps` |
| stop only Recruitment (the site keeps working; Recruitment says "temporarily unavailable") | `docker compose stop recruitment` |
| start it again (the page recovers by itself, or press **Try again**) | `docker compose start recruitment` |
| stop everything, keep the data | `docker compose down` |
| load a score CSV into Recruitment | `docker compose cp scores.csv recruitment:/app/data/scores.csv` then `docker compose exec recruitment python -m recruitment.sync_cli --from-file /app/data/scores.csv` |

Every `docker compose` command reads `docker-compose.yml`, which needs `TFA_INTERNAL_SECRET`, so run them in the
terminal where you set it (in another terminal set it again: any value works for `logs`, `ps`, `stop` and `start`,
and `up` gives both services the new one). Without a terminal variable, `docker logs -f tacticalpulse-main-1` and
`docker logs -f tacticalpulse-recruitment-1` show the logs too.

The databases live in two named volumes, `tacticalpulse_main-data` (`football.db` and the session key file) and
`tacticalpulse_recruitment-data` (`recruitment.db`); `docker compose down` keeps them. **Never run
`docker compose down -v`** with real accounts: `-v` deletes the volumes. The ports are bound to 127.0.0.1 only.

Databricks (optional): export `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH`, `DATABRICKS_TOKEN` (and `RECRUITMENT_TABLE`)
in the same terminal before `docker compose up`; only the recruitment container receives them. Without them the
Recruitment page says Databricks is not configured, as before.

### Bringing your existing football.db into Docker (keeps every account)

```powershell
# in the terminal where TFA_INTERNAL_SECRET is set, before the first "docker compose up"
docker compose create                                     # makes the containers and the empty volumes
docker compose cp backend\db\football.db main:/app/data/football.db
docker compose cp backend\db\secret_key  main:/app/data/secret_key
docker compose run --rm --no-deps --user root main chown tfa:tfa /app/data/football.db /app/data/secret_key
docker compose up -d
```

(the paths are those of your previous `tfa_website` folder; the `chown` gives the copied files to the containers'
user, which is not root). On its first contact with the web app the recruitment service copies the recruitment
rows (scores, versions, syncs, shortlists and notes) from `football.db` into `recruitment.db` and logs
`Recruitment rows copied from football.db (kept there): {...}`; `football.db` keeps them (see v6-C8 below).

## Run it without Docker (two terminals)

```powershell
pip install -r requirements-dev.txt          # both services and the tests, once

# terminal 1: the recruitment service (port 5001)
$env:TFA_INTERNAL_SECRET = "the-same-long-random-value-in-both-terminals"
python -m recruitment

# terminal 2: the web app (port 5000)
$env:TFA_INTERNAL_SECRET = "the-same-long-random-value-in-both-terminals"
python run.py
```

(bash: `export TFA_INTERNAL_SECRET=...`). Open <http://127.0.0.1:5000>. The web app keeps `backend/db/football.db`
(built from `dataset/dataset/players_21.csv` on the first start) and the recruitment service
`recruitment/data/recruitment.db`. Started without the recruitment service, or without the secret, the site works and
the Recruitment page says it is temporarily unavailable. To rebuild the web app's database manually:
`python -m backend.db.seed_from_csv --force` (this deletes all accounts and leagues).

### Upgrading on Windows (PowerShell), keeping your accounts

Every command runs from the **inner** `tfa_website` folder, the one that holds `run.py` and `requirements.txt`.

```powershell
# 1. Extract the new zip to a NEW folder (the zip holds a tfa_website folder)
Expand-Archive -Path "$HOME\Downloads\tfa_v6C8c.zip" -DestinationPath "$HOME\TacticalPulse\v6C8c"
# 2. Stop the old server: click its PowerShell window and press Ctrl+C
# 3. Copy the database and the session key from the previous folder (change OLD to your previous folder)
$OLD = "$HOME\TacticalPulse\v6C8b\tfa_website"
$NEW = "$HOME\TacticalPulse\v6C8c\tfa_website"
Copy-Item "$OLD\backend\db\football.db" "$NEW\backend\db\"
Copy-Item "$OLD\backend\db\secret_key"  "$NEW\backend\db\"
#    Coming from v6-C8 or v6-C8b, also copy the recruitment service's database (its scores, shortlists and notes)
if (Test-Path "$OLD\recruitment\data\recruitment.db") {
  New-Item -ItemType Directory -Force "$NEW\recruitment\data" | Out-Null
  Copy-Item "$OLD\recruitment\data\recruitment.db" "$NEW\recruitment\data\" }
# 4. Start both services from the inner folder, as above (or use Docker and the steps above)
cd $NEW
pip install -r requirements-dev.txt
```

Every start logs `TacticalPulse build v6-C8c` (web app) and `TacticalPulse recruitment service build v6-C8` (the
recruitment service did not change in v6-C8b or v6-C8c). Coming from v6-C8b the web app logs once
`Database upgraded (11->12: one player pool that ages and grows at the season end (new columns on players, leagues and memberships, a pool_history table; 18719 birthdates from the CSV; per-squad growth kept as history, no longer added)); accounts and leagues kept`.
Before you upgrade, you can check a copy of your database: `python -m tools.verification.c8c_upgrade_check --copy-of <your football.db>`
(it only reads the file you name). Coming from v6-C8 the web app logs
`Database upgraded (10->11: team rating at the season start (a new nullable column on season_records; old rows keep NULL)); accounts and leagues kept`
first.
Coming from an older build, the first start of the web app also logs `Recruitment tables marked as moved to the recruitment service
(kept, no longer written)`; the recruitment service then logs the one-time copy. Coming from v6-C7 or v6-C7b the web
app first logs once
`Database upgraded (9->10: divisions, friendlies and player growth (new columns and a new table; nothing removed)); accounts and leagues kept`.
Coming from v6-C2 the line `8->9: email settings ...` comes first.
From an older build the earlier steps are logged first, one line each (for example
`7->8: recruitment scores and shortlists` from v6-C5b), and a database from before v6-C2 also logs once
`Player attributes extended for the tactical roles (N players matched in the CSV); accounts and leagues kept`.
Never delete `football.db` or `recruitment.db` to "fix" a start: they hold every account and every shortlist.

## v6-C8c: one player pool that ages and grows at the season end (build v6-C8c)

The match engine, the squad rules, the lineup rules, the divisions' cut points, the rating definition (the best XI
average, `squad_strength()`), the recruitment scores and the dataset (FIFA 21) are unchanged. The recruitment service
keeps build v6-C8: none of its files changed.

**Before:** growth and ageing applied only to the players in a manager's squad, stored per squad
(`squad_players.growth` and `.aged`); every other player kept his age and rating forever, so the bot clubs and the
market looked the same season after season.

### The season end, for the whole pool (`backend/pool.py`)

In the same place as the growth step (after the results and the season records):

1. **Every player in `players` is a year older.** The age comes from the birthdate where it is stored (the CSV's
   `dob`, now kept for all 18,719 players), otherwise `age + 1`. Every age in the dataset matches its dob on 1 July
   2020 (measured on all 18,944 rows), so pool season N is 1 July 2020 plus N years, and the birthdate's age is the
   dataset's age plus N.
2. **Every player's overall changes by the same rules** (`backend/growth.py`): the age curve for everyone; the goal
   and assist bonus (with its cap) for a player who played in the league that ends the pool season; that league's
   division step for the players of its clubs (the managers' squads and the bot clubs); kept within 1-99, stored with
   one decimal. `rating` (= overall / 10, what the engine reads) and `price` (the unchanged pricing function) follow,
   and so does every club's `avg_overall`.
3. **Nobody retires from the pool.** Retirement stays a squad matter (36 and over, as before): the player leaves the
   squad, his bought price goes back to the budget, the lineup is cleared, and he stays in his real club.
4. **Squads read the pool.** The per-squad growth is no longer added, so a change is never counted twice. My Team
   shows each player's overall and his **change this season** (his overall now minus his overall when the season
   started, kept in `pool_history`), green or red as before; the age shows "(+1)" between seasons.
5. **Bots are built from the pool** at match time, and the division bands' club ratings are worked out again when the
   pool season changes, so the bots drawn next season have the new values.
6. **History:** `players.base_overall` and `base_age` keep the dataset's values (the change since the start is always
   known); `pool_history` keeps every player's overall and age for each ended pool season; `squad_players.growth` and
   `.aged` stay as they were, as history, and are no longer written.

**Several managers.** The pool is shared, but each manager's season ends at its own time. A league is tagged with the
pool season it started in; the first league of that pool season to finish ends it, and a league that started before
the pool last moved on does not end it again. So the pool ages once per season however many leagues run side by side.
With one manager, every season end is a pool season end. A manager whose league is still running when another one ends
the pool season sees his players change during his season, and the "since season start" figure shows it: the season
start is now measured on the pool's values when he joined (it was "today's rating", which no longer holds).

### The League page: open a computer club

The table's BOT clubs open a dialog: the club rating with its change since the season start, and every player with his
age (+1 after the season) and rating, with the coloured change since the league's season started and the XI marker on
the 11 players the club rating averages. `GET /api/league/clubs/<member_id>` serves it, for the computer clubs of your
league and your own team only.

### Recruitment's catalogue

The catalogue the web app gives the recruitment service (name, age, overall, price) is now built once per pool season,
not once per process: after a season end its fingerprint changes and the recruitment service copies it again, so the
Recruitment page shows the new ages and ratings. Its scores are not touched.

### Schema 12 and the upgrade (non-destructive)

`players.base_overall`, `base_age` (from today's overall and age) and `birthdate` (from the CSV, matched on
`sofifa_id`), `fantasy_leagues.pool_season` and `league_members.pool_season` (0 for every existing row), the table
`pool_history` and `meta.pool_season` = 0. Nothing is dropped. `python -m tools.verification.c8c_upgrade_check
--copy-of <football.db>` copies the file (it is only read), opens the copy with this build and compares. Run on a
`football.db` made and used by v6-C8b (3 managers, 5 leagues, 3 season records, 32 squad rows with per-squad growth):

| Table | before | after |
|---|---|---|
| players | 18,719 | 18,719 |
| squad_players | 48 | 48 |
| season_records | 3 | 3 |
| fantasy_leagues | 5 | 5 |
| league_members, fixtures, users, lineups, notifications, friendlies, teams, ... (the other 22 tables but meta) | equal | equal |
| meta | 3 | 4 (the new `pool_season` key) |
| pool_history (new) | - | 0 |

Schema 11 -> 12, logged once as above. Every old player value is unchanged, `base_overall` = `overall` and `base_age`
= `age` for every player, 18,719 birthdates came from the CSV; every `squad_players` row is unchanged (32 keep their
per-squad growth, as history); every `season_records` row is unchanged; pool season 0 for every league and membership.
The file named was only read (its md5 the same before and after).

**What the upgrade changes on the page:** squads read the pool, and the pool starts at the dataset's values, so a team
that grew in v6-C8b reads its dataset rating again until the next season end (the growth stays in the database, not
added, as the brief asks). On that database: 61.1 -> 55.0 for the manager with two seasons played, 58.1 -> 55.0 with
one, 55.0 unchanged with none; his players' ages go back to the pool's too. Between seasons, the "since season start"
figure then compares with the start stored by v6-C8b (which included the growth), so it can read "▼" until the next
season starts.

### Tests

- Web app: **319 tests, all OK** (the 308 of v6-C8b and 11 new in `tests/test_c8c.py`). Recruitment service: **13, all
  OK** (unchanged). `python -m unittest discover -s tests -t .` and `python -m unittest discover -s recruitment/tests -t .`
- New: every pool player a year older at the season end, his age as his birthdate says, the ending season kept in
  `pool_history`; 36 and over declines and 21 and under gains in the pool, and every player's change follows
  growth.py's rules with the league's stats and division (rating, price and club averages follow); the 1-99 range in
  the pool; a squad player's overall, age, rating and price are the pool's (the per-squad growth stays, unused); a bot
  club's players change, keep their club, and next season's bots are built from the new values (the division draw
  sees the new club ratings); the club view opens computer clubs and your own team only; two leagues of one pool season
  age the pool once (the slower manager's season start and change are right); the same seed and decisions within a
  season give the same match, and a stored setup replays the same after the pool changes; the recruitment catalogue
  follows the pool; a version-11 database upgraded (every row kept, base values and birthdates set, the growth kept
  and not added, the same structure as a new database, a second run changes nothing); the pages.
- Existing tests changed, with the reason (nothing else in them changed):
  - `test_c7d_divisions.GrowthAtTheSeasonEnd`: rewritten for the pool. It asserted that "the market's player is
    unchanged" and that growth is stored per squad, which the brief reverses; it now checks the pool's player changed,
    with the same retirement, refund, cleared lineup, messages and "a second finish does nothing" checks.
  - `test_c7d_divisions`: the helper `push_rating` (which placed a team in a division through the per-squad growth)
    now raises the manager's players in the pool, and two tests put the pool back afterwards; in
    `test_the_move_is_right_when_the_new_season_joins_an_older_open_league` the first manager's players go back to 55
    after he joins, because the second manager buys the same players from the shared pool. `SchemaTen`: its version-9
    copy also drops the v12 additions; the schema pins (12) and the step list (then 11 -> 12).
  - `test_c8b.TeamRating`: the retirement test boosts its keeper on the pool (and restores him) instead of through the
    growth column; the age-change test compares with the pool's ages and a player signed after the season now shows
    (+1) (the pool aged him; until v6-C8b it was 0, ages being per squad); two tests top the squad up before the new
    season (the class's pool ages with every season its tests play, so a retirement is likelier). `SchemaEleven`: its
    version-10 copy also drops the v12 additions, then 10 -> 11 and 11 -> 12, schema 12.
  - `test_c8_split`: the schema pin (12) and the web app's build (v6-C8c; the recruitment service's stays v6-C8).
    `test_c7d_myteam`: the build pin (v6-C8c).

### Browser checklist

`python -m tools.verification.walk_c8c http://127.0.0.1:5000 shots`, run against the two services as processes (the web
app on :5000 and the recruitment service on :5001 with a synthetic score file, joined by a random `TFA_INTERNAL_SECRET`),
on a new database, from a clean unzip of `tfa_v6C8c.zip`: **27 checks, all passed**, no page errors (figures from that run; growth
is random, so another run differs a little).

| | Result |
|---|---|
| 1 My Team after a season | every player's overall with his change this season, green or red (16 of 16 moved), each equal to his overall now minus before the season; every age "(+1)" |
| 2 A computer club | Bohemian FC, 25 players: no change before the season; after it, 24 of 25 ratings changed, each with its coloured change, and "club rating 63.0 ▲ +1.5 since the season start" |
| 3 Next season | the divisions' bot averages moved (E 63.4 -> 63.7); the new league's bots rated on the new values; a new season starts the club at "No change this season"; "New season: your team rating is 58.2 (was 55.0, +3.2)" and My Team shows 58.2 |
| 4 The rest | the team rating the largest figure; a friendly plays and leaves the rating unchanged; the division shows; Simulate opens the live match; Messages lists the season development ("... the bot clubs and the market included."); Recruitment lists 50 rows |
| 360 px | My Team and the club dialog fit, no sideways scroll |

The v6-C8b checklist (`walk_c8b.py`) on this build: 27 of 28 passed; the one failure is its check for the footer
"Build v6-C8b" (this build shows v6-C8c).

**A long-run effect to know:** the pool has no youth intake and nobody leaves it, so it ages as a whole. With no
matches counted, its mean overall goes 65.6 -> 67.1 (3 seasons) -> 60.3 (10) -> 48.8 (15) while the mean age goes
25.2 -> 40.2, and after 15 seasons 516 of 681 clubs sit in Division E's band. New young players (or retire-and-replace
in the pool) would be the next step if seasons are to go on for long.

### Files

- New `backend/pool.py` (the pool season end, the pool's dates and the values of an earlier pool season).
- `backend/services/league_service.py`: the season end (season starts from the pool, retirements, the pool season end
  once per pool season, the messages), the leagues' and memberships' pool season, `club_view`.
- `backend/services/squad_service.py`: squads on the pool's values, `season_change` and `age_change` from the season
  start, the season start's rating from the pool.
- `backend/db/database.py` (schema 12, the 11 -> 12 step, birthdates from the CSV), `backend/db/seed_from_csv.py`
  (base values and birthdates for a new database), `backend/divisions.py` (club ratings per pool season),
  `backend/api_internal.py` (the catalogue per pool season), `backend/api_user.py` (the club route),
  `backend/config.py` (`BUILD = "v6-C8c"`, `POOL_START_DATE`).
- `frontend/league.html`, `frontend/js/league.js` (the club dialog), `frontend/js/squad.js` and `frontend/squad.html`
  (the change this season), `frontend/css/manager.css`; the build tag in all 13 pages.
- New: `tests/test_c8c.py`, `tools/verification/c8c_upgrade_check.py`, `tools/verification/walk_c8c.py`,
  `docs/uml_c8c.md`.

## v6-C8b: the team rating made visible and kept up to date (build v6-C8b)

The match engine, the lineup rules, the squad rules, the growth rules, the divisions' cut points and the recruitment
service are unchanged (the recruitment service keeps build v6-C8: none of its files changed). The team rating keeps its
definition: the mean overall of the best XI, the best goalkeeper plus the 10 best outfield players (`squad_strength()`),
the same number that places a team in its division.

### Part 0: Messages, the Live group (merged bug fix)

- The Live group lists **one entry per match: its latest pause**. Older pauses stay in the database, hidden.
- A **finished match leaves the Live group**: its pause messages are marked read when the result is stored (the live
  finish did that already; now any stored result does) and are no longer listed, even if an older build left one unread.
- The Live tab's unread count, and the unread total on the navbar, count only the listed pauses that still wait for a
  decision. Each listed entry still opens its live pause, with its text unchanged.

### Part 1: the rating is My Team's main figure

The summary strip opens with **Team rating**, the largest figure on it (always one decimal, 61.0), "best XI average"
underneath, and next to the number the change since the season start: "▲ +3.3 since season start" (green),
"▼ −1.2 since season start" (red) or "No change this season" (amber), with the division next to it as before. The
colours are the status colours the pages already used, now named in `style.css`: `--status-good` #15803d,
`--status-warning` #b45309, `--status-critical` #b91c1c. Before a first season the line reads "No season played yet";
between seasons, when the last season was recorded by an earlier build, "Season start not recorded". At 360 px the strip
wraps with no sideways scroll.

### Part 2: the rating follows every squad change

`GET /api/squad` (and the answers of `/api/squad/buy` and `/api/squad/sell`, which the page draws at once) carry
`rating: {value, season, season_start, change}` and `best_xi`. Signing and selling change it without a reload; growth and
retirements change it at the season end; a friendly does not; saving the lineup does not either (the best XI is picked
from the whole squad, not from the saved lineup), and the page reads the summary again after it anyway.

### Part 3: the season start, stored (schema 11)

- New nullable column `season_records.rating_at_season_start`; the upgrade 10 -> 11 adds it (ALTER TABLE, every row
  kept, old rows NULL), logged once as `Database upgraded (10->11: team rating at the season start (a new nullable
  column on season_records; old rows keep NULL)); accounts and leagues kept`.
- **When it is written:** `season_records` holds one row per finished season and the row is written when the season
  ends, so at `new_season` the new season's row does not exist yet. The value is therefore written into the season's
  row when it is recorded, taken just before growth and retirements: from joining until then the squad is locked, so
  that rating is exactly the one the season started with (and the one `new_season` placed the team with). During a
  season the change is 0 for the same reason ("No change this season"); between seasons it is today's rating minus the
  stored value. (The brief's test line says "the stored value minus the current value"; the page shows the current
  value minus the stored one, so that a rise reads "▲ +".)
- `new_season` writes a message to Messages (League news): "New season: your team rating is 68.6 (was 62.1, +6.5).
  You are in Division C." ("no change" when equal). Without a stored value for the last season, the "(was ...)" part
  is left out. The division uses the same rating, as before.

### Part 4: the squad list

- Each player keeps "61.3 +6.3"; the growth figure (since he joined your squad, as before) is now green (growth) or red
  (decline).
- The age shows its change since the season began: "21 (+1)" between seasons for a player who was in your squad when
  the season ended. A player signed after that shows no change, and a new season starts without it (the change since
  that season began is 0). The API gives it as `age_change` on each player.
- The 11 players the rating averages carry a small "XI" marker (`in_best_xi`), explained above the list.

### Upgrade check (on a copy of a v6-C8 database)

`python -m tools.verification.c8b_upgrade_check --copy-of <football.db>` copies the file (it is only read), opens the
copy with this build and compares. Run on a `football.db` made and used by v6-C8 (3 managers, 5 leagues, 224 fixtures,
3 season records, 1 friendly, 62 messages):

| Table | before | after |
|---|---|---|
| users | 3 | 3 |
| fantasy_leagues | 5 | 5 |
| league_members | 33 | 33 |
| fixtures | 224 | 224 |
| season_records | 3 | 3 |
| squad_players | 48 | 48 |
| lineups | 3 | 3 |
| friendlies | 1 | 1 |
| notifications | 62 | 62 |
| tactical_decisions | 43 | 43 |
| players | 18,719 | 18,719 |
| the other 16 tables | equal | equal |

Schema 10 -> 11, logged once as above. The 3 `season_records` rows are unchanged, with `rating_at_season_start` NULL in
each; the file named was only read (its md5 the same before and after). The ratings read back through `/api/squad`: the
manager between seasons, whose last season was recorded by v6-C8, has 61.0 and "Season start not recorded"; the two in
a league have 58.1 and 55.0, change 0. To check your own database: run the tool on your `football.db`; it works on a
copy.

### Tests

- Web app: **308 tests, all OK** (the 295 of v6-C8 and 13 new in `tests/test_c8b.py`). Recruitment service: **13, all
  OK** (unchanged). `python -m unittest discover -s tests -t .` and `python -m unittest discover -s recruitment/tests -t .`
- New, Live group: two pauses of one match show only the later one; a finished match leaves the group and its pauses are
  read; a match played without its pause answered is read and hidden; the unread count (tab and navbar) counts only the
  listed pauses that still wait.
- New, the rating: the best XI average, changed by a signing and by a sale (and carried in their answers); unchanged by a
  friendly and by a lineup save; changed by growth at the season end; changed by a retirement; the change counts from
  the stored season start, is 0 when a season starts, and the new-season message gives the old and new rating and the
  division, in Messages; the first new season after the upgrade has no old rating; the XI marker and the age change since
  the season began.
- New, schema 11: a version-10 database upgraded (every count equal, every row unchanged, the new column NULL, the same
  structure as a new database, a second run changes nothing). The page: the rating first and largest, the change texts,
  the status colours.
- Existing tests changed, with the reason (nothing else in them changed):
  - `test_c7.Messages.test_a_live_pause_is_a_live_message_until_answered` checked that a finished match still had at
    least one Live entry; it now checks that it has none (Part 0).
  - `test_c7d_divisions.SchemaTen`: the schema pins 10 -> 11, the 9->10 step is now the second to last with the 10->11
    step after it, and its "version 9" copy also drops the new column.
  - `test_c8_split`: the schema pin (11) and the web app's build (v6-C8b; the recruitment service's stays v6-C8).
    `test_c7d_myteam`: the build pin (v6-C8b).

### Browser checklist

`python -m tools.verification.walk_c8b http://127.0.0.1:5000 shots`, run against the two services as processes (the web
app on :5000 and the recruitment service on :5001 with a synthetic score file, joined by a random `TFA_INTERNAL_SECRET`),
on a new database: **28 checks, all passed**, no page errors.

| | Result |
|---|---|
| 0 Messages, Live | one entry for the match at its first pause (60'), then one entry at the later pause (75') after the decision; each opened its live pause; the finished match left the group and the Live tab shows no count |
| 1 My Team | Team rating 41.6 px, the next figure 21.6 px; the division next to it; after the season "▲ +2.6 since season start" in the good colour (57.9 at the start, 60.5 now) |
| 2 Sign | two signings without a reload: "-" -> 87.0 -> 71.0 |
| 3 Sell | 71.0 -> 87.0 |
| 4 Squad list | the growth figures green and red; all 16 players "(+1)" after the season; the XI marker on 11 players; none of the "(+1)" left once the new season began |
| 5 New season | "New season: your team rating is 60.5 (was 57.9, +2.6). You are in Division E." in League news; My Team then reads "No change this season" |
| 6 The rest | League ("Division E, League 2"), Simulate (opens the live match), Recruitment (50 rows), Messages, Account |
| 360 px | My Team: no sideways scroll (360 <= 360) |

Run again from a clean unzip of `tfa_v6C8b.zip`: 28 of 28 again (growth is random, so that run's season went from 57.9 to
60.6, "+2.7").

### Files

- `backend/services/messages.py`: the Live group's rule (latest pause per match, finished matches hidden), counted the same
  way for the tabs and the navbar (`unread_total`); `backend/api_user.py`: `/api/auth/me` uses it.
- `backend/services/league_service.py`: a stored result marks its match's Live messages read; the season's rating stored
  in its record before growth; the new-season message.
- `backend/services/squad_service.py`: `best_xi()`, `season_rating()`, and `rating`, `best_xi`, `in_best_xi`,
  `age_change` in the squad's answer.
- `backend/db/database.py`: schema 11, the new column and its upgrade step. `backend/config.py`: `BUILD = "v6-C8b"`.
- `frontend/squad.html`, `frontend/js/squad.js`, `frontend/css/manager.css`, `frontend/css/style.css` (the status
  tokens); the build tag in all 13 pages.
- New: `tests/test_c8b.py`, `tools/verification/c8b_upgrade_check.py`, `tools/verification/walk_c8b.py`,
  `docs/uml_c8b.md` (the rating's states, the ER change, which Live messages are listed).

## v6-C8: Recruitment as its own service, with Docker Compose (build v6-C8)

This build changes **where** Recruitment runs, not what it does. The match engine, the tactics, the lineup logic, the
squad rules and the look of the site are unchanged; email stays removed. The Recruitment page asks the same URLs and
gets the same answers (checked against answers stored from v6-C7d, below).

### Two services, a database each

| | Web app (`main`) | Recruitment service (`recruitment`) |
|---|---|---|
| Code | `backend/`, `frontend/`, `run.py` | `recruitment/` (`python -m recruitment`) |
| Port | 5000 | 5001 |
| Database | `football.db`: users, squads, lineups, leagues, divisions, matches, friendlies, projections (schema 10, unchanged) | `recruitment.db`: the scores and their versions, the syncs, the shortlists and notes, and a copy of the player catalogue |
| Environment | `TFA_INTERNAL_SECRET`, `TFA_RECRUITMENT_URL` (default `http://127.0.0.1:5001`; Compose `http://recruitment:5001`), `TFA_DB`, `TFA_HOST`, `TFA_PORT` | `TFA_INTERNAL_SECRET`, `TFA_MAIN_URL` (default `http://127.0.0.1:5000`; Compose `http://main:5000`), `TFA_RECRUITMENT_DB`, `TFA_HOST`, `TFA_PORT`, and only here the Databricks variables |
| Build | `BUILD = "v6-C8"` in `backend/config.py` | `BUILD = "v6-C8"` in `recruitment/config.py` |

No service opens the other's database file, and no Python module is imported across: the only shared code is
`shared/signing.py` (tests check both rules, `tests/test_c8_split.py` `Boundaries`). Both builds show in the web
app's `GET /api/meta` (`build`, and `recruitment: {"available", "build"}`), in the recruitment service's own
`GET /api/meta`, and in the footer: every page shows "Build v6-C8", and the Recruitment page adds "Recruitment
service build v6-C8" (or "Recruitment service: unavailable").

### What goes over HTTP

| From | Call | What for |
|---|---|---|
| browser -> web app | `/api/recruitment/*` (unchanged paths) | the web app checks the session (401 "Please sign in" as before) and forwards the request unchanged, signed for that manager; the session cookie is never forwarded |
| web app -> recruitment | `GET /api/meta` | the recruitment service's build for `/api/meta` (asked for 2 s at most, reused 15 s) |
| recruitment -> web app | `GET /internal/squad?fit=<id>` | the manager's budget, squad size, squad player ids and, for the card, the web app's own squad-fit check (`squad_service.can_sign`) |
| recruitment -> web app | `POST /internal/squad/buy` | **Sign**: the web app runs `squad_service.buy()` with every squad rule and answers exactly as `/api/squad/buy` does; the recruitment service never writes a squad row |
| recruitment -> web app | `GET /internal/catalogue` | the players and clubs Recruitment shows (name, club, age, role, price, overall, positions, sofifa id), copied into `recruitment.db` |
| recruitment -> web app | `GET /internal/recruitment/export` | the one-time copy of the recruitment rows in `football.db` |

The brief named two things Recruitment needs from the web app (the squad and the sign action). It needs a third: the
player catalogue, because every list, card and similar-player query joins the scores with the players' names, clubs,
ages and prices. Rather than read `football.db`, the service keeps a copy, taken over HTTP: the web app sends a
fingerprint of its catalogue with every forwarded request (`X-TFA-Catalogue`), and the service refreshes its copy when
the fingerprint differs (in practice once; the web app's players only change when it prepares its database at start).

The new Sign path is `POST /api/recruitment/sign` (the card's **Sign** button now calls it instead of
`/api/squad/buy`); `GET /api/recruitment/meta` gives the service's build. `/healthz` on both services is for Docker.

Two small differences from v6-C7d, both at the edges: a signed-out request is now answered 401 before its body is
looked at (before, a signed-out POST that was not JSON got 415 first), and the web app checks that the signed-in user
still exists before forwarding (before, only that the session had a user id).

### Signing (`shared/signing.py`)

Each signed request carries `X-TFA-User` (the manager's user id, or `service` for the catalogue and the copy),
`X-TFA-Time` (Unix seconds) and `X-TFA-Signature` = HMAC-SHA256, keyed with `TFA_INTERNAL_SECRET`, of the user, the
time, the method, the path with its query string and the SHA-256 of the body. The receiver recomputes it and compares
in constant time; a missing, wrong or changed signature, or one older than 300 s either way (GUESS), gets **401** and
nothing else happens. A secret shorter than 16 characters (GUESS) counts as not set. Without a secret the web app
starts and works, Recruitment answers "temporarily unavailable", and both services log the variable's name (never a
value). The secret is never stored in a file, a database, a log or a response; `docker-compose.yml` only names it
(`${TFA_INTERNAL_SECRET:?...}`, so `docker compose up` stops with a clear message when it is not set).

### When the recruitment service is down

The web app answers every `/api/recruitment/*` call with **503** `{"error": "Recruitment is temporarily
unavailable", "unavailable": true}` when the service refuses the connection, times out (25 s, GUESS: a status check may
wait 10 s for a waking Databricks warehouse) or refuses the signature (a secret that differs is logged as such, with
no value). Nothing else in the web app calls the recruitment service, so My Team, League, the live match, Messages and
every other page work. The Recruitment page shows "Recruitment is temporarily unavailable." with **Try again**, hides
the list, the plot, the card and the saved shortlist, and asks again every 15 s (GUESS); when the service is back,
everything is loaded again. Tested in `tests/test_c8_split.py` (`RecruitmentDown`) and in the browser with the
container stopped (below).

### Data: the one-time copy (non-destructive)

On its first contact with the web app the recruitment service creates `recruitment.db` and copies
`recruitment_scores`, `recruitment_versions`, `recruitment_syncs` and `recruitment_shortlist` from `football.db`,
through the web app's export endpoint, page by page; it checks the row counts and writes everything in **one
transaction**, keeping every id (a failure half way writes nothing and is tried again). The counts go to
`recruitment.db`'s `meta` (`legacy_copy`). Nothing is deleted from `football.db`: its four tables stay (schema 10),
marked in its `meta` as `recruitment_tables` = "moved to the recruitment service in v6-C8 ...", and are no longer
written. A sync left running by a stopped v6-C7d server is copied, then marked failed, as a restart did before. In
Docker Compose the recruitment service starts first and waits for the web app (retries after 2, 4, 8, 15, 30 and 60 s).

Run on a copy of a `football.db` made and used by build v6-C7d (two synced versions, a refused one, shortlists with
notes in HTML and accents, a shortlisted player without a score in the newest version), with both services as real
processes (`tools/verification/c8_migration_check.py`):

| Table | football.db before | football.db after | recruitment.db | every row equal |
|---|---|---|---|---|
| recruitment_versions | 2 | 2 | 2 | yes |
| recruitment_scores | 18,718 | 18,718 | 18,718 | yes |
| recruitment_syncs | 3 | 3 | 3 | yes |
| recruitment_shortlist | 6 | 6 | 6 | yes |

The original file was only read (same checksum before and after). The same database copied into the Docker volume
(steps above) gave the same counts, and a coach found his four shortlist notes, the refused version and the player
with no score as before. A database made by v6-C7b (no recruitment rows) upgrades 9 -> 10 and copies 0 rows.

### Docker

- `Dockerfile` (web app) and `recruitment/Dockerfile`, both `FROM python:3.12-slim`, built from the repository root
  (the recruitment image needs `shared/`). Each installs its own `requirements.txt` (the web app: Flask; the
  recruitment service: Flask and `databricks-sql-connector`), copies only its own code (the web app also the dataset,
  to build `football.db` on the first start) and runs as the user `tfa` (uid 10001), not root. `.dockerignore` keeps
  `.venv`, every `*.db`, `secret_key`, `.env`, `__pycache__`, `tests/`, `docs/`, the notebooks and the tools out of
  both builds.
- `docker-compose.yml`: services `main` and `recruitment` on the network `tfa`, named volumes `main-data` and
  `recruitment-data` at `/app/data`, ports bound to 127.0.0.1, health checks on `/healthz`, `restart: unless-stopped`,
  `init: true`. `main` depends on `recruitment` (started first), but the web app starts and works without it
  (`docker compose up -d --no-deps main` with Recruitment stopped: checked). The Databricks variables go to
  `recruitment` only, from the host environment (`${VAR:-}`); nothing secret is written in the file.
- `requirements.txt` is now the web app's; `recruitment/requirements.txt` the recruitment service's;
  `requirements-dev.txt` installs both plus pytest.
- Both entry points exit at once on SIGTERM (`docker compose stop` took 0.2 s, exit code 0; before that change Python
  as PID 1 ignored the signal and Docker killed it after 10 s).

### Tests

- Existing tests: all kept. Changed only where the code moved, with every assertion as it was:
  `tests/test_recruitment.py` (imports from the `recruitment` package; the `WithDb` harness now makes the two
  databases and the two apps, `svc()` passes the web app client, `store_conn` opens `recruitment.db`),
  `tests/test_recruitment_6b.py` (imports; the `Db` harness likewise, `sql()` attaches the web app's database for
  `users` and `squad_players`; in `test_not_found` the web app's `can_sign` now opens the web app's database,
  `connect(self.web_db)` instead of `connect(self.db)`), and `tests/test_c7d_myteam.py`, whose build check now expects
  `"v6-C8"`. The harness (`tests/service_pair.py`) runs both real Flask apps in one process, joined by transports that
  hand each signed request to the other app's test client (no socket; `down` makes one fail like a stopped container).
- New in the web app's suite, `tests/test_c8_split.py` (26): the signature (accepted; refused when missing, wrong,
  changed, replayed or unsigned; the secret from the environment only), the gateway (signed, no cookie, 401 when
  signed out, 404/405 answered by the web app), the internal endpoints (401/403/404), **the same answers as v6-C7d**
  (11 stored requests: two list presets, paging, a filter and sort, a search, the scatter plot, a card, a shortlist add,
  a note, the shortlist, the sync state and a 400; `tests/fixtures/recruitment_v6C7d_results.json`, recorded by
  `tools/verification/record_c7d_recruitment_results.py` in the v6-C7d tree, volatile time fields removed), the site
  with the recruitment service stopped, signing through `squad_service.buy()` (a broken rule refused with the same
  message as `/api/squad/buy` and the card), the one-time copy (every row and id, `football.db` unchanged,
  all-or-nothing, not over existing rows, a running sync marked failed), the catalogue following the web app, both
  builds, and the rules of the split (imports, databases, Docker files, the compose file).
- New, the recruitment service's own suite, `recruitment/tests/` (13): it runs with only `recruitment/` and `shared/`
  present, against a stand-in web app that answers the four signed calls (`recruitment/tests/fake_webapp.py`).
- Run: `python -m unittest discover -s tests -t .` (web app, 295 tests) and
  `python -m unittest discover -s recruitment/tests -t .` (recruitment service, 13 tests), from the `tfa_website`
  folder.

### Browser checklist (`tools/verification/walk_c8.py`, 27 checks)

All 27 checks passed on two processes, and on the Docker Compose build of the packaged zip, unzipped into a new
folder (`docker compose up --build`, then the checklist with `--stop "docker compose stop recruitment" --start
"docker compose start recruitment"`). 1 both services answer (in Docker both containers report healthy), `/api/meta` shows both builds; 2 log in, Home is My Team;
3 the list (50 rows of 776 young talents), the scatter plot (776 marks), the card with its squad fit, a shortlist add
with a note, the note edited on the row and kept after a reload, the footer "Recruitment service build v6-C8"; 4 Sign
from the card: the squad went from 0 to 1 player and the card says he is in the squad; 5 recruitment stopped: My Team,
League and Messages work, Recruitment shows the message with no list and no saved shortlist and the footer says
"unavailable"; started again and **Try again**: the list, the shortlist with its note and the footer are back; 6 the
Tactics pitch (16 players), a live match (kick-off, the pauses, the report) and Messages. No page errors.

Found by the checklist, not changed (it is in My Team, which this build does not touch): while My Team is still
loading the player market, a click on **Save the best XI** is lost, because the page attaches its button handlers only
after the market has loaded (`frontend/js/squad.js`); the button already looks ready. It showed up when the machine
was busy; the checklist now waits for the page to finish loading before it clicks.

**How Docker was checked here:** the build sandbox cannot download from Docker Hub, so `python:3.12-slim` was a
**local stand-in** made from the sandbox's own Ubuntu Python 3.12.3 with Flask copied in, and
`databricks-sql-connector` was a placeholder entry (so `pip install` found it installed and downloaded nothing;
importing it fails, as when it is not installed). Everything else was the real thing: both `Dockerfile`s, the compose
file, the network, the volumes, the non-root user, the health checks, `stop`/`start`, and the copy of an existing
`football.db` into the volume. On your machine `docker compose up --build` pulls the real `python:3.12-slim` and
installs the real connector.

### Not split (future work)

- The match engine, the divisions and the projections stay in the web app. Splitting them is the next step if a part
  needs to scale or deploy on its own (the engine is the heaviest).
- A production WSGI server (gunicorn or waitress) in place of Flask's development server in both images.
- If the services ever run on different machines: TLS between them, and a nonce or a shorter window against a replay
  inside the 300 s.
- The catalogue copy could follow an event from the web app instead of the fingerprint header.

## v6-C7d: the C7b fix, divisions A to E, growth, bot friendlies; My Team as home; Simulation, championships and email removed (build v6-C7d)

One build, three steps in this order: the C7b substitution-limit fix, chunk 7c (divisions and championships) without
its two-user challenges, and chunk 7d (My Team as home). The match engine's rules, the tactics, the lineup validation,
the squad rules and the Recruitment feature are unchanged. Schema 9 -> 10, nothing dropped.

### Step 1: the "Change a player" fix (substitution limit)

- **Bug:** from the second pause of a live match the option looked blocked (greyed, not-allowed cursor) at 2 of 5
  substitutions. Cause: confirming a decision disables the picker's lists and its Cancel button
  (`setChoicesDisabled(true)`) and nothing enabled them again, so every later pause opened a dead picker. A second,
  smaller cause: the server also closed the option when the bench was empty or no bench player fitted.
- **Fix:** a new pause starts with a fresh, usable picker (`live.js`: `openDialog` and `openPicker` enable the lists and
  Cancel); the option is closed **only** at `substitution_count >= 5` (`coaching.change_picker`), and then the button
  reads "Substitution limit reached: 5 of 5 used". An empty bench or no player of the line is shown inside the picker,
  and the pair is refused with its reason. Confirm stays disabled until "Take off" and "Bring on" are both chosen (and
  in the same line). The sixth substitution is refused by the server ("All 5 substitutions are used.", the API text
  the C7b tests pin) and by the engine.
- Tests (`tests/test_c7d.py`): enabled at 0, 2 and 4, disabled at 5 with the reason, the sixth refused; an empty bench
  or no player of the line below 5 keeps it open; the live pause offers it at 0, 2 and 4 and closes it at 5.

### Step 2: chunk 7c

**Part 1, championships removed.** The Championships tab and page, its routes, the custom flow, `championship_service.py`
and the season projection service (it served only championships) are gone; their routes answer 404 for every method.
The squad lock comes only from league membership (`in_league` checks `kind = 'league'`). Old rows stay in the database
and are hidden: their fixtures answer 404, the league and analysis views skip them, old championship messages stay in
League news as text without a link. `backend/projection.py` (a pure library) stays with its own tests.

**Part 2, divisions A to E** (`backend/divisions.py`, constants in `backend/config.py`). Rating = `squad_strength()`.
Measured with `tools/verification/divisions_measure.py` on 681 bot squads (the real clubs) and 600 sampled user squads
(random, even spending and stars-first, all valid 100M squads):

| Population | Teams | Mean | Range |
|---|---|---|---|
| bot squads | 681 | 70.10 (sd 5.05) | 56.9-87.6 |
| user squads | 600 | 66.55 (sd 1.05) | 64.2-68.5 |

Plain quintiles fail the gap (B-C 1.37, C-D 1.38), so the cut points are the most balanced ones on a 0.5 grid whose
every neighbour gap is at least 1.5 + 0.1:

| Division | From | Teams (both) | Average | Bots only | Bot average |
|---|---|---|---|---|---|
| A | 72.5 | 190 | 76.48 | 190 | 76.48 |
| B | 69.0 | 185 | 70.65 | 185 | 70.65 |
| C | 67.0 | 395 | 67.64 | 110 | 67.93 |
| D | 65.5 | 309 | 66.01 | 85 | 66.16 |
| E | below 65.5 | 202 | 64.10 | 111 | 63.42 |

Gaps, both populations: A-B 5.83, B-C 3.01, C-D 1.63, D-E 1.91; bots only: 5.83, 2.72, 1.78, 2.73 (all at least
`DIVISION_GAP` = 1.5). C is the largest because user squads bunch between 64 and 68.5: **a new 100M squad starts in C,
D or E; A and B are reached through growth.** Among user squads alone C-D is 1.57 and D-E 1.02 (they are close
together; the bots spread the divisions apart). A team exactly on a cut point is in the higher division.

Placement: on joining, and again at every new season (`new_season`), by the current rating. A move writes a message,
"Promoted to Division C: you move up from Division E to Division C (team rating 68.0)." or "Relegated to ...". Leagues
are named "Division B, League 2" and filled to 8. The league page shows the division letter with an arrow (up, down
or same since last season), the team rating, the league average and a Divisions card (band, average, title points);
My Team and Account show the division too. `season_records.division` is new; old rows keep their tier and are shown
as they were ("Pro tier"). **Bots** are real clubs with their real players: every new league draws its bots again
from the clubs inside its division's band (seeded by the league), so a Division A bot has Division A players. The
manager's squad is never re-drawn.

**Part 3, titles per division.** Points per title (GUESS): A 5, B 4, C 3, D 2, E 1. The trophy cabinet and the
Account page show e.g. "Division A titles: 1 (5 pts), Division C titles: 2 (6 pts), total 11 pts". Titles won in the
old tiers are listed apart ("before divisions: Elite 1"), without points. The "Elite champion" badge is now
"Division A champion" (old Elite titles do not give it); the other badges are unchanged.

**Part 4, growth and ageing** (`backend/growth.py`; simple rules of this project, not FIFA's): once per season at the
season end, change = age (21 and under +3.0, 22-25 +1.0, 26-29 0, 30-33 -1.0, 34-35 -2.0, 36+ -3.0) + performance
(+0.15 a league goal, +0.08 an assist, at most +2.0, nothing without a minute played) + division (+0.3 per division
above E), kept within 1-99; then the player is a year older. At 36 or more he may retire (15% at 36, +10% a year
over 36, one seeded draw): he leaves the squad, his bought price goes back to the budget (as a sale would, so the
squad can always be completed) and the saved lineup is cleared (as after any squad change), with a message. A
"Season development" message sums up the change. Value follows the rating through the unchanged pricing function.
**Players are shared between managers, so growth is stored per manager:** `squad_players.growth` and `.aged` (new
columns); the market's player row never changes, and a player sold goes back to the market at his market rating and
age. The engine reads the grown rating (`rating = overall / 10`); its formulas are unchanged. Bots do not grow.
(Replaced in v6-C8c: one player pool ages and grows for everyone, bots and the market included; see that section.)

**Part 5 (replaced), friendlies against bots only** (`backend/services/friendly_service.py`). A friendly is played
with the saved XI and tactics against a real club from any division (My Team: pick the division and the club), with a
fresh seed stored with it; the manager's team is at home. It is stored in `friendlies`, listed on My Team and in
Messages > Matches tagged "Friendly", and opens on the match report. It changes no table, title, division, rating or
growth. At most `FRIENDLY_PER_DAY` = 5 a day (UTC), checked again inside the write transaction (429 after that). No
route takes another manager as an opponent; there is no user-versus-user play.

**Part 6, migration 9 -> 10** (non-destructive): `season_records.division` (nullable), `squad_players.growth` and
`.aged` (default 0), the `friendlies` table. Nothing dropped. Row counts on a copy of a v9 database made and used by
the v6-C7b code (`tools/verification/upgrade_check.py --copy-of <file>`): all 26 tables equal, among them
season_records 1 -> 1, fantasy_leagues 3 -> 3, lineups 1 -> 1, championships 1 -> 1, championship rows 1 -> 1. Run
the same command on a copy of your own `football.db` before switching: it never changes the file you name.

### Step 3: chunk 7d

- **Simulation page removed**: `simulation.html` and `simulation.js` are deleted and answer "Not found" (a small page;
  the API keeps its JSON 404). `css/simulation.css` stays (other pages use it). Every match report is now
  `match.html?fixture=N` (league) or `match.html?friendly=ID`. A league result message keeps its stored link
  `simulation.html?fixture=N` (all old messages have it and the double-submission test pins it); the API adds `href`,
  the page it opens now (`match.html?fixture=N`), and every page follows `href`.
- **Where a signed-in manager lands** (`backend/services/play_service.py`, on `/` and `index.html`): no team yet (squad
  not complete, or no saved lineup) -> My Team; team made and a league match due -> straight to that match
  (`live.html?fixture=N`, which offers "Kick off live" or "Play instantly"); team made and nothing due -> My Team.
  Sign-in goes home. The logged-out start page is unchanged. (The squad rules say 16 players; "complete" means 16.)
- **Simulate** on My Team, below the squad summary: the due league match through the live flow, otherwise a friendly
  against a club of your own division. Disabled until the team is made, with the reason "Build your team first: a
  complete squad and a saved lineup". A fresh seed for every match, stored with it. Because the lineup editor lives on
  the League page, My Team has a "Save the best XI" button (formation of your choice) so the team can be made there.
- **Server rule**: `POST /api/matches/simulate` takes an empty body only and plays my team against a bot (400 for
  anything naming clubs, a formation, a referee, an engine or a seed; 401 when signed out). Routes changed or
  removed: `POST /api/matches/simulate` (changed), `GET /api/matches/simulate` (new: what Simulate would do), the
  championship and projection routes (removed, Step 2), `PUT /api/account/email` (removed). Kept read-only, no match
  can be played through them: `/api/meta`, `/api/teams`, `/api/teams/<id>/lineup`, `GET /api/matches`,
  `GET /api/matches/<id>`. Kept as before: the live match, league, fixture and Analysis routes.
- **Account**: club details and Sign out stay; the email section is replaced by the club's division, rating and titles.
  `backend/services/email.py` and its start-up call are deleted, and so are the email environment settings (the email
  back-end switch and the SMTP variables) from this README. Messages are in-app only.
- **Navbar**: Home, My Team, League, Recruitment, Analysis, Live Score, Articles, Messages, Account.
- **Tables to remove in a later build** (kept, unused): `email_settings`, `championships`, `projection_jobs`,
  `projections`, `projection_pairs`, and `matches` (old sandbox matches, read-only now).

### Tests

`python -m unittest discover -s tests -t .`: **269 tests, OK** (v6-C7b had 258). New: `tests/test_c7d.py` (Step 1, 4),
`tests/test_c7d_divisions.py` (Step 2, 23) and `tests/test_c7d_myteam.py` (Step 3, 14). After Step 1: 262 OK; after
Step 2: 267 OK; after Step 3: 268 OK; one more test came from the browser walk (a new season may join an open league
made before the last one; the arrow was missing, fixed). 30 tests were removed, each for a removed or replaced feature:

- Step 2, championships: `test_championships.ChampionshipFlow` (5: six-club round robin, odd count with byes, twenty
  clubs, validation and ownership, tier league alongside), `test_championships.DoubleSubmission.test_ten_play_next_requests_play_the_matchday_once`,
  `test_projection.Jobs` (5) and `test_projection.UpgradeToProjections` (1), `test_recruitment.Upgrade` (it made a
  championship with a projection and compared a rebuilt v7 file), `test_recruitment_6b.SquadFit.test_locked_by_a_league_and_by_an_unfinished_championship`
  (the championship lock is gone; replaced by the lock test in `test_c7d_divisions`).
- Step 2, replaced values: `test_manager.RoundRobin.test_tiers` (tiers -> divisions; the import line lost `tier_of`),
  `test_c7.SchemaNine` (pinned schema 9; replaced by the 8 -> 10 and 9 -> 10 upgrade tests),
  `test_c7.AppShell.test_every_page_has_the_same_shell_and_the_build_tag` (the old navbar and page count; replaced by
  the same checks with the new navbar in `test_c7d_myteam.AppShell`).
- Step 3: `test_data_and_api.Api` simulate, same seed, validation errors and pages served (4, the two-club sandbox and
  `/simulation.html`), `test_data_and_api.WholeDatabaseStress` (300 matches through the removed two-club route; the same
  300 matches and invariants now run through the service in `test_c7d_myteam.EngineStressWithoutTheSandbox`),
  `test_c7.EmailAdapter` (3) and `test_c7.EmailOptIn` (4) (replaced by one test: the email endpoint returns 404 and
  `email.py` is gone), `test_c7.StartScreen.test_logged_in_request_shows_the_dashboard` (replaced by the home routing).
- With them went the lines that only served them: the email import and sender set-up in `test_c7.WithApp`, its `NAV`
  list, `test_projection.WithDb` and `test_data_and_api.WithDatabase.sim`. No remaining test was edited.

### Browser checks (`tools/verification/walk_c7d.py`, 47 checks, all passed)

1 live match at 60': "Change a player" enabled at 1 of 5 (real pause) and 3 of 5 at the next one, whose picker is
usable (the bug); 0, 2 and 4 enabled and 5 disabled with "Substitution limit reached: 5 of 5 used". 2 a defender for a
defender: verdict and momentum; a defender for a midfielder refused in the picker and by the server with the same
words. 3 the change in the live report's decisions and Tactics impact and on `match.html`. 4 a new manager lands on
My Team (Simulate disabled with the reason); after joining a league, signing in goes straight to the next match.
5 Simulate plays a friendly against a Division E bot (seed stored); a friendly against Liverpool (Division A) leaves
the table unchanged; the opponent list is 681 bots. 6 Division B 70.6 v Division C 67.9; a better squad at the new
season: "Promoted to Division C ..." and the badge "Division C ↑". 7 every navbar as above; `simulation.html` and
`championships.html` show "Not found". 8 Account without email; Sign out works. 9 Messages, Recruitment (shortlist
name and row note), Tactics, League, Analysis, Live Score, Articles. `ui_audit.py` on 14 pages: 0 contrast failures,
no sideways scroll at 360 px, every Tab stop with the gold outline. The C7b checklist (`walk_c7b.py`) was rerun on the
Step 1 code: everything passes except its greyed-out check, which looks for the old wording ("All 5 substitutions are
used.") that Step 1 replaced, as asked, with "Substitution limit reached: 5 of 5 used".

### GUESS constants (v6-C7d, all in `backend/config.py`)

`DIVISION_CUTS` (measured), `DIVISION_GAP` 1.5, `DIVISION_TITLE_POINTS` A 5 ... E 1, `FRIENDLY_PER_DAY` 5, the growth
constants above (`GROW_*`, `DECLINE_*`, `GROW_PERF_CAP`, `DIVISION_GROWTH_STEP`, `RETIRE_*`).

### Diagram changes (v6-C7d)

`docs/uml_c7d.md`: the ER change (schema 10), the components added and removed, home routing and Simulate, season end
and new season.

## Chunk 7b: the shortlist note on the row, and "Change a player" in the live pause (build v6-C7b)

The match engine's rules, the squad rules, the lineup validation, the Recruitment scores and the email adapter are
unchanged, and so is the database (schema 9). There is no quiz feature in the code (no quiz page, route or table), so
the coach's change lives in the live pause, as the brief asks.

### Part A: the shortlist

- **The name opens the card.** This already worked in v6-C7: the shortlist name is a button that opens the same
  player card as the Players list, by click and by Enter. I checked it in the browser before changing anything, and
  `walk_c7b.py` checks it now. Unchanged.
- **The note on the row.** Each shortlist row has a Note field (up to 200 characters: the field stops at 200 and the
  server refuses more) and a Save button. It uses the existing `PUT /api/recruitment/shortlist/<player_id>`, the same
  route as the card's "Save note", so the row and the card always show the same note. "Note saved" appears under the
  field; the row is not redrawn, so the focus stays on Save. The note is shown as text, never as markup. It replaces
  the read-only "Note: ..." line.
- Signing is unchanged: Sign stays on the card.

### Part B: "Change a player"

At every live pause, after the assistant's options, **Change a player** opens a picker in the same pop-up:

- **Take off:** the starters on the pitch who are not sent off and not injured, with their spot and rating
  ("Right centre-back: J. MacKenzie (defender, 55)").
- **Bring on:** the whole bench with each player's line and rating. Once someone is chosen to come off, each choice
  shows its rating change ("+6") or "other line". Players who cannot come on are listed but disabled, with why
  (injured, already used).
- The pair shows its effect the way the other options do: "Defender: 55 -> 61 rating (+6); N. Smith plays in
  defence, at right centre-back."
- Nothing changes until **Confirm**. **Cancel** goes back to the options and sends nothing.

Rules (the server checks every one; the picker shows the same words at once):

1. **Same line only:** a defender for a defender, a midfielder for a midfielder, an attacker for an attacker, a
   goalkeeper only for a goalkeeper. Example: "Same line only: J. MacKenzie is a defender, so bring on a defender.
   M. Al Thani is a midfielder." Confirm stays disabled.
2. **The engine's limit of 5 substitutions** (its automatic and forced substitutions count too). At 5 the option is
   greyed out with "All 5 substitutions are used." It is also greyed out, with its reason, when nobody is left on the
   bench or nobody there plays the line of a player on the pitch.
3. Nobody already off (taken off earlier, or injured) goes off again or comes back on. A sent-off player can never be
   taken off or brought on.

How it is judged, applied and kept:

- **The same evaluator.** For that pause the change joins the assistant's options and is replayed with them (100 to
  300 replays per option, the same evaluation seeds). The coach sees the verdict (good, fair or poor), the momentum
  and the reason, as for any other call.
- **The engine's own substitution.** The change is a substitution decision, applied by `Match.apply_decision` ->
  `_decided_substitution` -> `substitute()`, which updates the bench, gives the new player the same spot and lane, and
  counts the substitution. The live service never writes the team state.
- **Recorded.** It goes into the live match's decision list with `players` (who came off and who came on, the spot,
  both ratings) and into one `tactical_decisions` row: `option_chosen = 'change'`, the pair in `options_offered`, and
  `followed_assistant = 0` (the assistant did not suggest it).
- **Compare-and-swap.** A second press for the same pause with the same two players returns the stored verdict and
  writes no new row. Another pair, or another option, for a decided pause is a 409.
- **The report.** The decision lists (live page, replay page, the Analysis page's live calls) show
  "Change: N. Smith on for J. MacKenzie" with its verdict. "Tactics impact" gets a line such as "Coach's change, 60':
  N. Smith on for J. MacKenzie (defender, rating 55 -> 55). From then on: 0-1; N. Smith played 30 minutes (0 goals,
  1 shot)." (✅ when the new player is rated at least as high, ⚠️ when lower).
- **"Fresh legs" is unchanged**, report included. The same seed and the same decisions still give the same match.
- One wording fix in the same pop-up: "Replaying the rest of the match 40 times" now says 100 to 300 times
  (`EVAL_RUNS_MIN` to `EVAL_RUNS_MAX`).

API: `POST /api/fixtures/<id>/live/decide` with
`{"option_id": "change", "minute": 60, "change": {"out": "J. MacKenzie", "in": "N. Smith"}}`. A paused match's
`pause.change` holds the picker: `available`, `reason`, `used`, `limit`, `off`, `on`.

**Limitation:** the engine finds players by name, so if two players in a team share a name, the picker cannot change
either of them ("Two players in your team are called ..."). "Fresh legs" has the same name lookup.

### Tests

`tests/test_c7b.py` (18 tests):

- **Shortlist:** a note saved from the row shows on the card and one saved from the card shows on the row (same
  note, trimmed as stored, line breaks kept); a note over 200 characters is refused and the old one is kept.
- **Rules, on the engine:**
  - Same line: a defender for a defender, a midfielder for a midfielder, an attacker for an attacker and a goalkeeper
    for a goalkeeper are allowed; a defender for a midfielder is refused, and so is a goalkeeper for anyone else.
  - The preview text.
  - Refused: a player already off, going off again or coming back on; an injured player, after the engine's own
    injury; a sent-off player, both ways.
  - Five real substitutions grey the option out; a sixth is refused here and by the engine itself.
  - The evaluator: the change scores exactly like an identical option under another id, with the same verdict and
    momentum.
  - The same seed and the same decisions give the same match.
  - The "Tactics impact" line.
- **Live API:**
  - The pause offers the picker, and the assistant's options are unchanged.
  - A same-line change is judged, stored (one log row, the pair in it) and applied (the engine's substitution event).
    The stored evaluation gives the same verdict again. At the next pause the player taken off is "already used".
  - Other-line, goalkeeper and incomplete requests are refused, and the match and the log are unchanged.
  - A second press returns the stored verdict with one row; another pair or option is a 409. Ten identical presses
    sent at the same moment (the compare-and-swap path) all get the same verdict, with one row.
  - The report, the stored result and the Analysis page list the change.
  - Five substitutions grey the option out and refuse the change.

One existing test was edited: `test_c7.AppShell` pins the build marker and now expects `v6-C7b`. Total: 258 tests
(240 + 18), all passing.

### Browser checks (`tools/verification/walk_c7b.py`, steps 1-5; step 6 is `walk_c7.py`, `walk_c2.py` and `walk_recruitment_6b.py`)

1. On the shortlist, clicking a name opens his card, and so does Enter on the focused name.
2. A note edited on the row shows "Note saved" and is still there after a reload. The card shows the same note, and a
   note saved on the card shows on the row. The field stops at 200 characters and the server refuses 201.
3. At the first pause from 60' on, "Change a player" opens the picker with focus on Take off. A defender for a
   defender shows the rating change and the line. Confirm gives the verdict and the momentum line, "Your decisions"
   and the commentary show the change, and with five substitutions used the option is greyed out with its reason.
4. Cancel goes back to the options and changes nothing. A defender for a midfielder is refused in the picker (Confirm
   disabled) and by the server with the same words.
5. The live report's decision list and "Tactics impact" show the change, and so does the replay page.
6. `walk_c7.py` (start page, messages, analysis, 360 px), `walk_c2.py` (tactics, the lineup pitch, a live match) and
   `walk_recruitment_6b.py` pass unchanged.

The walk plays its live match with a back three (3-4-3), which keeps two defenders on the bench, so a bench defender is
still free at 60' even if the engine has used one.

### Diagram changes (v6-C7b)

`docs/uml_c7b.md`: the classes "Change a player" adds, the sequence of a coach's change at a pause (Cancel, a refusal,
Confirm, compare-and-swap) and the change in the report.

## Chunk 7: app shell, start page, messages, season analysis and email (build v6-C7)

Presentation, navigation, messages and email only. The match engine, the tactics engine, the lineup logic, the squad
rules and Recruitment are unchanged: none of their code was edited, and their tests and the v6-C2 and Recruitment
browser walks pass unchanged.

### What v6-C2 had (and what changed because of it)

- `message.html`, `articles.html`, `lifescore.html` and `js/analysis.js` were empty files, so Messages, Articles and
  Live Score opened blank pages. Messages is built now (Part 2); Articles and Live Score are short "Coming soon" pages
  with the same shell, so no link leads to a blank page.
- No message was made when a live match paused. There is one now (group Live).
- There was no account page. `account.html` is new: club facts, Sign out, and the email settings.
- Users had no email address, so email needed a place to keep one: the `email_settings` table (schema 9, below).

### The look: kept

Unchanged: `--bg: #2b4158`, `--brand: #f9c23c`, `--brand-ink: #111`, `--nav-gradient`, `--card`, `--shadow`, Poppins,
rounded cards and gold primary buttons (a test checks the tokens). Class names are kept, so the existing scripts work.
What was polished:

- **One spacing scale.** `--space-1` to `--space-6` = 4, 8, 12, 16, 24, 32 px. Every padding, margin and gap in
  `style.css`, `manager.css`, `simulation.css` and in the pages' inline styles (368 values) uses a token now: the nearest
  step, ties to the larger one, under 2 px to 0, above 32 px to 32. A test refuses any other value. This includes the
  cards and lists around the tactics pitch, the scatter plot and the match report: their padding and gaps moved by
  4 px or less (the bottom padding of the page container `.sim-page` by 8). The drawings themselves (SVG sizes,
  positions, colours) are unchanged apart from the contrast fixes below.
- **Keyboard focus.** Every link, button, input, select, tab and scrollable panel shows a 2 px gold outline
  (`:focus-visible`, offset 2 px). Inputs and buttons on white cards also get a thin dark ring under it so the gold
  stays visible on white. The YouTube player on Analysis cannot be styled inside, so its box gets the gold outline while
  it has focus (`analysis.js`). "Skip to content" is the first Tab stop on every page.
- **Buttons.** One set of states for `.btn`, `.sim-btn`, `.mg-btn-secondary` and the small buttons: hover a little
  darker, pressed darker and 1 px down, disabled at 55% opacity with a not-allowed cursor.
- **Phone (360 px).** No sideways scroll on any page, the navbar collapses to the menu button, tables scroll inside
  their card.
- **Reduced motion.** With `prefers-reduced-motion: reduce`: no smooth scrolling (three scripts asked for it
  directly; they now leave it to the CSS), no toast slide, no hover lifts or bar animations.
- **Breakpoints.** The menu button shows below 1340 px (was 1280: the full row of 11 links, the Messages count and
  "Account" needs about 1,340 px). From 1340 to 1600 px the row is set tighter. Checked at every width from 320 to
  1920 px, signed in and signed out: no overflow, no second row, no sideways scroll. At 420 px and below the score line
  on the replay and live pages is smaller and long club names wrap (the replay scrolled sideways at 360 px before).

**Contrast fixes** (text against its background; AA needs 4.5:1, or 3:1 for large text). The palette is unchanged:
failing text got a darker shade of its own colour, or its badge a darker shade of the same hue.

| Element | Before | After |
|---|---|---|
| Form badge W (`.f-W`, white text) | background #16a34a, 3.30:1 | #15803d, 5.02:1 |
| Form badge D (`.f-D`, white text) | background #9ca3af, 2.54:1 | #6b7280, 4.83:1 |
| Role fit O on the lineup card (`.tc-fit.fit-ok`) | background #d97706, 3.19:1 | #b45309, 5.02:1 |
| Role fit G (`.tc-fit.fit-good`) | background #16a34a, 3.30:1 | #15803d, 5.02:1 |
| Elite tier badge (`.tier-Elite`, text on #f59e0b) | #78350f, 4.22:1 | #451a03, 6.97:1 |
| Challenger tier badge (`.tier-Challenger`, text on #fb923c) | #7c2d12, 4.14:1 | #431407, 6.92:1 |
| Score colon, replay and live (`.sim-colon`, large text) | opacity .35 (about #b2b2b2), 2.13:1 | opacity .6 (about #7a7a7a), 4.29:1 |
| Player name on the pitch (`.tc-player .name`, white on #2f8f4e = 4.07:1) | dark outline rgba(0,0,0,.55), 0.6 px | rgba(0,0,0,.85), 0.8 px: 18.7:1 against the outline |
| Role label on the pitch (`.tc-player .job`, #fde68a on #2f8f4e = 3.27:1) | dark outline rgba(0,0,0,.65), 0.5 px | rgba(0,0,0,.85), 0.7 px: 15:1 against the outline |
| Analysis heading and intro (#222 on the page background #2b4158) | 1.52:1 | white heading on the background, 10.5:1 |

As a precaution the hero overlay went from black at 55% to 65%, so text over the photo stays readable even over a white
patch (worst case 7.0:1 for white text, 5.6:1 for the start page's gold kicker), and input placeholders are #6b7280.

Measured with `tools/verification/ui_audit.py` (15 pages, real data, signed in; text over a gradient is checked
against its worst colour stop). v6-C2: 13 contrast findings (the 12 above, plus one the tool got wrong: the letter in a
player's gold dot was measured against the pitch; the tool now finds the dot behind it, 10.8:1); the replay page 376 px
wide at 360 px; and no gold focus outline on any page. v6-C7: 1,707 text elements, 0 below AA; 0 pages wider than
360 px; 785 Tab stops, all with the 2 px gold outline.

### App shell

All 14 pages share one navbar (same links, same order, `aria-current` on the page you are on), a "Skip to content"
link, `<main id="main">` and the footer with `Build v6-C7`. Signed in, the last link reads **Account** and Messages
shows the unread count; signed out it reads Sign in. The menu button has `aria-expanded` and `aria-controls`; Escape or
a click outside closes the menu and Escape gives focus back to the button.

### Part 1: start page

Signed out, `/` (and `/index.html`) shows `start.html`: what TacticalPulse is, the three things to do (build a squad,
pick a tactic, play a match) and two buttons, **Sign up** (`login.html#register`, focus in the club form's Username) and
**Log in** (`login.html#login`). Signed in, `/` shows the home page as before, and signing in still goes to the
league page (or My Team while the squad is incomplete). The server picks the page from the session; both answers are
sent with `Cache-Control: no-store` and `Vary: Cookie`, so the browser never shows the other one after signing in or
out.

### Part 2: messages in three groups

`message.html` has three tabs, each with its unread count: **Matches** (results), **Live** (a live match waiting for
your decision) and **League news** (season, league, championship and welcome messages). The group comes from the
existing `notifications.kind` (`result` -> Matches, `live` -> Live, everything else -> League news), so no column and
no migration were needed for it. Opening a message marks it read and goes where it points: the match report
(`simulation.html?fixture=ID`), the live pause (`live.html?fixture=ID&minute=M`), the league page, or My Team for the
welcome message. "Mark all as read" applies to the open tab. The tabs work with the arrow keys, Home and End, and the
open tab is kept in the address (`message.html?group=live`). The league page's message card links to "All messages".

Live pause messages: when a live match stops at a pause, one message is made for that pause ("Your live match against
Cork City is paused at 8' (0-0) and waits for your decision."), at most once even if the page is opened twice at the
same moment. It is marked read when you answer the pause or the match finishes.

New endpoints: `GET /api/messages?group=matches|live|news` (the group's newest 100 and every group's unread count),
`POST /api/messages/<id>/read`, `POST /api/messages/read` with `{"group": ...}`. Another manager's message is a 404.

### Part 3: the season on the Analysis page

`analysis.html` shows one league season of your club (a picker appears once you have two or more):

- tiles: final position (or position now), points, won-drawn-lost, goals for and against;
- **Results in order**: one box per matchday (W, D or L and the score), each opening its match report;
- **League position after each matchday** (a line, 1st at the top) and **Goals for and against, per match** (bars up
  for goals for, down for goals against): one chart per idea, drawn as plain SVG at the card's real width, with a
  tooltip on hover and a legend; each chart is named by its title and a one-line summary for screen readers;
- **Match by match, with the tactics you used**: matchday, opponent (v = home, at = away), result, position and points
  after the matchday, running goal totals, formation, the tactics at kickoff that differ from balanced (for example
  "high line, LB overlapping") and the live calls with their verdict. This table is also the charts' table view
  (the same numbers for keyboard and screen-reader users).

Everything comes from data the app already keeps: the position after each matchday is the league table's own ranking
(`standings_engine.rank`, same rules and tie-breaks) run on the matches played up to that matchday; formations come from
the stored match reports; tactics and live calls from the decision log (`tactical_decisions`). The only new arithmetic
is running totals. With no played league match the page shows "No season yet" and a link to the league; signed out it
asks you to sign in. The video section is kept (same playlist). Endpoint: `GET /api/analysis/season?league_id=` (404 for a
season that is not yours).

### Part 4: email (removed in v6-C7d)

v6-C7 added an email adapter (`backend/services/email.py`: a console sender by default, and an SMTP sender configured
from the environment), with opt-in boxes on the Account page. **v6-C7d removed email sending entirely**: the adapter,
its environment settings, its start-up log line, the Account page's email section and its endpoint are gone, and
messages are in-app only (Messages). The `email_settings` table stays in the database, unused, to be dropped in a later
build. See "v6-C7d" above.

### Database: schema 9

One new table, `email_settings` (user, address, the three yes/no choices, updated time), created by the upgrade with
`CREATE TABLE IF NOT EXISTS`; nothing else in the database changes, and everyone starts opted out. Checked three ways:

- `tests/test_c7.py` turns a new database back into a version-8 file and upgrades it: users, messages and players kept,
  nobody opted in, a second run changes nothing, the old account signs in.
- `tools/verification/upgrade_check.py`: the v6-C2 code makes and uses a database (a whole league season, a
  championship with a projection, a paused live match) and v6-C7 upgrades a copy: 25 tables with the same row count in
  every one, `email_settings` the only new table, every old message in a group, the analysis's last row equal to the
  league table, email off for everyone, and the paused live match resuming at the same minute with its Live message.
- The owner path: v6-C2's `run.py`, a coach plays two matches and leaves a live match paused, then `football.db` and
  `secret_key` are copied into v6-C7 and `run.py` started (results under "Browser checks").

### Tests

`tests/test_c7.py` (19 tests): the start screen (signed out gets the start page, signed in gets the home page, a
deleted account's old cookie gets the start page); messages (each group filters, the unread counts drop after opening
one and after "Mark all as read", another manager's message is a 404, the live pause message is made once, links to the
pause and is marked read when answered); analysis (the running table's last row equals the league table for a finished
season, every matchday's position equals the standings engine on the matches up to it; no season and another manager's
season); email (the console sender logs the message, the SMTP sender refuses to start without its settings and names
them without values, sends through a fake `smtplib` with STARTTLS and login); opt-in (nothing queued without opting in,
season-over and placed emails with the right content, nothing sent when the action is rolled back, the settings
validated); the schema 8 -> 9 upgrade; the app shell (14 pages, one navbar, the build tag, spacing tokens only, the
focus ring, reduced motion, no script forcing smooth scroll, the brand tokens unchanged).

Two existing tests were edited because they assumed nothing would come after schema 8, without weakening them:
`test_recruitment.Upgrade` turns a new database back into a real version-7 file by dropping the newer tables, and now
drops `email_settings` too (the file is still compared with the stored v6-C5b schema, and the upgraded file must now
have `email_settings`); `test_roles_c2.RoleAttributesUpgrade` checked `SCHEMA_VERSION == 8` to prove the role
attribute fill is not a migration, and now checks that the fill leaves the schema exactly as it was. Total: 240 tests
(221 + 19), all passing.

### Browser checks (`tools/verification/walk_c7.py`, steps 1-5; step 6 is `walk_c2.py` and `walk_recruitment_6b.py`)

Headless Chromium against `python run.py` from a clean unzip, on a database made by v6-C2 and copied over (the
owner's upgrade path). First the coach from v6-C2 signs in: squad, lineup, tactics, table and messages are as they
were, the live match left paused resumes at the same minute and now has its Live message, Analysis shows the two
matches with the table's position and points, and email is off. Then:

1. Signed out, `/` is the start page with the three steps; Sign up opens the club form and Log in the sign-in form,
   each with focus in Username; Tab reaches "Skip to content" first and Sign up with the 2 px gold outline.
2. Signing in goes to the league page as before; `/` then shows the home page; the footer reads `Build v6-C7`; the
   nav shows Account and the unread count.
3. Matches lists only results, each linking to its report; Live lists the paused match, linking to its pause; League
   news the season, league and welcome messages. Opening the live message opens the decision dialog and the Live count
   drops by one; opening a result opens its report and the Matches count drops by one; "Mark all as read" empties it.
4. After the whole season: the Analysis tiles and the last row of the running table show the same position and points
   as the league table; 14 matchdays in order; both charts drawn.
5. At 360 px: no sideways scroll on 16 pages and views; the menu opens and closes (tap, tap again, Escape).
6. `walk_c2.py` (tactics, roles, drag-and-drop, the live match with momentum and the report) and
   `walk_recruitment_6b.py` pass unchanged.

No page errors. `ui_audit.py` gives the contrast, phone and focus numbers above.

### Diagram changes (v6-C7)

`docs/uml_c7.md`: the ER change (`email_settings`), the email adapter's classes, the message-with-email sequence
(sent after commit), the live pause message, the start page decision and the season analysis sequence.

## Chunk 2: tactical roles and the drag-and-drop lineup (build v6-C2)

Two parts: **A**, tactical roles for every line (with their interactions, a rebalanced stopper and a momentum
threshold); **B**, the XI arranged by dragging players on the Tactics pitch. Everything that worked before is unchanged:
formation picker, Pick best XI, the lineup card, tactics, squad rules, the engine for the old settings, Recruitment.

### Part A: roles (what shipped)

Roles are **options, not commands**. A role changes the effect table (`EFFECTS` in `backend/tactics.py`) and, for
wingers, which action a player tries; his attributes decide how often it works. Each role has a fit (Good / OK / Poor)
from a role score built from attributes (`ROLE_SCORE_WEIGHTS` in `backend/services/attributes.py`), cut at the 66th and
33rd percentile of the players of that position, like the full-back fit. Fit scales the role's benefit and risk as
before, and a Poor fit in a flank role (full-back or winger) adds 15% of moves breaking down in that lane.

| Line | Roles (new in **bold**) | Who plays it | Shipped |
|---|---|---|---|
| Full-back | overlap, **underlap**, invert, stay in the back three | LB / RB (back four only, as before) | yes |
| Centre-back | **build-up, release a medium ball, clear long** (the ball-playing / stopper style stays) | the centre-backs | yes |
| Defensive midfielder (6/8) | **zonal or man marking; vertical pass, retain, long ball** | the central midfielders other than the 10 | yes |
| Creative midfielder (10) | **drift wide, stay central, free roam, join as third midfielder** | the central midfielder with the best score for the chosen role | yes |
| Winger | **dribble, early cross, accurate pass; wide or narrow** | LW / RW, else LM / RM (5-3-2 has none) | yes |
| Striker | out-and-out 9 (default), **false 9** | ST; with two strikers the better false 9 | yes |

All six lines shipped, built in the brief's order (winger and striker, centre-back, then 6/8 and 10).

- **A role outside its line is refused** (`Tactics.__post_init__`): `{"winger_left": "overlapping"}` gets a 400 with
  "'overlapping' is a left full-back role (defence), not a left winger role (attack)". A role the formation has no
  player for goes back to default (`for_formation`). "Join as third midfielder" exists only in 4-5-1, 3-5-2 and 4-4-2,
  which is how the app's three-number formations hold the 4-2-3-1, the 3-4-1-2 and the diamond.
- **Winger actions:** an attack down a winger's lane picks dribble, cross or pass by weight = 3x for the instructed
  action, x width (wide: crosses 1.5x; narrow: dribbles and passes 1.3x, crosses 0.6x), x (his score / 65)^1.5, so he
  still leans to what he is good at. Success = a + b x (score - 65) / 30 per action, kept within 25-95%. Measured on a
  test winger who passes well (pass score 84) and dribbles badly (50), 400 matches: told to dribble he dribbles in 47%
  of his actions (passes 34%) and 37% of his dribbles fail; told to pass, 7% of his passes fail.
- **Neutral is unchanged:** with every role on default the engine draws no new random number, so all old setups play
  exactly as before (see the balance lab below).
- **Pitch and card:** each slot with a role shows a tag (Overlap, Build-up, Retain, Wide, False 9, ...) and its fit
  letter; the other slots show their position. The card groups the settings by line (Defence, Midfield, Attack, Team).
- **Attributes:** the role scores need 8 attributes the database did not keep (crossing, finishing, long passing,
  vision, positioning, agility, composure, marking). `ensure_role_attributes` (`backend/db/database.py`) adds them at
  start-up to `players.attrs`, from the CSV matched on `sofifa_id`, once; existing keys stay, no column is added.

### Interactions (A2)

All in `INTERACTIONS` in `backend/tactics.py` (GUESS values). A collision shows a red **Roles collide** box on the
tactics card; a synergy shows a green **Roles combine** box. The match report's Tactics impact names each one
("Role clash: ..." / "Role combination: ..."), with what happened in that match.

| Pair | Kind | Effect |
|---|---|---|
| Overlapping full-back + wide winger, same side | collision | that side's crosses succeed 12 points less often, 8% of moves there break down, attacks there -10% |
| Overlapping full-back + narrow winger | synergy | attacks down that side +10%, chances +2% |
| Underlapping full-back + narrow winger | synergy | a +0.04 bonus to attacks through the middle |
| Inverted full-back + false 9 | collision | attacks through the middle +12%, down both flanks -12% |
| Build-up centre-backs + retaining 6/8 | synergy | +2 possession, 6% less counter risk through the middle |

Line matchup (`LINE_MATCHUPS`): "clear long" gets 1.6x its benefit against a high defensive line.

### Stopper rebalance (A3)

The brief measured the stopper as the best choice in about 34% of test states. On the 110 standard test states (the
v6-A2 "keep" states: 55 synthetic and 55 real-club pauses, `python -m backend.tactics_lab --runs 0 --pairs 0 --roles 55`)
I measured **45.5% before** (50 of 110, the v6-C6d code). Changes (`EFFECTS["cb_stopper"]`, old values kept in
`STOPPER_REBALANCE`): resistance +6% -> +3.5%; fouls +10% -> +15%; new risk +5% counter risk through the middle;
fit now from a stopper score (heading, strength, standing tackle, height) among centre-backs instead of the defensive
score among full-backs and centre-backs. **After: 17.3%** (19 of 110). No option is above the 25% cap
(`ROLE_SHARE_MAX`, GUESS):

| Best option in the 110 states | Before (v6-C6d) | After (v6-C2) |
|---|---|---|
| Stopper centre-backs | **50 (45.5%)** | 19 (17.3%) |
| Overlapping full-back | 12 (10.9%) | 20 (18.2%) |
| Low line | 10 (9.1%) | 18 (16.4%) |
| Protect the lead | 16 (14.5%) | 17 (15.5%) |
| Keep as is | 12 (10.9%) | 15 (13.6%) |
| High press | 1 (0.9%) | 6 (5.5%) |
| Medium press | 2 (1.8%) | 5 (4.5%) |
| High line | 2 (1.8%) | 3 (2.7%) |
| Inverted full-back | 1 (0.9%) | 2 (1.8%) |
| Low press | 1 (0.9%) | 2 (1.8%) |
| Push forward | 2 (1.8%) | 2 (1.8%) |
| Ball-playing centre-backs | 1 (0.9%) | 1 (0.9%) |

### Momentum only when the choice mattered (A4)

`MOMENTUM_MIN_GAP = 0.10` (GUESS, `backend/coaching.py`), in expected-points value. The good / fair / poor labels are
unchanged. A good call earns momentum only if it beats the **worst** option on offer by more than 0.10; a poor call
loses it only if it trails the **best** option by more than 0.10. When all options are within 0.10, any pick is a good
call and none moves momentum ("Good call. The options were close (best to worst 0.05 points), so confidence does not
change."). The brief's words ("the gap between the best and chosen option") fit the poor side directly; for a good call
the chosen option is the best one, so the gap that shows whether the choice mattered is the one to the worst option.
(The stricter reading, best vs runner-up, would leave momentum in only 15% of the standard states.) A poor call already
trails by more than 0.30 + one standard error, so the penalty side never falls under 0.10 in practice.
`DECISION_MOMENTUM_ENABLED`, `MOMENTUM_MAX` and `MOMENTUM_MINUTES` work as before (tested).

On the 110 standard states: 289 options were good calls; 102 of them (35%) earn momentum now (before: all of them).
Picking the best option earns momentum in 70 of 110 states (64%). The 2 poor calls both get the penalty.

### Balance lab (this sandbox; game mechanics, not realism claims)

- **Role shares:** the table above (largest share 18.2%, under the 25% cap).
- **Momentum per good call (Layer 2, 1,000 paired matches):** +0.036 expected points per good call at 60' (95% CI
  +/-0.035), -0.054 per poor call (+/-0.037); always good vs always poor: **+5.8 win-rate points** (+/-2.1). Identical
  on v6-C6d and v6-C2: the size and length of momentum did not change. What changed is how often a good call earns
  it (35% of good calls in the standard states), so the expected effect of an average good call is now about
  0.35 x 0.036 = +0.013 points.
- **Old setups unchanged:** the swing table (36 full-back/line/press setups x 3 squads x 5 bot styles, 20 seeds) gives
  identical output on v6-C6d and v6-C2.
- **Role swing** (`python -m backend.tactics_lab --runs 0 --pairs 0 --roles 0 --role-swing 400`): Everton, Wolves and
  Southampton (4-3-3) v Leicester in each of the 5 bot styles, 400 seeds each = 6,000 matches per setup, the same seeds
  for every setup. Neutral wins 31.4%. Win-rate change against neutral, percentage points (95% CI):

  | Setup | Change | Setup | Change |
  |---|---|---|---|
  | overlapping full-backs (old, for comparison) | -1.4 (1.6) | 10: drift wide | +1.8 (0.5) |
  | underlapping full-backs | +1.9 (1.6) | 10: stay central | +1.4 (0.4) |
  | stopper centre-backs (after A3) | +5.0 (1.6) | 10: free roam | +0.2 (1.6) |
  | centre-backs: build-up | -0.4 (1.6) | wingers: dribble | +4.8 (1.6) |
  | centre-backs: medium ball | +0.7 (0.5) | wingers: early cross | +2.5 (1.4) |
  | centre-backs: clear long | +3.8 (0.7) | wingers: accurate pass | +1.1 (1.4) |
  | 6/8: zonal marking | +3.1 (0.9) | wingers: wide | +3.5 (1.4) |
  | 6/8: man marking | +3.6 (1.6) | wingers: narrow | +4.6 (1.4) |
  | 6/8: vertical pass | +0.8 (1.6) | striker: false 9 | +0.8 (0.4) |
  | 6/8: retain | -0.5 (0.3) | | |
  | 6/8: long ball | +1.7 (0.5) | | |

  The pairs, and the share that is the interaction itself (the same pair played with that `INTERACTIONS` entry set to
  zero; `python -m tools.verification.interaction_split 400`, same seeds):

  | Pair | Pair | Without the interaction | Interaction itself |
  |---|---|---|---|
  | clash: overlapping FBs + wide wingers | +0.6 (1.6) | +4.9 (1.6) | **-4.3** (1.4) |
  | combo: overlapping FBs + narrow wingers | +6.7 (1.6) | +4.3 (1.6) | +2.4 (0.7) |
  | combo: underlapping FBs + narrow wingers | **+12.9** (1.7) | +9.0 (1.7) | +3.9 (0.6) |
  | clash: inverted FBs + false 9 | +7.2 (1.7) | +5.2 (1.7) | **+2.0** (0.6) |
  | combo: build-up CBs + retaining 6/8 | +0.1 (0.2) | - | - |

  What this shows, honestly: (1) almost every new role is a small net plus against these opponents (median about
  +1.8 points), so "balanced" is the weak choice here; (2) underlapping full-backs with narrow wingers is the strongest
  setup measured, +12.9, close to the +/-15 target of the swing table; (3) the inverted full-back + false 9 pair is
  warned about as a collision, as the brief lists it ("both central"), but its effect as specified ("stronger middle,
  weaker flanks") is a net +2.0 points, so the warning overstates the risk. These are GUESS values left for tuning (for
  example a larger flank penalty for that pair); this build does not change them.

### GUESS constants (v6-C2)

- `backend/services/attributes.py`: `ROLE_SCORE_WEIGHTS` (every role score).
- `backend/tactics.py`: the new `EFFECTS` entries and the rebalanced `cb_stopper`, `LINE_MATCHUPS`, `INTERACTIONS`,
  `ACTION_PREFERENCE`, `ACTION_WIDTH`, `ACTION_SKILL_PULL`, `ACTION_SUCCESS`, `ACTION_SUCCESS_RANGE`, `ACTION_BONUS`,
  `FALSE_NINE_BOX_PRESENCE`. `DEFAULT_ROLE_THRESHOLDS` are measured cut-offs (used only without a database).
- `backend/coaching.py`: `MOMENTUM_MIN_GAP`. `backend/tactics_lab.py`: `ROLE_SHARE_MAX`.

### Part B: drag-and-drop lineup on the Tactics pitch

- **Drag** a starter onto another starter to swap them, or onto a bench player (under the pitch) to swap him in.
  **Tap or click** one player, then another spot or bench player, for the same swap. **Keyboard:** Tab to a player,
  Enter, Tab to another, Enter (Escape cancels). Every spot has an accessible name such as "Left back, Smith,
  Left-back: overlapping, fit Good"; after a swap the Tab order follows the pitch again and focus stays on the player.
- **Only legal swaps:** a player can only take a spot of his own line. "W. Bondo is a midfielder and can't take a
  defender's spot (Left back): the 4-3-3 would lose its shape." The pitch snaps back.
- **Nothing changes until Save.** "Not saved yet" shows after a swap; **Save** uses the existing `PUT /api/lineup`,
  which validates again: `validate_lineup()` unchanged, then `formation.assign_in_order()` checks every player is in
  his own line (a midfielder in a defender's spot is a 400 and the old lineup stays). **Reset to auto** shows the
  automatic XI in the automatic spots (saved only with Save). A bench swap ticks the lineup card's boxes too.
- **Where the order is stored:** in the existing `lineups.starter_ids` column, no migration, schema still 8. A lineup
  saved from the pitch is stored as `{"slots": [11 ids in slot order]}`; a plain JSON list (every older lineup, Pick
  best XI, a formation change) keeps the automatic placement. A new shape was
  needed because the old list's order has no slot meaning: it is the order the boxes were ticked or the automatic
  pick's order, and the server placed players itself. Reading old lists as slot orders would have moved players in
  every saved lineup. The engine, the live match and the projections place a coach's players exactly as saved.

### Tests

`tests/test_roles_c2.py` (18 tests): a role outside its line refused (model and API); roles without a player go back
to default; a good passer told to dribble fails more often but still passes sometimes; neutral wingers draw nothing
new; the collision warning in the effects, the preview (the card) and the match report, by the engine and through the
API; momentum for near-equal options, clear good and poor calls, the threshold's edge, the switches; the balance lab's
role shares on the first 12 + 12 standard states (largest share 4 of 24; about a minute); same seed and decisions give
the same match with roles; the start-up attribute fill; slot order: a swap within a line round-trips through save,
load, the preview and the engine; a swap across lines is refused and the old lineup kept; a plain list keeps the
automatic placement. Total: 221 tests (the 203 existing ones unchanged, all passing).

### Browser checks (`tools/verification/walk_c2.py`, steps 1-7; step 8 is `walk_recruitment_6b.py`)

Run with headless Chromium against `python run.py` from a clean unzip, on a database made by v6-C6d and copied over
(the owner's upgrade path):

1. The saved XI shows; each slot shows its role (a tag such as Overlap / Build-up / Retain / Wide and the fit letter,
   or its position in the dot); every spot's accessible name reads like "Left back, J. MacKenzie, Left-back:
   overlapping, fit OK".
2. Overlapping left-back + wide left winger: a red "Roles collide" box on the card; build-up + retain: a green
   "Roles combine" box. Both stay after a reload.
3. Left back dragged onto left centre-back: swapped, "Not saved yet"; Save; after a reload the order is kept
   (`slot_order: true`).
4. A midfielder dragged onto the left back: "W. Bondo is a midfielder and can't take a defender's spot (Left back):
   the 4-3-3 would lose its shape." He snaps back; the pitch is the last saved state.
5. Keyboard only: Tab to the left back, Enter, Tab, Enter: swapped; focus stays on the moved player, the next Tab goes
   to the next spot on the pitch.
6. A bench defender tapped in at right back (the lineup card ticks him), then Reset to auto: the automatic XI in the
   automatic spots, not saved until Save; saved and reloaded.
7. Coach live ("Keep as is" at each pause): at 60' "Good call. The options were close (best to worst 0.05 points), so
   confidence does not change."; at 75' "Good call. The players respond: +22% attacking and defending momentum for 12
   minutes." The report's Tactics impact has "Role clash: Overlapping left-back and a wide left winger share the left
   lane: ... 1 move broke down where they got in each other's way." and "Role combination: Build-up centre-backs and a
   retaining 6/8: ...".
8. Recruitment, shortlist and signing: the 6B walkthrough passes unchanged.

Also on a 390 px touch screen: tap, tap swaps two centre-backs, and the page does not scroll sideways. No page errors.

### Diagram changes (v6-C2)

`docs/uml_c2.md`: class changes (Tactics, Effects, the tables, `verdict`, the lab), the winger action activity, the
momentum activity, the drag-and-save sequence and the pitch state diagram. No ER change.

## Fixes after chunk 6 (v6-C6c, v6-C6d)

- **v6-C6c:** built-in HTTP errors keep their own status code, so a wrong method is 405 and not 500.
  - The fix is an `HTTPException` handler in `backend/main.py`; it is tested in `tests/test_http_errors.py`.
  - The build marker lives in `backend/config.py` (server log, `/api/meta`) and in the `build-tag` line of 9 HTML
    pages (the footer). A build bump changes both.
- **v6-C6d, after the first live check:** the sync refused the live version `lqm-rf-20261113-1417`.
  - The reason shown was "225 rows have a model value that is not a positive finite number". These are the 225
    players without a club, which the live table leaves unscored and which have no app player.
  - The model values were checked for every row before the rows with no app player were skipped. Now those rows are
    counted and skipped first, as the brief says ("Count and skip them; this is not an error"), and the check covers
    the rows that become scores.
  - A bad model value for a player in the app still refuses the version, now reading "N rows for players in the app
    have a model value that is not a positive finite number".
  - The fixture now leaves its 225 clubless rows unscored too, like the live table. On the old sync code the updated
    tests reproduce the live refusal, word for word except for the example ids.

## Chunk 6B: scatter plot, player card, shortlist and signing (build v6-C6b)

Recruitment now has two tabs. **Players** is the 6A list with a scatter plot above it. **Shortlist** keeps the coach's
own list. A **player card** opens from a point on the plot or from any player name. Signing goes through the existing
squad rules and the existing `/api/squad/buy`.

### Scatter plot
- Market value across and model value up, both on log scales over one shared range, so the dashed "no gap" line is
  y = x. The shaded band is y = x(1 ± e), where e is the typical error at the stored `GAP_BAND_PERCENTILE` (80th
  percentile, saved with the version at sync; ±40% for the fixture). The plot uses the list's filters.
- **Drawn as plain SVG in `recruitment.js`: no Chart.js and no other library**, so there is nothing to vendor or pin, and
  colours, shapes, band and hit targets are fully under control.
- **Colour follows the cluster id, never its rank**, so a filter never repaints a cluster. Each cluster also has its own
  shape:

  | Cluster id | Colour | Shape |
  |---|---|---|
  | 0 | blue `#2a78d6` | circle |
  | 1 | yellow `#eda100` | square |
  | 2 | aqua `#1baf7a` | triangle |
  | 3 | magenta `#e87ba4` | diamond |
  | Unclustered | grey `#6b6a66` | small dot |

  The palette validator (all pairs, white surface) passes the four hues: lightness, chroma, and normal vision (worst
  pair ΔE 19.6). It warns on colour-blind separation (worst pair ΔE 6.1), which is allowed only with a second cue, so
  each cluster has its own shape. It also warns on contrast (three hues below 3:1), so every mark has a dark outline
  and the list below is the table view.

  The grey was darkened from `#8f8e89`, which sat at aqua's lightness (deutan ΔE 3.5). With `#6b6a66` no grey pair is
  among the worst, and it clears 3:1 on white.
- Above `SCATTER_MAX_POINTS` (3,000) the server sends a **deterministic sample**:
  - It always includes the players on the current list page and on the shortlist.
  - The rest are ordered by a fixed hash of the player id, so the same filters always give the same points.
  - The note reads "Showing 3,000 of 18,707 players: a fixed sample that always includes this page and your
    shortlist."
  - Players with no market price cannot sit on a log scale. The note counts them ("12 with no market price are not
    plotted").
- Hovering shows the nearest point within 14 px (name, both values, gap, cluster). A click opens the card of the same
  point. Shortlisted players have a thick outline.

### Player card (`GET /api/recruitment/players/<id>`)
- Market value, model value, gap, squad price, the list's sentence and the cluster name.
- Up to 5 similar players:
  - same cluster (unclustered players are compared with each other), same role, age within 2 years;
  - closest overall rating first, then name;
  - each opens its own card.
- **Squad fit**: the checks of `squad_service.buy()` moved, unchanged and in the same order, into
  `can_sign(conn, user_id, player_id)`. `buy()` calls it, and so does the card, so both give the same message.
  - The order is: locked, player not found, already in the squad, role full, 3 players from one club, budget, reserve
    for the empty places.
  - A test compares the card and the buy endpoint for every one of these.
- **Sign** calls `/api/squad/buy`. When signing is not possible the button is disabled, the reason is shown, and
  "Open My Team" links to the squad page (where a player can be sold or the lock is explained).
- **Add to shortlist** takes an optional note.

**Finding: an unfinished championship locks the squad, with the league message.**
- `in_league()` checks every league the coach belongs to that is not finished. A championship is stored as a league
  (`fantasy_leagues`, kind `championship`).
- So a championship that has been created, or is running, locks the squad with "Your squad is locked while you are in
  a league".
- Once the championship is finished, the lock is gone.
- All three states are covered by one test.
- I changed neither the rule nor its wording. Saying "league or championship" would be a product decision.

### Shortlist
- Endpoints, all for the signed-in coach only:
  - `GET /api/recruitment/shortlist` returns the items and a summary.
  - `POST /api/recruitment/shortlist {player_id, note}` returns 201 when added. If the player is already there it
    returns 200, changes nothing and keeps the first note.
  - `PUT /api/recruitment/shortlist/<id> {note}` changes the note.
  - `DELETE /api/recruitment/shortlist/<id>` removes the player.
- Another coach never sees the entry, and changing or removing it gets 404.
- Ten simultaneous adds make one row (threaded test, `UNIQUE(user_id, player_id)` + `INSERT OR IGNORE`).
- The note is at most 200 characters. It is stored as typed and always shown as text: the script never uses
  `innerHTML`, and a test checks that.
- The view has the list's columns plus the note and an "in your squad" mark. A player with no score in the current
  version stays, marked "no score in this version".
- The summary card shows:
  - the number of players (and how many are already in your squad);
  - the squad price of those not signed yet against the budget left (marked when it is more);
  - the combined model value gap in euros over the players that have both values.
- The tab is kept in the address (`#shortlist`), so a refresh stays on it.

### One change to signing
`buy()` now runs its checks and its write in one `BEGIN IMMEDIATE` transaction. A double click on Sign, or two tabs, are
handled one after the other, and the second gets the usual 409 message. Ten simultaneous buys of one player give one 200
and nine 409s: one squad row, charged once (threaded test). No rule changed.

**Not changed, for next:** `sell()` has the same pattern without the guard. Two simultaneous sells of one player
could both refund. I found this by reading the code and did not test it; it is outside this brief.

**Fixed outside the brief: a late live-coaching decision could decide the next pause.**

*What failed.* The existing test `test_v6a2.DecideRace.test_ten_different_requests_give_one_row_and_409s` failed in 2 of
3 full-suite runs of this build, with 2 decision rows instead of 1.
- It passed in 2 of 2 full-suite runs of v6-C5b, and in 20 + 20 repeated races outside the suite (v6-C5b and v6-C6b).
- The decide code is the same in both builds. Only the timing differs.

*Cause.* The request carried only `option_id`, not the pause it answers.
- A request that arrived after another request's decision was saved rebuilt the match at the *next* pause. If that
  option was offered again, it was applied there: a decision the coach never saw.
- The compare-and-swap and the unique index on (fixture, user, phase, minute) protect one pause, not this case.
- The page already blocks a double click within one tab, so for a coach this needed two tabs.

*Fix (v6-A2's single-flight rule, which this brief's rule 8 cites as the model).*
- `POST /api/fixtures/<id>/live/decide` takes an optional `minute`: the pause the choice answers. The live page now
  sends it.
- When that pause is no longer the current one, the answer is what a request for a decided pause gets: the stored
  verdict for the same option, or 409 for another.
- Without `minute` the behaviour is unchanged. `test_live` still sends no minute and passes.
- The race test now sends the minute, as the page does. The property it checks (ten different choices -> one row,
  the rest 409) is unchanged.
- A new deterministic test sends the late request after the decision was saved, one after the other. It checks:
  - another option gets 409 and the same option gets the same verdict;
  - no row is added and the next pause stays open;
  - a minute that is not a whole number gets 400.
- A whole live match coached through the page (`tools/verification/walk.py`): 3 pauses, 3 decisions all 200, the
  report, no JS errors.

### Fixed during the browser checks
- **An older answer could overwrite a newer one.** When two filter changes overlapped (for example "All players" and
  then a role) and the older answer arrived last, it replaced the list and wrote its filters back into the form (the
  role jumped back to "Any"), while the plot showed the newer choice.
  - 6B made this likely: the plot's request (about 136 ms for All players) runs on the same server.
  - Now each loader (list, plot, shortlist) keeps only its newest answer, and the answer to a shortlist change counts
    as newer than any read started before it.
  - Step 10 of `walk_recruitment_6b.py` reproduces the fault on the previous code (summary "18,719 players", form back
    to "Any", plot on Defender). It passes now: 6,131 players, Defender in the list, form, plot and address.
  - The same latent race is in v6-C6a's list, where it is less likely without the plot. v6-C6b replaces it.
- The player card sat in the top-left corner. The global `* { margin: 0 }` removed the dialog's centring; it is
  centred again (19 px each side at phone width) and scrolls inside itself, and Escape closes it.
- The "no gap" label has a white halo where it crosses points. Axis ticks read "€1M" (not "€1.0M"). The Unclustered
  grey was darkened (see above).

### Measured (this sandbox)

| What | Result |
|---|---|
| Scatter request, All players (18,707 plottable -> 3,000 points) | **136 ms** median in the browser (123-142, n=5); 142-199 ms in seven test-suite runs (the test client, under varying load) |
| Scatter request, Young talents (776 points, not sampled) | **44 ms** median (44-47, n=5) |
| Player card request (card, similar players, squad fit, shortlist entry) | **8 ms** median (8-10, n=5) |
| Drawing 3,000 points in Chromium | **13 ms** median (7-16, n=5) |
| Page open -> list and plot drawn (Young talents) | **448 ms** median (418-458, n=3) |

### GUESS constants (6B)
- `SCATTER_MAX_POINTS` 3,000 (brief start value; `backend/recruitment/service.py`).
- In `recruitment.js`:
  - plot width 300-960 px (`PLOT_W_MIN`/`PLOT_W_MAX`);
  - height = width × 0.58 within 250-460 px (`PLOT_ASPECT`, `PLOT_H_MIN`, `PLOT_H_MAX`);
  - ×1.35 room around the data on both axes (`PLOT_PAD`);
  - a 14 px hover and click target (`HIT_RADIUS_PX`).
- From the brief, not guesses: `SIMILAR_MAX` 5, `SIMILAR_AGE_GAP` 2, `NOTE_MAX` 200.

### Browser checks (`tools/verification/`)
- `walk_recruitment_6b.py` follows the brief's "Done when (6B)" list:
  1. Young talents;
  2. click a point and read the card;
  3. add to the shortlist with a note;
  4. sign with a new account and see My Team go 0 -> 1;
  5. the shortlist summary changes;
  6. a refresh keeps the tab;
  7. All players is sampled;
  8. a coach locked by an unfinished championship sees Sign disabled with the reason;
  9. at phone width (390 px) there is no sideways scrolling, with or without the card open;
  10. two overlapping filter changes where the older answers arrive last (held back 1.5 s inside the page) leave the
      list, form, plot and address on the newer choice. The script exits 1 if not.
- `walk_recruitment_update.py`: a new score version without one shortlisted player arrives. Check now shows the
  banner, Update keeps the shortlist, and that player is marked "no score in this version". The script appends to the
  CSV, so give it a work copy.
- Both need the fixture CSV generated first, and a server started with `tools/verification/serve.py`. The commands are
  in each script's docstring.

### Diagram changes (6B)
PlantUML is in `docs/uml_chunk6.md`.
- **Sequence (open a card and sign):** page -> card -> `can_sign` -> Sign -> `/api/squad/buy` -> `BEGIN IMMEDIATE`, the
  same checks, write -> card and shortlist reload.
- **Activity (squad fit):** the seven checks in their order, each with its message.
- **Activity (scatter points):** filtered set -> sample above 3,000 (page and shortlist always) -> SVG.
- **Class:** `squad_service.can_sign()`; new `RecruitmentService` and `store` methods.
- **ER:** no new table; `recruitment_shortlist` from 6A is now used.

## Chunk 6A: recruitment, read from Databricks (build v6-C6a)

**Recruitment page** (`recruitment.html`): the output of the owner's pretrained valuation model for every player, meaning
the market value, the model value and the gap between them, with server-side filters, two presets and paging. The app
**never trains or runs the model**. It reads the newest version of the Databricks table `recruitment_scores`, keeps a
local copy in SQLite, and offers an update when a newer version appears. Everything lives in `backend/recruitment/`
(`source`, `store`, `sync`, `service`). Nothing outside that package imports the Databricks connector, and the service's
public methods take and return plain values (no Flask objects).

### Set-up (names only; never put the values in a file)

| Variable | Meaning |
|---|---|
| `DATABRICKS_HOST` | the SQL warehouse's server hostname |
| `DATABRICKS_HTTP_PATH` | the warehouse's HTTP path |
| `DATABRICKS_TOKEN` | a personal access token that may read the table |
| `RECRUITMENT_TABLE` | optional; default `recruitment_scores` (`table`, `schema.table` or `catalog.schema.table`) |

The token is read only from the environment. It is never logged, returned by an endpoint, stored in the database or
written to a file. The page and the command line show the host masked (`dbc-****.cloud.databricks.com`). A terminal
opened before the variables were set does not see them, so open a new one.

### The live check (on the owner's Windows machine)
1. `pip install -r requirements-dev.txt` (v6-C8; adds `databricks-sql-connector>=3.0.0`; the app still starts without it).
2. `python -m recruitment.sync_cli --status` should report the remote version `lqm-rf-20261113-1417`.
3. `python -m recruitment.sync_cli` should print a summary close to: 18,944 rows read, 18,719 matched,
   225 skipped, 12 with no market price, about 2,053 unclustered, 0 anomalies.
4. `python run.py`, open Recruitment: the list appears with the version and "cross-validated model estimate" in the footer.
5. To see an update: run the export cell in Databricks again, then press **Check now**. The banner appears and **Update**
   loads the new version.

**I did not run this live path:** the sandbox has no network and no connector installed. Every Databricks code path was
run against a fake connector (see "Verified only with fakes" below).

### Without Databricks: `--from-file` and the fixture
- `python -m recruitment.sync_cli --from-file scores.csv` loads a CSV with the same 13 columns (for example an
  export of the table) through exactly the same validation and transaction. `--status` prints the local and remote
  versions. Exit codes: 0 synced, 1 refused or failed (the saved copy is kept), 2 a sync is already running.
- `python -m recruitment.fixture` writes `dataset/recruitment_scores_FIXTURE.csv`: **synthetic** scores (model
  value = market value x seeded noise, version `FIXTURE-synthetic-1`) for all 18,944 CSV ids, with every case of the
  real table (ids with no app player, market value 0 with Infinity and NaN gaps, unclustered goalkeepers, all four
  clusters). `--rows 1500` writes a small one with every case; `--append --version X --scored-at Y` adds a newer version;
  `--break truncate|bad_model|duplicate` adds a broken one that must be refused.
- Offline demo of the page: set `RECRUITMENT_SOURCE_FILE` to the CSV's path before `python -m recruitment` (v6-C8: the
  recruitment service; before v6-C8 `python run.py`), and the page reads the file instead of Databricks.

Fixture sync (command line, this sandbox): 18,944 rows read, 18,719 matched, 225 skipped (no app player), 12 with no
market price, 2,054 unclustered, 0 anomalies, 0 app players without a score, largest gap cross-check difference 0.0001
percentage points, typical model error median ±20.8% / 80th percentile ±39.8%, 0.13 s.

### Sync
- A background job with the projection pattern: `POST /api/recruitment/sync` starts it (202) or returns the running one;
  a partial unique index allows one running sync, so ten simultaneous starts create one job (threaded test).
  `GET /api/recruitment/sync` gives the stage (connecting, reading rows, saving), progress and rows read.
- The newest version is the greatest (`scored_at`, `model_version`). Rows are read with `WHERE model_version = ?` as a
  connector parameter (never string formatting). The table name is checked against
  `^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+){0,2}$` and each part is quoted. `use_cloud_fetch=False` and `fetchmany` mean no
  pyarrow and no Arrow fetch methods. The connector has no timeout, so every call runs in a worker thread with a deadline.
- **Refused** (the old copy stays, and the page says why) when: there are no rows, a column is missing, a `sofifa_id`
  appears twice, the model value of a player in the app is not a positive finite number, or fewer than 90% of the
  app's players get a score.
- Rows with no app player are counted and skipped **before any of their values is checked** (v6-C6d). The live table
  has no model value for the 225 players without a club. A market value of 0 (or not finite) means "no market price": the
  player is kept and never ranked, and his gap is `null`. The gap is computed in the app; the table's `value_gap_pct`
  is only a cross-check (largest difference in the summary).
- The new copy replaces the old one **in one transaction**, ended by a compare-and-swap of the job (running -> done). A
  refused or failed sync changes nothing, and the same version twice gives the same rows. Syncs left running by a
  stopped server are marked failed at the next start. Every attempt is kept in `recruitment_syncs`.
- **Typical model error** at sync: the median and the 80th percentile of |gap| over the rankable players, stored with
  the version.

### Status, banner and notices
`GET /api/recruitment/status` returns the local version (version, scored date, synced time, source, counts), the remote
state (`ok`, `not_configured`, `auth_failed`, `table_not_found`, `timeout`, `unreachable`, `error`), the remote version
when known, and `update_available`. The remote check has a 10 s deadline and is cached for 300 s (each check can wake
the warehouse); **Check now** bypasses the cache at most once every 15 s. `not_configured` names the missing variables,
never values. Connector errors are mapped to these categories. The browser gets a fixed message per category, and the
server log gets the details with the token, host and HTTP path removed.

The page opens at once from the local copy, and the status check runs after the first paint. The page shows:
- no saved copy: the first sync starts automatically, with its progress;
- a newer version: "New scores available: <version> (scored <date>)" with **Update**;
- an unreachable source: "Databricks could not be reached. Showing the saved copy from <date>." with **Retry**;
- no saved copy and not configured: which variables to set, and the `--from-file` alternative;
- a refused version: the reason, while the old copy stays.

The footer of every recruitment view, and the `meta` of every recruitment API response, carry the model version,
scored date, source and the label "cross-validated model estimate". 401 responses to signed-out requests carry only
the error.

### The list
`GET /api/recruitment/players` filters, sorts and pages (50) on the server: name, age, role, club, **Squad price** (the
app's 4.0-14.0M budget currency), **Market value** and **Model value** (euros from the table), gap % and cluster.
Players with no market price come last and read "no market price". The filters are role, max squad price (default:
the coach's budget left), age range, cluster, minimum market value, name search and positive gap; the outlier filter
appears only when a row has `is_anomaly` = 1 (none do today). The presets are **Young talents** (under 25, market value
over EUR 2,000,000, positive gap, sorted by gap; the default view) and **All players**. Above the list: "Typical model
error: ±X%". A gap smaller than that is marked "within model error", and each row has one plain sentence ("The model
values him 12% above his market price (typical error ±21%)."). The filters live in the address bar, so a refresh keeps
them.

### Measured (this sandbox)

| What | Result |
|---|---|
| Sync of the full-size fixture from the CSV file (18,944 rows: read, validate, match, save) | **0.20 s** (test, 6A), 0.26-0.30 s in the 6B test-suite runs; 0.13 s (command line, job timer) |
| Filtered list request, Young talents (API, 18,719 scored players) | **21-25 ms** (6A); 28-41 ms in the 6B test-suite runs (more load) |
| Page open in Chromium: list request -> rows drawn -> status request | rows drawn **283-340 ms** after navigation; status request 9-12 ms later |
| Page open while Databricks is unreachable (fake that fails after 2 s) | rows at **352-410 ms**, notice at 2.66-2.72 s (two runs) |

### GUESS constants
`MIN_MATCH_SHARE` 0.90 and `GAP_BAND_PERCENTILE` 80 (both from the brief); `STATUS_TIMEOUT_S` 10, `STATUS_CACHE_S` 300 and
`PAGE_SIZE` 50 (brief start values); `SYNC_TIMEOUT_S` 300 (deadline per read during a sync; a stopped warehouse can
take minutes to wake); `FETCH_BATCH` 5,000 rows per `fetchmany` (one progress update each); `EXPECTED_ROWS` 20,000 (progress
estimate for a first sync; afterwards the last row count is used). "Check now" at most once every 15 s is from the brief.

### Verified only with fakes, and not verified
- **Only with fakes:** connecting with the three variables, the version query and the parameterised read (a fake
  `connect` records the statements: `?` marker, the version passed as a parameter, `use_cloud_fetch=False`); value types
  as the connector returns them (Decimal, date/datetime, bool); the mapping of connector errors to categories (by error type and by
  message patterns I chose from typical HTTP, DNS and SQL errors, imitated by the fake); redaction (a fake token and host never
  appear in any response, log line or stored row).
- **Not verified:** the real connector and warehouse, the wake-up time of a stopped warehouse, the real table's column
  types, and whether real error messages match the patterns. If the live sync is refused, the reason quotes example
  `sofifa_id`s; `--status` and the server log show the category.

### Changes outside the package
Migration 7 -> 8 (new tables only; tested on a database made by build v6-C5b, see below); `prepare_database()` in
`main.py` (shared by `run.py` and the command line); the Recruitment page replaces the empty placeholder;
`requirements.txt` gains the connector; `test_odd_count_with_byes_runs_to_the_end` now also counts a bye on matchday 1
(the test, not the product, was wrong: it failed whenever the coach's club sat out matchday 1, about 1 run in 5; 20 of
20 runs pass now). No other product code for the rule-10 items was touched.

**Upgrade check with the real previous build** (`python -m tools.verification.upgrade_check <old tfa_website folder>`):
build v6-C5b's own code made a database (a coach who played a whole league season, and a coach with a championship,
matchday 1 played and a projection); build v6-C6a opened it: schema 7 -> 8, rows identical in all 21 tables, both coaches
log in, the finished league and its season record, the championship and the projection are read back. The suite's
upgrade test also checks that its version-7 file has exactly the schema of a file made by v6-C5b
(`tests/fixtures/schema_v6C5b.json`).

### Diagram changes (6A)
PlantUML for all four is in `docs/uml_chunk6.md`.
- **Sequence (open Recruitment):** page -> GET players (local copy) -> first paint -> GET status -> service -> cached
  answer or Databricks (deadline) -> banner / notice / automatic first sync.
- **Activity (sync):** single-flight start -> newest version -> read rows (parameter) -> validate (columns, duplicates,
  model values, empty) -> match (skip ids with no app player; "no market price") -> 90% rule -> typical error -> one
  transaction + compare-and-swap; refused or failed leaves the old copy.
- **State (sync job):** running (connecting -> reading -> saving) -> done | refused | failed (a restart turns running into failed).
- **ER:** `recruitment_scores` (one row per app player, FK players), `recruitment_versions`, `recruitment_syncs` (FK users,
  SET NULL), and `recruitment_shortlist` (created now, used in 6B; unique per user and player).

## Chunk 5B: season projection (build v6-C5b)

**Removed in v6-C7d** (with custom championships): the routes and the page are gone, the tables stay unused.

On a championship page, **"What will happen in the rest of the season?"** gives each club's chance of the title, of a
top-N place and of a bottom-M place (95% Wilson intervals drawn as thin lines), its expected points and expected final
position, and how its title chance changed since the projection of an earlier matchday (for example 74% -> 64%).

**Algorithm** (`backend/projection.py`, pure):
1. *Pair distributions:* every remaining (home, away) pairing is simulated `PAIR_RUNS` (60) times with the real engine's
   fast path (`engine.simulate_score`: no commentary, a cheap per-player clone instead of a deep copy; 1.4x faster and
   tested to give exactly the same scores as the full engine). Seeds come from (championship, home, away, run), so
   the same pairing always gets the same sample (common random numbers) and results are reproducible.
2. *Season runs:* `PROJECTION_RUNS` (1,000) times, each remaining fixture draws one score from its pairing's sample and
   the final table is ranked with the championship's own points and tie-breakers (the shared standings engine).
3. *Counts:* title, top N (default 4), bottom M (default 3) - clamped to half the clubs for small championships -
   expected points and position; probabilities with Wilson 95% intervals; the number of runs is shown.
Running the full engine for every fixture of every season would be 1,000 x 190 = 190,000 matches for 20 clubs at
mid-season; sampling per pairing costs 190 x 60 = 11,400 matches plus cheap table rankings.

**Jobs:** `POST /api/championships/<id>/projection` starts a background job (202), `GET` returns progress and the
result, `POST .../projection/cancel` cancels. The same championship state (played fixtures) and settings return the
saved projection instead of a new job; a partial unique index allows one running job per championship, so two
simultaneous starts create one job (threaded test). A result is saved only by the job's final compare-and-swap
(running -> done), so a cancelled job never leaves a partial result; jobs left running by a stopped server are marked
failed at the next start. "Re-run" asks for an independent second estimate (a new seed) at the same matchday.

**Cache:** score samples are kept per pairing in `projection_pairs`, keyed by a signature of both clubs' lineups and
tactics and the engine settings. After another matchday nearly every pairing is reused; when the coach changes the
lineup or tactics, only the pairings involving the coach's club are simulated again (tested).

**Persistence:** each finished projection is saved in `projections` (championship, matchday, played fixtures, created
time, settings, result JSON, seconds) for the Analysis page later.

**Measured** (`python -m tools.verification.projection_timing 8 20`, home and away, at mid-season, this sandbox):

| championship | remaining fixtures | first projection | target | re-run after one more matchday |
|---|---|---|---|---|
| 8 clubs | 28 (1,680 simulated matches) | **2.9 s** | about 30 s | **0.11 s** (all pairings cached) |
| 20 clubs | 190 (11,400 simulated matches) | **20.0 s**, 40 progress updates | about 2 min | **0.45 s** |

**GUESS constants:** `PAIR_RUNS` 60, `PROJECTION_RUNS` 1,000 (both start values from the brief, kept because the
targets are met with room to spare), top N 4 / bottom M 3 (brief defaults, clamped to half the clubs),
`CHECK_EVERY` 25 season runs between progress updates and cancel checks, `PAIR_SHARE` 0.85 of the progress bar for the
pair simulations. Chart.js is not used: plain CSS bars show probability and interval more compactly than a chart.

**Known limits:** fixtures are drawn independently (no form, fatigue or injuries carried between matches); the coach's
current lineup and tactics are assumed for every remaining match; the worker is a thread inside the web server (one
running job per championship; a restart fails the running job); old cache rows are not cleaned up.

### Diagram changes (5B)
- **Sequence (projection):** page -> POST projection -> cached result? / running job? / insert job (unique index) ->
  thread: pair samples (cache or fast engine) -> season runs (rank with the rules) -> compare-and-swap save -> page polls
  GET (progress) -> result; cancel -> job cancelled, worker stops, nothing saved.
- **Activity (projection):** load state -> per remaining pairing: cached sample or simulate PAIR_RUNS -> repeat
  PROJECTION_RUNS: draw a score per fixture, rank, count -> probabilities + Wilson intervals -> save.
- **State (job):** running -> done | cancelled | failed (a restart turns running into failed).
- **ER:** new tables `projection_jobs`, `projections`, `projection_pairs` (all keyed by championship).

## Chunk 5A: custom championships (build v6-C5a)

**Removed in v6-C7d** (with custom championships): the routes and the page are gone, the tables stay unused.

**Championships page** (`championships.html`): a coach creates a round-robin with their own club and 3-19 real clubs
(a whole league from the dataset, or clubs picked one by one), single or double round-robin, custom points for a
win/draw/loss and an ordered list of tie-breakers. The page shows the table (top and bottom places coloured), the
fixtures by matchday, and a "Play matchday N" button; the coach's match can also be coached live.

**Design decision: reuse the league tables.** A championship is a `fantasy_leagues` row with `kind = 'championship'`
plus a `championships` row holding its rules (legs, points, tie-breakers, scheduler seed); clubs are `league_members`
and matches are `fixtures`. So instant play, live coaching, replays and notifications work on championship fixtures
without any copy of that code. Every tier-league query now filters `kind = 'league'`, so the tier flow cannot see a
championship (tested). Status: `open` (shown as setup) -> `active` -> `finished`.

**Standings engine** (`backend/standings_engine.py`, pure, shared by tier leagues and championships): points first,
then the chosen tie-breakers (goal difference, goals scored, head-to-head points, head-to-head goal difference, wins),
then name. Head-to-head uses a mini-table of only the teams still tied; whenever a criterion splits a tie, each smaller
group is ranked again with the full order, so head-to-head is recomputed among the remaining teams. Tier leagues use
`LEAGUE_RULES` (3/1/0, goal difference, goals scored, name), identical to before (a test compares 200 random tables).

**Scheduler** (`backend/scheduler.py`, pure function of teams, legs and seed): circle method with the canonical
orientation (de Werra), which gives every team at most one break, so nobody ever plays more than 2 home or 2 away
games in a row; a bye for odd counts; the second leg mirrors the first with venues reversed; a repair pass and
`validate()` (each pair once per leg, one game per team per matchday, streaks, mirroring) run before anything is saved.
Measured: 680 schedules (4-20 clubs, 1-2 legs, 20 seeds) all valid; 20 clubs home and away = 380 fixtures, 38 matchdays,
19 home games each, **1.0 ms**.

**Double submission is safe everywhere.** Storing a result is a compare-and-swap (`UPDATE fixtures ... WHERE status =
'scheduled'`), done in the same transaction as the decision log and the notification, so a double click or two tabs can
never create two results or two notifications. `POST /api/fixtures/<id>/play` on an already played fixture of yours now
returns the stored result (200) instead of 409. `POST /api/championships/<id>/play-next` takes the matchday the page
shows: an already played matchday returns the current state, a future one is refused. Tested with 10 concurrent
requests on both endpoints (this race also existed in the tier leagues before; it is fixed there too).

**Endpoints:** `GET /api/championships`, `POST /api/championships/preview`, `POST /api/championships`,
`GET /api/championships/<id>`, `POST /api/championships/<id>/start`, `POST /api/championships/<id>/play-next`.

**GUESS constants:** coloured zones (`championship_service.zones`): top 1 / bottom 1 below 8 clubs, 2/2 below 12, 4/3
from 12; `REPAIR_LIMIT` 10,000 venue flips (never needed in tests).

**Not in this codebase:** the chunk brief mentions promotion and trophies; v6-A2 has tier leagues, season records and
honours but no promotion/relegation or trophy table, so "trophies survive" is tested as season records and honours.

### Diagram changes (5A)
- **State (championship):** setup (`open`) -> active (start) -> finished (last fixture stored); play-next only in active.
- **Activity (scheduler):** shuffle teams with the seed -> add a bye if odd -> canonical circle rounds -> repair streaks
  (safety net) -> mirror for the second leg -> validate -> save, or raise `ScheduleError`.
- **Sequence (play matchday):** page -> play-next(matchday) -> compare with the next matchday -> coach's fixture via
  `play_or_stored` (or the bye path) -> simulate -> compare-and-swap store + notification -> bot fixtures of the matchday ->
  finish check -> view.
- **ER:** `fantasy_leagues.kind`, new table `championships` (1:1 with `fantasy_leagues`).

## v6-A2: fixes from testing (build v6-A2)

**1. One decision per pause.** `LiveService.decide()` evaluates without holding a lock, then does one short
compare-and-swap (`UPDATE live_matches ... WHERE decisions = <what was read>`) and inserts the log row in the same
transaction. A second request for the same pause gets the stored verdict (same option, 200) or 409 (different option).
A unique index on `tactical_decisions(fixture_id, user_id, phase, minute)` blocks duplicates; on start, `migrate()`
deletes old duplicates (keeps the lowest id) before creating it. Tested with 10 concurrent requests (same and
different options) and with `tools/verification/probe.py` against a running server: 1 row per pause, no 500s.

**2. Verdicts you can trust.** Each option is replayed 100 times (`EVAL_RUNS_MIN`), and in blocks of 50 up to 300
(`EVAL_RUNS_MAX`) while the call is within 2 standard errors of a margin. Replay k of an option always uses the same
seed, so adding replays never changes earlier ones. "Poor" needs the gap to the best option to clear 0.30 by more than
one standard error; "good" needs it within 0.10 and not significantly worse than the best; otherwise "fair". Measured
with `python -m tools.verification.noise2` (45 states: 30 synthetic, 15 real club squads; 600-replay reference):

| | v6A (40 replays) | v6-A2 | target |
|---|---|---|---|
| verdict agrees with the reference | 54% | **87.8%** (synthetic 85.8%, clubs 91.7%) | >= 80% |
| good <-> poor flips | 6% (5/84) | **0%** (0/180) | <= 1% |
| best option agrees with the reference | 75% (21/28) | **60%** (27/45) | >= 90% **not met** |
| decision time, median / 95th percentile | - | **1.10 s / 2.75 s** | about 3 s |

Every one of the 18 best-option disagreements is a statistical tie at 600 replays (the two options are within 2
standard errors), so the target cannot be met at an affordable number of replays. Also adding replays until the best
and the runner-up separate (`RESOLVE_BEST`) doubled the time (median 2.3 s, 95th percentile 3.6 s) and did not change
a single verdict, so it is off. The reason text says how close a choice was ("practically as good as the best option
(within about 0.02 points)") instead of calling another option clearly better.

**3. Momentum you can feel.** `MOMENTUM_STRENGTH` 0.22 for `MOMENTUM_MINUTES` 12, applied to attack and defence
(`MOMENTUM_BOTH_WAYS`: a good call means more chances for you and fewer for them). Paired matches, same random future
in every variant (`python -m tools.verification.mom2`, 2,000 pairs per setting, synthetic squads):

| setting | one good call | one poor call | always good vs always poor coach |
|---|---|---|---|
| 0.12, 10 min, attack only (v6A) | +0.017 pts (+/-0.013) | -0.013 | +2.5 win pts (+/-0.9) |
| 0.25, 15 min, attack + defence | +0.079 | -0.086 | +10.5 (+/-1.7) |
| 0.25, 15 min, attack only | +0.040 | -0.040 | +7.0 (+/-1.5) |
| 0.20, 15 min, attack + defence | +0.060 | -0.071 | +8.5 (+/-1.6) |
| 0.17, 15 min, attack + defence | +0.049 | -0.068 | +7.4 (+/-1.5) |
| 0.18, 12 min, attack + defence | +0.043 | -0.060 | +6.3 (+/-1.5) |
| 0.20, 12 min, attack + defence | +0.048 | -0.068 | +7.0 (+/-1.6) |
| **0.22, 12 min, attack + defence (chosen)** | **+0.052 (+/-0.027)** | **-0.070** | **+7.3 (+/-1.6)** |

Real squads (`python -m backend.tactics_lab --runs 0 --pairs 2000`, Everton v Leicester, counter-attack / high press):
one good call **+0.038 points (+/-0.025)**, one poor call **-0.044 (+/-0.023)**, always good vs always poor **+5.5 win
points (+/-1.5)**. The coach gap is inside the 4-8 target on both; a single good call reaches +0.05 on synthetic squads
but not on the real ones. Raising the strength would push the synthetic coach gap above 8 and towards the smallest
tactic swings (6 points), so it was left here. "Keep as is" is the best option in 11% of 110 states (12/110); a
centre-back style change is best in 46% (51/110), which looks like a balance issue for a later sprint.

**4. Three real choices at every pause.** Candidates: every other pressing level and line height, overlapping and
inverting the best-suited full-back, both full-backs staying back, centre-back style (back four only), push forward
when behind, protect the lead when ahead, tuck in after counters, and an upgrade substitution. They are ranked by a
cheap heuristic (preview effect size weighted by the score and counters, no replays), the best per lever first, and
the top 3 are shown besides "Keep as is". Over 200 pause states (`python -m tools.verification.options`): 3+ options in
**100%** of 4-3-3, 4-4-2, 4-5-1 and 3-5-2 pauses; if a pause ever has fewer, the pop-up says why.

**GUESS constants added or changed:** `EVAL_RUNS_MIN` 100, `EVAL_RUNS_MAX` 300, `EVAL_BLOCK` 50, `RESOLVE_BEST` off,
`MOMENTUM_STRENGTH` 0.22, `MOMENTUM_MINUTES` 12, `MOMENTUM_BOTH_WAYS` on, `OPTIONS_SHOWN` 3, `SITUATION_BONUS` 0.05.
Unchanged: `GOOD_CALL_MARGIN` 0.10, `POOR_CALL_MARGIN` 0.30, `GOAL_DIFF_WEIGHT` 0.15, `MIN_PROMPT_GAP` 8.

### Diagram changes (v6-A2)
- **Sequence (decide):** browser -> decide -> rebuild to pause -> options -> adaptive evaluate (no lock) -> verdict ->
  compare-and-swap UPDATE live_matches (+ INSERT log row, one transaction) -> on a lost swap: re-read, same option ->
  stored verdict (200), different option -> 409.
- **Class (evaluator):** `coaching.evaluate(match, side, options, runs=None, chosen=None, cache=None)` with
  `_replay` (prefix-stable seeds), `_summary` (paired gaps and standard errors), `_borderline`; `verdict` is noise-aware.
- **Class (options generator):** `options_for` builds candidates per lever (press, line, fullbacks, cbs, situational,
  sub), ranks with `_heuristic`, picks one per lever then fills to 3, adds `why_fewer` when needed.
- **ER:** unique index `idx_decisions_one_per_pause` on `tactical_decisions(fixture_id, user_id, phase, minute)`.

## v6, slice A: live coaching and decision quality (build v6-A)

On a league fixture choose **Play instantly** or **Coach live** (`live.html?fixture=<id>`). The match pauses at 60', 75'
and right after you concede (at most 4 pauses, at least 8 minutes apart). The assistant manager offers "Keep as is" plus
3 distinct, legal changes (see v6-A2 below), each with a preview line from the same effect function the engine uses.

- **Layer 1 (direct effect):** the decision changes the match from that minute on; past minutes never change.
- **Layer 2 (decision quality):** `backend/coaching.py` replays the rest of the match for every option from the paused
  state (100 to 300 times, see v6-A2), on evaluation seeds derived from (match seed, minute, run) - never the real
  match's future - and the same seeds for every option (common random numbers). Value = expected points + 0.15 x
  expected goal difference. A good call gives decision momentum, a poor call takes it away (numbers below). Momentum is
  a game mechanic (confidence), not a claim of realism; switch it off with `DECISION_MOMENTUM_ENABLED`.
- **Stateless server:** `live_matches` stores the seed, a snapshot of both sides and the decisions; each request replays
  to the current pause, so a refresh resumes exactly and responses never contain later events. Only the coach who
  started can see or decide; instant play is blocked while live; an untouched match finishes itself with "keep as is"
  after 30 minutes. Endpoints: `POST /api/fixtures/<id>/live/start`, `GET /api/fixtures/<id>/live`,
  `POST /api/fixtures/<id>/live/decide` `{option_id, minute}` (`minute`: the pause the choice answers; optional, the page
  sends it, since 6B; v6-C7b adds `option_id: "change"` with `change: {out, in}`, see chunk 7b).
- **Decision log:** every pre-match setup and live decision goes to `tactical_decisions` (options, choice, evaluation,
  momentum, W/D/L outcome). Schema 5 adds `live_matches.setup`, `tactical_decisions.evaluation/momentum` in place.
- **Balance lab:** `python -m backend.tactics_lab` (36 setups x 3 squads x 5 bot styles, best/worst chosen on one seed
  set and measured on another to avoid the winner's curse):

  | Opponent style | Neutral win | Best above neutral | Worst below neutral |
  |---|---|---|---|
  | Park the bus | 25% | +11 | +1 (noise) |
  | High press | 39% | +9 | -10 |
  | Possession | 28% | +6 | -5 |
  | Wing play | 51% | 0 | -15 |
  | Counter-attack | 30% | +2 | -13 |

  Before tuning (same method) the worst setups fell 15-16 points below neutral and most upside was selection noise.
  Changes: `COUNTER_RATE` 0.08 -> 0.055 with `COUNTER_MAX_PER_MINUTE` 0.10, high-line exposure 0.12 -> 0.08,
  low-line resistance 0.07 -> 0.05, low-press resistance 0.03 -> 0.02, `LANE_QUALITY` 0.12 -> 0.20, high-press chances
  0.08 -> 0.10. Neutral calibration unchanged (error 1.4). (The earlier "+2 win points" Layer 2 figure came from 30
  coached matches per case, far too few to detect anything; it is replaced by the paired measurement in v6-A2.)

### Diagram changes for the report
- **Class:** new `coaching` module (next_pause, options_for, evaluate, verdict), `LiveService`, `Match.momentum` +
  `apply_decision` (tactics / substitution / momentum), `tactics_lab`.
- **Sequence:** live coaching: browser -> start -> replay to pause -> options -> decide -> evaluate (K replays per option)
  -> verdict + momentum -> continue -> finish -> store result like an instant match.
- **State (live match):** running(paused) -> deciding -> running -> finished, or abandoned (timeout, auto keep-as-is).
- **Activity:** coach flow at a pause (read situation, compare previews, choose, see verdict, continue).
- **ER:** schema 5: `live_matches.setup`, `tactical_decisions.evaluation`, `tactical_decisions.momentum`.

## Sprint 5, slice 1: tactics that count (build v5-slice1)

On the League page the **Tactics** card sits next to the lineup: formation, left/right full-back role (Overlapping,
Inverted, Stay back to form a back three; back four only), centre-back style, defensive line and pressing.

- **Pitch view** with fit rings (G/O/P) and role arrows; tap a player to see why he fits (e.g. "Sprint 35, acceleration 38").
- **Preview lines** and a **before/after toast** come from `compute_effects` in `backend/tactics.py`, the same function
  the engine uses. Fit scales each bet: Good = 100% of the benefit and 50% of the risk, OK = 60% / 100%,
  Poor = 20% / 150% plus 15% of moves on that flank breaking down.
- **Matchups** against the opponent's style (`MATCHUPS` table), a **zone map** (left/centre/right advantage) and a
  **scout report** for the next opponent. Computer-run clubs have a style from their id (park the bus, high press,
  possession, wing play, counter-attack) and play its formation.
- **Engine**: attacks choose a lane, exposed flanks invite a new counter-attack event, and events a tactic changed are
  tagged; the match report and the replay page show a **Tactics impact** section built from those tags.
- Neutral tactics keep the calibration (error vs targets 1.4). On the same squad the best and worst setup differ by
  16-23 points of win rate (sanity range 8-25; full balancing comes in slice 3).
- New endpoints: `POST /api/tactics/preview`, `GET /api/fixtures/<id>/scout`; `PUT /api/lineup` accepts `tactics`.

## Manager mode

1. **Sign in / create a club** (`login.html`). Passwords are stored as salted hashes. "Keep me signed in" keeps the session for 30 days.
2. **Build your squad** (`squad.html`): 16 players (2 GK, 5 DEF, 5 MID, 4 ATT), at most 3 from one real club, 100.0M budget.
   Like Fantasy Premier League, the same player can be in many managers' squads. A purchase is refused if it would leave
   too little money to fill the remaining places. Selling is free until you join a league.
3. **Join a league** (`league.html`): you are placed with managers of a similar squad strength (tiers: Elite >= 70,
   Pro >= 67, Challenger). Any member can start the season; empty places are filled with real clubs of similar strength
   run by the computer. A double round-robin gives 14 matchdays.
4. **Lineup and Play**: pick a formation and your XI (or "Pick best XI"), then press **Play match**. Either manager can
   play a match between two people. Computer-v-computer matches of that matchday are played at the same time.
5. **After the match**: the table (3 points a win, 1 a draw; then goal difference, goals scored) and both managers'
   notifications update. Every match can be watched again (`simulation.html?fixture=<id>`).
6. **Season end**: your final position is saved (`season_records`) and shown in the **Trophy cabinet** on the league page
   (titles, best finish, win rate, achievements, past seasons). Your squad unlocks so you can change it, then
   **Start next season** places you in a new league of your level.

Upgrading: a database from the previous version is upgraded in place on start (`migrate()` in `backend/db/database.py`);
accounts, squads, leagues and results are kept, and seasons finished before the upgrade are added to the honours.

Player prices (`backend/services/pricing.py`): 4.0M-14.0M from 70% current rating and 30% market value (log scale).

The session key is created in `backend/db/secret_key` on first start (or set the `TFA_SECRET` environment variable).
Never share or commit that file or `football.db`; `.gitignore` excludes both.

Tests (v6-C8c: 319 in the web app's suite, 13 in the recruitment service's): `python -m unittest discover -s tests -t .`
and `python -m unittest discover -s recruitment/tests -t .` (or `pytest`).

## What is in the project

```text
run.py                         starts the web app (port 5000)
Dockerfile, docker-compose.yml the web app's image, and both services together (v6-C8)
requirements.txt               the web app's packages; recruitment/requirements.txt, requirements-dev.txt (v6-C8)
shared/signing.py              the request signing helper, the only code both services import (v6-C8)
backend/
  main.py                      Flask app: serves the pages + JSON API
  engine.py                    the match engine (no Flask, no database), java + calibrated profiles
  calibration.py               calibration lab: measures and tunes the engine against real-football targets
  config.py                    paths, formations, the build, divisions, growth and friendly GUESS constants
  db/database.py               SQLite schema
  db/seed_from_csv.py          players_21.csv -> database
  api_user.py                  JSON API for signed-in managers (accounts, squad, lineup, league, notifications)
  services/lineup.py           picks a starting XI + bench for a club's real squad
  services/match_service.py    database -> engine teams for real clubs (bots)
  services/auth_service.py     accounts (hashed passwords)
  services/squad_service.py    squad rules, buying/selling, lineups
  services/league_service.py   league placement, bots, round-robin fixtures, playing, table, notifications
  services/pricing.py          fantasy player prices
  services/messages.py         the three message groups, unread counts, mark read (v6-C7)
  services/analysis_service.py the season, match by match, for the Analysis page (v6-C7)
  divisions.py                 divisions A-E: placement by rating, bands, bots drawn from a band (v6-C7d)
  growth.py                    growth and ageing at the season end, retirement (v6-C7d)
  services/friendly_service.py friendlies against a bot, daily limit (v6-C7d)
  services/play_service.py     where a signed-in manager lands, and the Simulate button (v6-C7d)
  gateway.py                   forwards /api/recruitment/* to the recruitment service, signed (v6-C8)
  api_internal.py              /internal/*: the squad, signing, the catalogue, the export, for that service (v6-C8)
recruitment/                   the recruitment service (v6-C8; chunk 6 code moved from backend/): python -m recruitment
  app.py, api.py               its Flask app and the /api/recruitment/* API (signed requests only)
  service.py, store.py         the list, card, scatter plot, shortlist; recruitment.db access
  sync.py, source.py           the sync and its validation; Databricks / file / fake sources
  bootstrap.py, webapp.py      the catalogue copy and the one-time copy; the client for the web app's /internal/*
  db.py, config.py             recruitment.db's schema; BUILD and the environment
  sync_cli.py, fixture.py      command line: --status, sync, --from-file; the synthetic score file
  Dockerfile, requirements.txt its image
  tests/                       its own tests (they need only recruitment/ and shared/)
frontend/
  start.html                               the start page for visitors (v6-C7)
  login.html, squad.html, league.html      manager pages (js/login.js, squad.js, league.js, app.js; css/manager.css)
  message.html, analysis.html, account.html  messages, the season, the account: club, division and titles (v6-C7, v6-C7d)
  match.html, js/match.js                  the match report: a league match or a friendly, replayed (v6-C7d)
  live.html, js/live.js                    a live match: kick-off, the assistant's pauses, the report
  js/main.js                               the shell on every page: menu button, Account link, unread count
tests/                         engine, data and API tests
```

## API

Manager endpoints (sign-in required except the auth ones; changes must be sent as JSON):

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/register`, `/api/auth/login`, `/api/auth/logout` | accounts (`remember: true` = 30 days) |
| GET | `/api/auth/me` | who is signed in, squad status, league, unread notifications |
| GET | `/api/players?q=&role=&max_price=&club=&sort=&offset=` | player market |
| GET / POST | `/api/squad`, `/api/squad/buy`, `/api/squad/sell` | your squad; v6-C8b: `rating` (value, season, season_start, change), `best_xi`, and `in_best_xi`, `age_change` on each player; v6-C8c: the pool's values, with `season_change` and `base_overall` on each player (`growth` is gone) |
| GET / PUT | `/api/lineup` | formation + 11 player ids (no ids = best XI); `slot_order: true` = the ids are in slot order (v6-C2) |
| POST | `/api/tactics/preview` | what a setup does (lines, slots with roles, warnings); same `slot_order` flag |
| GET / POST | `/api/league`, `/api/league/join`, `/api/league/start`, `/api/league/new-season` | your league |
| GET | `/api/league/clubs/<member_id>` | v6-C8c: a computer club of your league (or your own team): its players on the pool's values, each with his change since the season start, and the club rating now and at the start |
| GET | `/api/achievements` | trophy cabinet: season records, totals, achievements |
| POST / GET | `/api/fixtures/<id>/play`, `/api/fixtures/<id>` | play a match / its result |
| GET / POST | `/api/notifications`, `/api/notifications/read` | notifications |
| GET | `/api/messages?group=matches\|live\|news` | messages of one group (newest 100) and every group's unread count (v6-C7) |
| POST | `/api/messages/<id>/read`, `/api/messages/read` | mark one message read, or a whole group (`{"group": "news"}`) |
| GET | `/api/analysis/season?league_id=` | one league season of your club, match by match (v6-C7) |
| GET | `/api/account` | club facts, division, team rating, titles per division (v6-C7; email settings removed in v6-C7d) |
| GET / POST | `/api/matches/simulate` | what Simulate would do now (or why it is disabled) / press it: the due league match (live) or a friendly against a bot of your division; the body must be `{}` (v6-C7d) |
| GET | `/api/friendlies/opponents` | every bot you can play a friendly against, by division (bots only) (v6-C7d) |
| GET / POST | `/api/friendlies`, `/api/friendlies/<id>` | your friendlies and today's allowance / play one (`{"bot_team_id": id}`) / one friendly's full match (v6-C7d) |

Read-only data endpoints (no match can be played through them):

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/meta` | the build, formations, referees, leagues; v6-C8: `recruitment` = the recruitment service's build and whether it answers |
| GET | `/healthz` | `{"ok": true}` for Docker's health check (v6-C8; the recruitment service has its own) |
| GET | `/api/teams?q=&league=` | clubs (681) |
| GET | `/api/teams/<id>/lineup?formation=4-3-3` | the XI and bench a club would field |
| GET | `/api/matches?limit=10`, `/api/matches/<id>` | matches stored by the old two-club sandbox (before v6-C7d) |

Recruitment (v6-C8: forwarded to the recruitment service unchanged; signed in, changes as JSON; 503
`{"unavailable": true}` when that service is down):

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/recruitment/status`, `/api/recruitment/sync`; POST `/api/recruitment/sync` | the local copy, the remote version, the sync job |
| GET | `/api/recruitment/players?preset=&role=&max_price=&...`, `/api/recruitment/players/<id>`, `/api/recruitment/scatter` | the list, the card, the plot |
| GET / POST / PUT / DELETE | `/api/recruitment/shortlist`, `/api/recruitment/shortlist/<id>` | the shortlist and its notes |
| POST | `/api/recruitment/sign` | sign from the card: the web app's `squad_service.buy()`, same answers as `/api/squad/buy` (v6-C8) |
| GET | `/api/recruitment/meta` | the recruitment service's build (v6-C8) |

The recruitment service's calls to the web app, `/internal/squad`, `/internal/squad/buy`, `/internal/catalogue` and
`/internal/recruitment/export`, need a valid signature (401 otherwise); a browser session is not enough.

v6-C7d removed the two-club sandbox: `POST /api/matches/simulate` no longer takes clubs, formations, a referee, an
engine or a seed (400), the championship and projection routes are gone (404) and so is `PUT /api/account/email` (404).

## How the database feeds the engine

| Engine input | Source |
|---|---|
| player rating (0-10) | `overall / 10` |
| stamina (0-10) | `power_stamina / 10` (the CSV value is 0-100; unscaled it would be clamped to 10 for everybody) |
| aggression | `mentality_aggression > 75` (same rule as the notebook) |
| injury prone | `'Injury Prone'` in `player_traits` (same rule as the notebook) |
| conduct | `1` for every player (same as the notebook) |
| coach, referees | same data as the notebook (elite coaches, 10 referees, patience >= 7) |
| role | **first** position in `player_positions` (see below) |
| league strength | mean overall of all the league's players / 10 (**my choice**, the notebook had no value) |

The starting XI is built automatically: best goalkeeper, then the best N defenders / midfielders / attackers
for the chosen formation. The engine always uses the first player of a role for a team's shots and assists,
so the best attacker takes the shots. A squad that lacks players for a line is filled with its best remaining
outfield players (shown as a note under the lineup).

## Match engine: two profiles

`backend/engine.py` runs the same formulas with one of two sets of constants (`EngineConfig`):

| Profile | What it is |
|---|---|
| `calibrated` (default) | Constants tuned so matches look like real top-flight football; goals, assists and fouls spread across the team |
| `java` | Your original Java constants, with the bug fixes below |

Choose it in the page ("Match engine") or with `"engine": "java"` in the API.

### Why results kept repeating (fixed)

Each attack, shot and foul was tied to one designated player picked before kickoff. Once that player was
substituted, his team never attacked again, so the stronger side won too often. The player who acts is now
chosen when the event happens. With the original `Main.java` teams, the away side's attacks in minutes 61-90
went from 39% of its first-half-hour attacks back to 90% (`tests/test_engine.py` guards this).

### Calibration (`python -m backend.calibration`)

The calibration lab plays 400 same-league fixtures with real clubs from the top-5 leagues plus 180
top-3 v bottom-3 fixtures, with fixed seeds, and tunes the constants by coordinate descent against approximate
real per-match averages. The result is checked on a separate fixture set it never saw. Re-tune with `--search`.

| Per match | Target | `java` | `calibrated` |
|---|---|---|---|
| Goals | 2.7 | 4.6 | 2.6-2.9 |
| Shots on target | 8.5 | 12.2 | 7.9-8.9 |
| Fouls | 22 | 8.5 | 22.3-22.7 |
| Yellow cards | 4.0 | 8.5 | 3.8-4.0 |
| Red cards | 0.15 | 4.0 | 0.17-0.18 |
| 0-0 matches | 7.5% | 2% | 6% |
| Top-3 beats bottom-3 | ~72% | 41% | 68-73% |
| Share of a team's goals by its top scorer | - | 100% | ~76% |

What the original constants did, and what changed:
- The foul and yellow-card thresholds were both 0.7, so every foul was a yellow card. Now a foul needs 0.47 and a yellow 0.74.
- The straight-red threshold (1.2) was above the maximum possible severity (0.97). It is now 0.88, reachable for aggressive players with a strict referee.
- Shot quality was capped at 1.0, so almost every attacker was equally dangerous and squad quality barely mattered (a top-3 club beat a bottom-3 club only 41% of the time). The cap is 1.5 and the defender term is scaled to match.
- The goal randomness was +/-0.05, so a chance was either almost certain or impossible. It is now +/-0.45.
- New, calibrated: goals, assists and fouls go to any player on the pitch, weighted by position and rating, and a booked player fouls much less. The tuner made that last effect strong (about 90% fewer fouls).

Known limits: the very biggest mismatch in a league (e.g. Barcelona v Elche) still ends in a home win ~89% of the
time, more than real odds (~80%). The calibration targets are approximate league averages, not one specific season.

## Other changes to the engine you gave me

1. The tactical state starts from the lineups (as in the Java) instead of 0, so minutes 1-14 get a tactical boost.
2. A sent-off player can no longer be injured and replaced after the foul that sent him off.
3. `minutes_played` is no longer double counted for an injured player who was replaced.
4. MINUTE markers are only added when something is logged in that minute.
5. In the calibrated profile, an unsaved shot in a SAVE event counts as off target ("just wide"); a SAVE event still never scores.

## Things you should know

- In the `java` profile, direct red cards cannot happen and every foul is a booking (see above).
- A SAVE event never changes the score, stamina never changes during a match, and nothing happens in stoppage time (same as the Java).
- **Role rule changed.** The notebook tagged a player as Attacker if `LW`, `RW`, `ST` or `CF` appeared anywhere in the position string, which made every wing-back an attacker. The first listed position is used instead.
- A league with very few clubs in the file (for example the Ukrainian Premier League has 2) gets a strength value from just those clubs.
- Backend is Flask + SQLite (standard library). The SQL is plain, so moving to MySQL or Postgres only touches `backend/db/`.

## Next steps (from the plan)

- Transfer market with prices that move after each matchday (performance + demand) - squads unlock for transfers.
- Recruitment ranking + AI scout (premium), Google sign-in, e-mail notifications, Stripe test-mode checkout.
- v6-C8 follow-ups: split the match engine, the divisions and the projections into services of their own; a production
  WSGI server in the images; TLS and replay protection if the services ever run on different machines.
