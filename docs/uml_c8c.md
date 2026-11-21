# Diagram changes for v6-C8c (one player pool that ages and grows at the season end)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor. These blocks were not
rendered in the build sandbox (it has no PlantUML); they use the same constructs as `uml_c8b.md`.

The match engine, the squad rules, the lineup rules, the divisions' cut points, the rating definition (best XI
average), the recruitment scores and the dataset (FIFA 21) are unchanged.

## The season end (activity)

```plantuml
@startuml
start
:last match of a league played;
:league finished (compare-and-swap: once);
:standings, then each manager's season record\n(rating_at_season_start = his squad on the pool's values\nof the pool season he joined in);
:retirements drawn per manager (36+, seeded),\non the ages his players had during the season;
if (the league's season started in the current pool season?) then (yes)
  partition "pool season end (backend/pool.py)" {
    :keep every player's overall and age in pool_history (season N);
    :overall = growth.season_change(overall, age, stats, division)\n  age curve: everyone\n  goals and assists (capped): players who played in this league\n  division step: the players of this league's clubs\n  kept within 1-99, one decimal;
    :rating = overall / 10; price = unchanged pricing function;
    :age = from the birthdate on 1 July 2020 + N + 1 years,\n      or age + 1 without a birthdate;
    :every club's avg_overall; meta pool_season = N + 1;
  }
else (no: another league ended this pool season first)
endif
:retired players leave their squads (budget back, lineup cleared);\nthey stay in the pool and in their real clubs;
:messages: retirements, season development, season over (newest);
stop
@enduml
```

## Pool seasons with several managers (state)

```plantuml
@startuml
[*] --> Season0 : the dataset as shipped (FIFA 21)
Season0 : pool_season = 0
Season0 : leagues started now are tagged 0
Season0 --> Season1 : the first league tagged 0 finishes:\nthe whole pool ages and grows
Season1 : pool_season = 1
Season1 : a league tagged 0 that finishes now\nchanges nothing in the pool
Season1 : leagues started now are tagged 1
Season1 --> Season2 : the first league tagged 1 finishes
Season2 : ...
@enduml
```

With one manager every season end is a pool season end. When several managers' seasons overlap, the pool ages once
per season, at the pace of the first league to finish; the players of a manager who is still playing change during his
season, and his rating's "since season start" figure shows it.

## ER: schema 12

```plantuml
@startuml
hide circle
entity players {
  * id : INTEGER <<PK>>
  --
  ..., age, overall, rating, price (current values: the season end changes them)
  base_overall : REAL [v12, the dataset's overall]
  base_age : INTEGER [v12, the dataset's age]
  birthdate : TEXT [v12, the CSV's dob]
}
entity pool_history {
  * season : INTEGER <<PK>>
  * player_id : INTEGER <<PK, FK>>
  --
  overall : REAL
  age : INTEGER
}
entity fantasy_leagues {
  * id : INTEGER <<PK>>
  --
  ..., pool_season : INTEGER [v12, the pool season its season started in]
}
entity league_members {
  * id : INTEGER <<PK>>
  --
  ..., pool_season : INTEGER [v12, the pool season the manager joined in]
}
entity squad_players {
  * user_id, player_id <<PK>>
  --
  bought_price
  growth, aged [v10: history only from v12, no longer added or written]
}
players ||--o{ pool_history : "one row per ended pool season"
players ||--o{ squad_players
fantasy_leagues ||--o{ league_members
note right of pool_history
  meta 'pool_season' = the current pool season;
  its values are the players table's.
end note
@enduml
```

## The League page: a computer club (sequence)

```plantuml
@startuml
actor Manager
participant "league.html" as Page
participant "GET /api/league/clubs/<member>" as API
participant "LeagueService.club_view" as Svc
database "football.db" as DB
Manager -> Page : click a BOT club in the table
Page -> API : fetch
API -> Svc : club_view(user, member)
Svc -> DB : member, league (a member of it? a bot or himself?)
Svc -> DB : the club's players (players table: current values)
Svc -> DB : pool_history at the league's pool season (the season start)
Svc --> API : players with season_change and age_change, club rating now and then
API --> Page : JSON
Page --> Manager : dialog: rating, change since the season start, one row per player
@enduml
```
