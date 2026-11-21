# Diagram changes for chunk 6 (recruitment)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor.

## 6A, sequence: open Recruitment

```plantuml
@startuml
actor Coach
participant "Recruitment page\n(recruitment.js)" as Page
participant "Core app\n(Flask, api_recruitment)" as App
participant "Recruitment service" as Svc
database "SQLite\n(local copy)" as DB
participant "Databricks\nSQL warehouse" as DBX

Coach -> Page : open Recruitment
Page -> App : GET /api/recruitment/players?preset=young
App -> Svc : list_players(user, filters)
Svc -> DB : SELECT scores JOIN players, teams\n(filter, sort, page of 50)
DB --> Svc : rows + total
Svc --> App : rows, typical error, meta
App --> Page : JSON (no NaN/Infinity) + meta
Page -> Page : draw the list (first paint)
Page -> App : GET /api/recruitment/status   (after the first paint)
App -> Svc : status()
alt cached answer younger than 300 s
  Svc --> App : cached remote state
else
  Svc -> DBX : SELECT model_version, MAX(scored_at) ... (deadline 10 s)
  DBX --> Svc : newest version / error
  Svc -> Svc : error -> category (auth_failed, timeout, ...)
end
Svc --> App : local version, remote state, update_available
App --> Page : JSON + meta
alt no local copy and remote ok
  Page -> App : POST /api/recruitment/sync  (see the sync diagrams)
else update_available
  Page -> Coach : banner "New scores available" + Update
else remote not ok
  Page -> Coach : notice "Databricks could not be reached. Showing the saved copy from <date>." + Retry
end
@enduml
```

## 6A, activity: the sync with its validation

```plantuml
@startuml
start
:POST /api/recruitment/sync;
if (a sync is already running?) then (yes)
  :return that job (single flight:\npartial unique index on status = 'running');
  stop
endif
:insert job (running, stage "connecting");
:read the newest version\n(greatest scored_at, then model_version);
:stage "reading rows":\nSELECT * WHERE model_version = ? (parameter);
if (source error or deadline?) then (yes)
  :job failed (category + safe message);\nlocal copy unchanged;
  stop
endif
:stage "saving": validate;
if (no rows / missing column / duplicate sofifa_id /\nmodel value not a positive finite number?) then (yes)
  :job refused (reason);\nlocal copy unchanged;
  stop
endif
:match sofifa_id to app players\n(no app player: count and skip);\n(market value <= 0 or not finite: "no market price");
if (matched < MIN_MATCH_SHARE (90%) of app players?) then (yes)
  :job refused (reason);\nlocal copy unchanged;
  stop
endif
:typical error = median and 80th percentile of |gap|;
:ONE transaction: delete old copy, insert new copy,\nmark version current, job running -> done (compare-and-swap);
:summary: rows read, matched, skipped, no market price,\nunclustered, anomalies, without score, cross-check, seconds;
stop
@enduml
```

## 6A, state: the sync job

```plantuml
@startuml
[*] --> running : start (one at a time)
state running {
  [*] --> connecting
  connecting --> reading : newest version known
  reading --> saving : all rows read
}
running --> done : valid, saved in one transaction
running --> refused : validation failed (old copy kept)
running --> failed : source error / deadline / unexpected error (old copy kept)
running --> failed : server restarted while running
done --> [*]
refused --> [*]
failed --> [*]
@enduml
```

## 6A, ER: new tables (migration 7 -> 8)

`recruitment_shortlist` is created by the same migration and used from 6B on.

```plantuml
@startuml
entity users { *id : INTEGER }
entity players { *id : INTEGER\n sofifa_id : INTEGER (nullable) }
entity recruitment_scores {
  *player_id : INTEGER <<PK, FK players>>
  sofifa_id : INTEGER
  market_value_eur : REAL (NULL = no market price)
  model_value_eur : REAL
  gap_pct : REAL (NULL = no market price)
  table_gap_pct : REAL
  cluster_id : INTEGER
  cluster_name : TEXT
  is_anomaly : INTEGER
  is_goalkeeper : INTEGER
  position_group : TEXT
  version : TEXT
}
entity recruitment_versions {
  *version : TEXT <<PK>>
  scored_at : TEXT
  source : TEXT (databricks | file)
  synced_at : TEXT
  counts : TEXT (JSON summary)
  typical_error_median : REAL
  typical_error_band : REAL
  band_percentile : INTEGER
  is_current : INTEGER
}
entity recruitment_syncs {
  *id : INTEGER <<PK>>
  user_id : INTEGER <<FK users, SET NULL>>
  source : TEXT
  version : TEXT
  scored_at : TEXT
  status : TEXT (running | done | refused | failed)
  stage : TEXT
  progress : REAL
  rows_read : INTEGER
  error_category : TEXT
  error_message : TEXT
  summary : TEXT (JSON)
  seconds : REAL
  started_at : TEXT
  finished_at : TEXT
}
entity recruitment_shortlist {
  *id : INTEGER <<PK>>
  user_id : INTEGER <<FK users, CASCADE>>
  player_id : INTEGER <<FK players>>
  note : TEXT (max 200)
  added_at : TEXT
  version_added : TEXT
  -- UNIQUE(user_id, player_id)
}
players ||--o| recruitment_scores
recruitment_versions ||--o{ recruitment_scores : "current version"
users |o--o{ recruitment_syncs
users ||--o{ recruitment_shortlist
players ||--o{ recruitment_shortlist
@enduml
```

## 6B, sequence: open a player card and sign

```plantuml
@startuml
actor Coach
participant "Recruitment page\n(recruitment.js)" as Page
participant "Core app\n(Flask)" as App
participant "Recruitment service" as Svc
participant "squad_service" as Squad
database "SQLite" as DB

Coach -> Page : click a point on the plot (or a name in the list)
Page -> App : GET /api/recruitment/players/<id>
App -> Svc : card(user, id)
Svc -> DB : player + score, up to 5 similar players\n(same cluster and role, age within 2, closest overall), shortlist entry
Svc -> Squad : can_sign(user, id)
Squad -> DB : league or unfinished championship?, squad, budget, cheapest price
Squad --> Svc : ok, or code + reason (the buy() messages)
Svc --> App : card
App --> Page : JSON + meta
alt ok
  Page -> Coach : card with Sign enabled
else not ok
  Page -> Coach : Sign disabled + the reason (+ link to My Team)
end
Coach -> Page : Sign
Page -> App : POST /api/squad/buy {player_id}   (unchanged endpoint)
App -> Squad : buy(user, id)
Squad -> DB : BEGIN IMMEDIATE; can_sign (same checks);\nINSERT squad_players; UPDATE budget; DELETE lineup; COMMIT
alt a check fails (or a second click arrives)
  Squad --> App : 409 / 404 with the same reason text
else
  Squad --> App : squad
end
App --> Page : JSON
Page -> App : GET the card again (now "already in your squad"), GET /api/recruitment/shortlist (summary)
@enduml
```

## 6B, activity: squad fit, the checks shared by the card and buy()

The rules and their order are the ones `buy()` had before 6B; only their place changed (`can_sign`).

```plantuml
@startuml
start
if (in a league or championship that is not finished?) then (yes)
  :locked: "Your squad is locked while you are in a league";
  stop
endif
if (player exists?) then (no)
  :not_found: "Player not found" (404);
  stop
endif
if (already in the squad?) then (yes)
  :owned: "<name> is already in your squad";
  stop
endif
if (role already full?) then (yes)
  :role_full: "You already have <n> <role>s";
  stop
endif
if (3 players from his club already?) then (yes)
  :club_limit: "You already have 3 players from <club>";
  stop
endif
if (price > budget left?) then (yes)
  :budget: "<name> costs <p>M and you have <b>M left";
  stop
endif
if (money left < empty places x cheapest price?) then (yes)
  :reserve: "Buying <name> would leave ... (at least ...M needed)";
  stop
endif
:ok (card: Sign enabled; buy: insert, charge, commit);
stop
@enduml
```

## 6B, activity: the scatter plot's points

```plantuml
@startuml
start
:GET /api/recruitment/scatter with the list's filters;
:filtered players that have a market price and a gap;
if (more than SCATTER_MAX_POINTS (3,000)?) then (yes)
  :keep the players on the current list page and the shortlist;
  :fill up to 3,000 with the rest, ordered by a fixed hash of the player id\n(same filters -> same sample);
  :note "Showing 3,000 of N players";
else (no)
  :all of them;
endif
:points (market value, model value, gap, cluster, on shortlist),\nclusters, typical error band (stored 80th percentile);
:page draws an SVG: log-log axes on one domain, "no gap" line y = x,\nshaded band y = x(1 +/- band), one colour and shape per cluster, grey for Unclustered, legend;
:click (nearest point within 14 px) -> player card;
stop
@enduml
```

## 6B, class changes

- `squad_service`: new `can_sign(conn, user_id, player_id)` returning `{ok, code, reason, player}`; `buy()` now calls it
  inside `BEGIN IMMEDIATE` (rules unchanged).
- `RecruitmentService`: new `card()`, `scatter()`, `shortlist()`, `shortlist_add()`, `shortlist_note()`, `shortlist_remove()`.
- `recruitment.store`: new `points()`, `player()`, `similar()`, `shortlist_rows()`, `shortlist_add()` (INSERT OR IGNORE),
  `shortlist_set_note()`, `shortlist_remove()`.
- ER: no new table in 6B; `recruitment_shortlist` (created by migration 7 -> 8 in 6A) is now used.
- Outside recruitment: `LiveService.decide(fixture_id, user_id, option_id, minute=None)`; a request whose `minute` is not
  the current pause gets the stored verdict or 409 (it never decides the next pause).
