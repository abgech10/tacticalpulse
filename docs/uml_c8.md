# Diagram changes for v6-C8 (Recruitment as its own service, with Docker Compose)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor. These blocks were not
rendered in the build sandbox (it has no PlantUML); they use the same constructs as `uml_c7d.md`.

What Recruitment does is unchanged, so the chunk 6 diagrams (`uml_chunk6.md`: the sync, the validation, the card, the
shortlist) stay true inside the recruitment service. What changed is where it runs, which database holds its rows and
how it gets a manager's squad. The match engine, the tactics, the lineup logic, the squad rules and every other part of
the web app are unchanged. football.db stays at schema 10.

## Deployment: two containers, one network, a volume each

```plantuml
@startuml
left to right direction
actor Browser
node "Docker host" {
  node "main  (tacticalpulse-main, python:3.12-slim, user tfa)" as main {
    component "web app :5000\n(backend/, frontend/)" as web
    database "football.db\n+ secret_key" as fdb
  }
  node "recruitment  (tacticalpulse-recruitment, python:3.12-slim, user tfa)" as rec {
    component "recruitment service :5001\n(recruitment/)" as rs
    database "recruitment.db" as rdb
  }
  storage "volume main-data\n(/app/data)" as v1
  storage "volume recruitment-data\n(/app/data)" as v2
}
cloud "Databricks SQL warehouse\n(optional)" as dbx

Browser --> web : http://127.0.0.1:5000\n(session cookie)
web --> rs : http://recruitment:5001\n/api/recruitment/* (signed)
rs --> web : http://main:5000\n/internal/* (signed)
web -- fdb
rs -- rdb
fdb .. v1
rdb .. v2
rs --> dbx : DATABRICKS_HOST / _HTTP_PATH /\n_TOKEN, RECRUITMENT_TABLE
note bottom of main
  env: TFA_INTERNAL_SECRET (required), TFA_RECRUITMENT_URL
end note
note bottom of rec
  env: TFA_INTERNAL_SECRET (required), TFA_MAIN_URL,
  the four Databricks variables (recruitment only)
end note
@enduml
```

## Components: no shared code but the signing helper

```plantuml
@startuml
package "shared" {
  [signing.py] as sig
}
package "backend (web app)" {
  [main.py\ncreate_app] as main
  [gateway.py\nforwards /api/recruitment/*] as gw
  [api_internal.py\n/internal/*] as internal
  [api_user.py] as user
  [services/squad_service.py\ncan_sign, buy] as squad
  database "football.db" as fdb
}
package "recruitment (service)" {
  [app.py\ncreate_app] as rapp
  [api.py\n/api/recruitment/*] as rapi
  [service.py\nRecruitmentService, Runtime] as svc
  [store.py] as store
  [sync.py] as sync
  [source.py\nDatabricks / file / fake] as src
  [bootstrap.py\ncatalogue, one-time copy] as boot
  [webapp.py\nclient for /internal/*] as client
  [sync_cli.py, fixture.py] as tools
  database "recruitment.db" as rdb
}
main --> gw
main --> internal
gw ..> sig : sign
internal ..> sig : verify
internal --> squad
rapi ..> sig : verify
client ..> sig : sign
rapi --> svc
rapi --> boot
svc --> store
svc --> client : squad, fit, buy
svc --> sync
sync --> src
sync --> store
boot --> client : catalogue, export
store --> rdb
boot --> rdb
user --> fdb
squad --> fdb
internal --> fdb
gw ..> client : HTTP only (no imports)
note "No import crosses between backend and recruitment;\nthe only shared code is shared/signing.py" as N
@enduml
```

## A Recruitment request (the list, a card, the shortlist)

```plantuml
@startuml
actor Browser
participant "web app\ngateway.py" as G
participant "recruitment\napi.py" as R
participant "RecruitmentService" as S
database "recruitment.db" as RDB
participant "web app\napi_internal.py" as I
database "football.db" as FDB

Browser -> G : GET /api/recruitment/players/7 (cookie)
alt not signed in
  G --> Browser : 401 {"error": "Please sign in"}
end
G -> G : sign: user id, time, method, path?query, sha256(body)\nwith TFA_INTERNAL_SECRET; add X-TFA-Catalogue
G -> R : GET /api/recruitment/players/7\nX-TFA-User / X-TFA-Time / X-TFA-Signature (no cookie)
R -> R : verify (constant time, +-300 s)
alt missing or wrong signature
  R --> G : 401
  G --> Browser : 503 "Recruitment is temporarily unavailable" (and a log line)
end
R -> S : card(the signed manager, player 7)
S -> RDB : player + score + similar (catalogue copy)
S -> I : GET /internal/squad?fit=7 (signed as the manager)
I -> FDB : budget, squad, can_sign()
I --> S : budget_left, squad_size, player_ids, fit
S -> RDB : shortlist entry
S --> R : card
R --> G : 200 JSON (+ meta, X-TFA-Build)
G --> Browser : 200 JSON, unchanged
@enduml
```

## Signing a player from the card

```plantuml
@startuml
actor Browser
participant "web app\ngateway.py" as G
participant "recruitment\napi.py" as R
participant "web app\napi_internal.py" as I
participant "squad_service.buy()" as B
database "football.db" as FDB

Browser -> G : POST /api/recruitment/sign {"player_id": 7}
G -> R : forwarded, signed for the manager
R -> I : POST /internal/squad/buy {"player_id": 7} (signed for the manager)
I -> B : buy(conn, user, 7)
B -> FDB : BEGIN IMMEDIATE; can_sign(); INSERT squad_players;\nUPDATE users.budget; DELETE lineups; COMMIT
alt a squad rule is broken
  B --> I : Conflict / NotFound (the rule's message)
  I --> R : 409 / 404 {"error": message}
else
  B --> I : the squad
  I --> R : 200 squad
end
R --> G : the web app's status and body (+ meta)
G --> Browser : the same answer as /api/squad/buy
note over R : the recruitment service never writes a squad row
@enduml
```

## Start-up: the catalogue copy and the one-time copy from football.db

```plantuml
@startuml
participant "recruitment\nbootstrap.py" as BOOT
participant "web app\napi_internal.py" as I
database "football.db" as FDB
database "recruitment.db" as RDB

== the service starts (before the web app, in Compose) ==
loop until the web app answers (waits 2, 4, 8, 15, 30, 60 s)
  BOOT -> I : GET /internal/catalogue (signed as "service")
  I --> BOOT : connection refused
end
BOOT -> I : GET /internal/catalogue
I -> FDB : players, teams (built once per process)
I --> BOOT : columns, rows, fingerprint
BOOT -> RDB : replace players, teams; meta catalogue_fingerprint (one transaction)
alt recruitment.db has no legacy_copy yet
  loop each of recruitment_versions, _scores, _syncs, _shortlist
    BOOT -> I : GET /internal/recruitment/export?table=..&after=..&limit=5000
    I -> FDB : SELECT rowid, * ... (read only)
    I --> BOOT : rows, next, total
  end
  BOOT -> BOOT : row counts equal the totals?
  BOOT -> RDB : INSERT every row, keeping ids; meta legacy_copy {counts} (ONE transaction)
  note right : football.db keeps its rows;\nmeta recruitment_tables = "moved ..."
end
== later: a forwarded request carries another fingerprint (a new dataset) ==
BOOT -> I : GET /internal/catalogue?fingerprint=old
I --> BOOT : the new catalogue
BOOT -> RDB : replace players, teams
@enduml
```

## When the recruitment service is down

```plantuml
@startuml
actor Browser
participant "recruitment.js" as P
participant "web app\ngateway.py" as G
participant "recruitment" as R

Browser -> P : open Recruitment
P -> G : GET /api/recruitment/players
G -> R : forward
R --> G : connection refused / timeout (25 s)
G --> P : 503 {"error": "Recruitment is temporarily unavailable", "unavailable": true}
P -> P : banner "Recruitment is temporarily unavailable.";\nhide the list, the plot, the card and the saved shortlist;\nfooter "Recruitment service: unavailable"
loop every 15 s, or "Try again"
  P -> G : GET /api/recruitment/meta
  G --> P : 503 ... until the service answers
end
P -> P : 200: hide the banner, load the list, the shortlist and the status
note over Browser, G : My Team, League, the live match, Messages and every other page never call the recruitment service
@enduml
```

## ER: the recruitment service's database (recruitment.db, schema 1)

```plantuml
@startuml
hide circle
skinparam linetype ortho

entity meta {
  * key : TEXT <<PK>>
  --
  value : TEXT (schema_version, catalogue_fingerprint, catalogue_counts, legacy_copy)
}
entity players <<copy of the web app's catalogue>> {
  * id : INTEGER <<PK>> (the web app's player id)
  --
  team_id, name, age, role, price, overall, sofifa_id, positions
}
entity teams <<copy>> {
  * id : INTEGER <<PK>>
  --
  name
}
entity recruitment_scores {
  * player_id : INTEGER <<PK>>
  --
  sofifa_id, market_value_eur, model_value_eur, gap_pct, table_gap_pct, cluster_id, cluster_name,
  is_anomaly, is_goalkeeper, position_group, version
}
entity recruitment_versions {
  * version : TEXT <<PK>>
  --
  scored_at, source, synced_at, counts, typical_error_median, typical_error_band, band_percentile, is_current
}
entity recruitment_syncs {
  * id : INTEGER <<PK>>
  --
  user_id (the web app's id), source, version, scored_at, status, stage, progress, rows_read,
  error_category, error_message, summary, seconds, started_at, finished_at
  (one running sync at most: partial unique index)
}
entity recruitment_shortlist {
  * id : INTEGER <<PK>>
  --
  user_id (the web app's id), player_id, note, added_at, version_added
  UNIQUE (user_id, player_id)
}
players }o--|| teams : team_id
recruitment_scores |o--|| players : player_id
recruitment_shortlist }o--|| players : player_id
note bottom of recruitment_shortlist
  The four recruitment tables keep football.db's columns, types and indexes.
  No foreign keys to users or players: those live in the web app's database.
  football.db keeps its four recruitment tables (schema 10, unchanged), no longer written.
end note
@enduml
```
