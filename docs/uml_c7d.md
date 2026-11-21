# Diagram changes for v6-C7d (divisions, growth, bot friendlies; My Team as home; Simulation, championships and email removed)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor. These blocks were not
rendered in the build sandbox (it has no PlantUML); they use the same constructs as `uml_c7.md`.

The match engine, the tactics engine, the lineup validation, the squad rules and Recruitment do not change, so their
diagrams stay as they are. Removed from the earlier diagrams: the Championships page and `ChampionshipService`
(`uml` of chunk 5A), `ProjectionService` (5B), the Simulation page and its two-club sandbox, and the email adapter
(`uml_c7.md`, "Email"). Their tables stay in the database, unused (below).

## ER change (schema 9 -> 10, nothing dropped)

```plantuml
@startuml
hide circle
skinparam linetype ortho

entity users {
  * id : INTEGER <<PK>>
  --
  username, password_hash, club_name, budget, created_at
}

entity squad_players {
  * user_id : INTEGER <<PK, FK users.id>>
  * player_id : INTEGER <<PK, FK players.id>>
  --
  bought_price : REAL
  growth : REAL (default 0) <<new in v10>>
  aged : INTEGER (default 0) <<new in v10>>
}

entity players {
  * id : INTEGER <<PK>>
  --
  overall, age, rating (= overall / 10), value_eur, price ... (unchanged: the market's player)
}

entity season_records {
  * id : INTEGER <<PK>>
  --
  user_id, league_id, league_name, tier, position, ..., champion
  division : TEXT, NULL for old seasons <<new in v10>>
}

entity fantasy_leagues {
  * id : INTEGER <<PK>>
  --
  name ("Division B, League 2")
  tier ("A".."E"; old rows keep Elite / Pro / Challenger / Custom)
  status, kind (league | championship: old rows, hidden)
}

entity friendlies <<new in v10>> {
  * id : INTEGER <<PK>> (the friendly's match id)
  --
  user_id : INTEGER <<FK users.id, ON DELETE CASCADE>>
  bot_team_id : INTEGER <<FK teams.id>>
  seed : INTEGER
  created_at : TEXT
  division : TEXT
  home_score, away_score : INTEGER
  result_json : TEXT
  source : TEXT (chosen | simulate)
}

entity teams {
  * id : INTEGER <<PK>>
  --
  name, league_id, avg_overall
}

entity "championships, projection_jobs,\\nprojections, projection_pairs,\\nemail_settings" as unused <<kept, unused>> {
}

users ||--o{ squad_players
players ||--o{ squad_players
users ||--o{ season_records
fantasy_leagues ||--o{ season_records
users ||--o{ friendlies
teams ||--o{ friendlies
@enduml
```

## Components: what was added and removed

```plantuml
@startuml
package "backend" {
  [divisions.py] <<new>> as DIV
  [growth.py] <<new>> as GR
  package "services" {
    [league_service.py] as LS
    [squad_service.py] as SQ
    [friendly_service.py] <<new>> as FR
    [play_service.py] <<new>> as PL
    [live_service.py] as LV
    [messages.py] as MS
    [championship_service.py] <<removed>> #lightgray
    [projection_service.py] <<removed>> #lightgray
    [email.py] <<removed>> #lightgray
  }
  [api_user.py] as API
  [main.py] as MAIN
}
package "frontend" {
  [squad.html: My Team + Play] as MT
  [match.html: match report] <<new>> as MR
  [live.html: + kick-off] as LP
  [simulation.html] <<removed>> #lightgray
  [championships.html] <<removed>> #lightgray
}
LS --> DIV : placement, bots from the band
LS --> GR : season end
FR --> DIV : opponents, division
PL --> FR : friendly (no fixture due)
PL --> LV : live start (fixture due)
SQ ..> GR : squad_rows applies growth
MAIN --> PL : home_target (/)
API --> PL : GET/POST /api/matches/simulate
API --> FR : /api/friendlies*
MT --> API
LP --> API
MR --> API : /api/fixtures/<id>, /api/friendlies/<id>
MS ..> MR : href: simulation.html?fixture=N -> match.html?fixture=N
@enduml
```

## Sequence: where a signed-in manager lands, and Simulate

```plantuml
@startuml
actor Manager
participant "main.index (/)" as Home
participant "play_service" as PS
participant "live_service" as LV
participant "friendly_service" as FR

Manager -> Home : GET / (signed in)
Home -> PS : home_target(user)
alt squad not complete or no saved lineup
  PS --> Home : /squad.html
else a league fixture is due
  PS --> Home : /live.html?fixture=N  (kick-off panel)
else nothing due
  PS --> Home : /squad.html
end
Home --> Manager : 302 (Cache-Control: no-store)

Manager -> PS : POST /api/matches/simulate {}
note right: any key (clubs, formation, referee,\\nengine, seed) -> 400
alt team not made
  PS --> Manager : 409 "Build your team first: ..."
else fixture due
  PS -> LV : start(fixture) (fresh seed, stored in live_matches)
  PS --> Manager : {kind: league, link: live.html?fixture=N}
else no fixture due
  PS -> FR : play(random bot of my division, source=simulate)
  FR -> FR : fresh seed, saved XI and tactics, store in friendlies\\n(daily limit checked in one write transaction)
  PS --> Manager : {kind: friendly, link: match.html?friendly=ID}
end
@enduml
```

## Sequence: season end and new season

```plantuml
@startuml
participant "league_service" as LS
participant "growth" as G
database DB

LS -> LS : last fixture stored -> _finish_if_done (compare-and-swap on status)
LS -> DB : record_season (division = league letter, or NULL for an old tier)
loop each manager of the league
  LS -> LS : season_stats (league goals, assists, minutes from the stored matches)
  loop each player
    LS -> G : season_change(overall, age, stats, division, rng seeded by league and manager)
    alt retires (36+)
      LS -> DB : delete squad row, refund bought price, clear lineup, message
    else
      LS -> DB : growth = new overall - market overall, aged + 1
    end
  end
  LS -> DB : message "Season development ..."
end
LS -> DB : season message (the newest)

== later, the manager presses "Start next season" ==
LS -> LS : new_season: previous = division of his last league
LS -> LS : join_league: division_of(squad_strength) -> open league of that division or a new one
LS -> DB : "Promoted to Division B ..." / "Relegated to Division D ..." when the division changed
@enduml
```
