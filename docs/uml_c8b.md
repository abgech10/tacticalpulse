# Diagram changes for v6-C8b (the team rating made visible; Messages' Live group)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor. These blocks were not
rendered in the build sandbox (it has no PlantUML); they use the same constructs as `uml_c8.md`.

The match engine, the lineup rules, the squad rules, the growth rules, the divisions' cut points and the recruitment
service are unchanged. The team rating is still `squad_strength()`: the mean overall of the best XI (the best goalkeeper
and the 10 best outfield players).

## When the rating changes, and where the season start comes from

```plantuml
@startuml
[*] --> NoSeason : sign up
NoSeason : no league yet
NoSeason : rating = best XI average\nchange: "No season played yet"
NoSeason --> NoSeason : sign / sell (rating changes)
NoSeason --> InSeason : join a league (placed by the rating)
InSeason : league open or running, squad locked
InSeason : season start = today's rating\nchange 0: "No change this season"
InSeason --> InSeason : lineup saved, friendly, live match\n(rating unchanged)
InSeason --> BetweenSeasons : last match played:\n1. season record written with\n   rating_at_season_start (today's rating)\n2. growth, ageing, retirements
BetweenSeasons : league finished, squad unlocked
BetweenSeasons : change = rating - rating_at_season_start\n"▲ +3.3 since season start"
BetweenSeasons --> BetweenSeasons : sign / sell (rating and change move)
BetweenSeasons --> InSeason : new season: placed by the rating,\nmessage "New season: your team rating is X\n(was Y, +Z). You are in Division C."
@enduml
```

## ER: one new column (schema 11)

```plantuml
@startuml
hide circle
entity season_records {
  * id : INTEGER <<PK>>
  --
  user_id, league_id, league_name, tier, club_name, position, clubs, played, won, drawn, lost,
  goals_for, goals_against, points, champion, finished_at, division [v10]
  rating_at_season_start : REAL [v11, NULL for seasons recorded before v6-C8b]
  UNIQUE (user_id, league_id)
}
note right of season_records
  One row per manager per finished season, written when the
  season ends, before growth: the squad has been locked since the
  manager joined, so the rating then is the one the season started
  with (and the one that placed the team in its division).
end note
@enduml
```

## Messages > Live: which pause messages are listed

```plantuml
@startuml
start
:all Live messages of the manager (kind 'live'), oldest first;
:group them by match (fixture in the link "live.html?fixture=N&minute=M");
:keep the latest pause of each match;
if (the manager's live match finished or was abandoned,\nor his fixture has been played?) then (yes)
  :hidden (still in the database, read);
else (no)
  :listed; unread while it waits for a decision;
endif
:Live unread count = listed entries still unread\n(the navbar total counts the same way);
stop
@enduml
```
