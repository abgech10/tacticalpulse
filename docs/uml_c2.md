# Diagram changes for chunk 2 (tactical roles and the drag-and-drop lineup, build v6-C2)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor.
The database schema does not change (still version 8), so there is no ER diagram for this build: `lineups.starter_ids`
now holds either the old JSON list or `{"slots": [11 ids in slot order]}` (see the Part B sequence).

## Part A, class changes

```plantuml
@startuml
class Tactics <<dataclass>> {
  fullback_left / fullback_right : default | overlapping | underlapping | inverted | stay_back_three
  cb_style : default | ball_playing | stopper
  cb_distribution : default | build_up | release_medium | clear_long
  dm_marking : default | zonal | man
  dm_passing : default | vertical | retain | long_ball
  cam_role : default | drift_wide | stay_central | free_roam | third_midfielder
  winger_left / winger_right : default | dribble | early_cross | accurate_pass
  winger_left_width / winger_right_width : default | wide | narrow
  striker : default (out-and-out 9) | false_nine
  defensive_line, pressing : low | medium | high
  --
  __post_init__() : refuses a role outside its line
  for_formation(f) : roles with no player for them -> default
}
class Effects {
  chance_mult, resistance_mult, foul_mult, possession
  lane_weight[L,C,R], exposure[L,C,R], mistakes[L,C,R]
  .. new in v6-C2 ..
  lane_bonus[L,C,R]
  turnovers[L,C,R]
  actions[lane] : winger profile (weights, success, bonus)
  box_presence
  interactions : list
  mistake_by[lane]
  --
  warnings() : the interactions of kind "collision"
}
class "tactics.py" as T <<module>> {
  EFFECTS : effect table (GUESS)
  INTERACTIONS : role pairs (GUESS)
  LINE_MATCHUPS : clear_long vs a high line (GUESS)
  ACTION_* : winger actions (GUESS)
  --
  compute_effects(tactics, formation, assigned, thresholds, opp_style, opp_line) : Effects
  slot_jobs(tactics, formation, assigned, thresholds) : {slot: job, label, fit, reason}
  winger_actions(player, style, width, thresholds)
  role_fit_of(player, role, thresholds) : good | ok | poor
}
class "attributes.py" as A <<module>> {
  ROLE_SCORE_WEIGHTS : role -> attribute weights (GUESS)
  role_score(attrs, role) : 0-100
}
class "coaching.py" as C <<module>> {
  MOMENTUM_MIN_GAP = 0.10 (GUESS)
  verdict(evaluation, chosen) : call + momentum
}
class "tactics_lab.py" as L <<module>> {
  ROLE_SHARE_MAX = 0.25 (GUESS)
  standard_states(per_kind)
  role_shares(per_kind, runs)
}
class Match {
  refresh_effects() : passes the opponent's line
  _on_assist() : collision turnovers, winger action
  _role_impact() : winger lines, "Role clash" / "Role combination"
}
T --> Effects : builds
T ..> A : role_score
T ..> Tactics
Match --> T : compute_effects
C ..> Match : replays
L ..> C : evaluate + verdict
@enduml
```

## Part A, activity: an attack down a winger's lane (options, not commands)

```plantuml
@startuml
start
:ASSIST roll for the attacking side;
:pick a lane (base x lane weight);
if (poor role fit in this lane and roll < 15%?) then (yes)
  :ASSIST_FAIL "the role doesn't suit him";
  stop
endif
if (two roles collide in this lane\n(turnovers > 0) and roll < turnovers?) then (yes)
  :ASSIST_FAIL tagged clash_overlap_wide_<side>;
  stop
endif
if (the lane's winger has a role\n(style or width not default)?) then (yes)
  :pick an action by probability\nweight = role preference x width x (his score / 65)^1.5;
  if (roll < success odds of that action\n(from his attributes, - cross penalty in a collision)?) then (yes)
    :shot bonus for the action\n(a cross is worth less with a false 9);
  else (no)
    :ASSIST_FAIL with action, action_ok = false;
    stop
  endif
else (no)
  :no new random draw (neutral = unchanged match);
endif
:attempt the assist and the shot as before;
stop
@enduml
```

## Part A, activity: momentum after a live decision (A4)

```plantuml
@startuml
start
:evaluate every option (paired replays);
:call = good / fair / poor (unchanged rules);
if (call = good) then
  :mattered = chosen value - worst option's value;
elseif (call = poor) then
  :mattered = best value - chosen value;
else (fair)
  :no momentum;
  stop
endif
if (mattered > MOMENTUM_MIN_GAP (0.10)?) then (yes)
  :+/- MOMENTUM_STRENGTH for MOMENTUM_MINUTES\n(DECISION_MOMENTUM_ENABLED, MOMENTUM_MAX as before);
else (no)
  :keep the label, no momentum\n"the options were close";
endif
stop
@enduml
```

## Part B, sequence: drag a player and save

```plantuml
@startuml
actor Coach
participant "Tactics card\n(tactics.js)" as UI
participant "Lineup card\n(league.js)" as LU
participant "Flask API" as API
participant "squad_service" as SQ
participant "formation.py" as F
database "SQLite" as DB

Coach -> UI : drag a player onto another spot\n(or tap / Enter twice, or a bench player)
UI -> UI : same line? (a midfielder never takes a defender's spot)
alt different lines
  UI -> Coach : short message, the player snaps back
else same line
  UI -> LU : onXIChange(order) (bench swap ticks the boxes)
  UI -> API : POST /api/tactics/preview {starter_ids in slot order, slot_order: true}
  API -> F : assign_in_order(formation, players)
  F --> API : slots (refuses a player outside his line)
  API --> UI : slots with role, fit, warnings
  UI -> Coach : pitch redrawn, "Not saved yet"
end
Coach -> UI : Save
UI -> API : PUT /api/lineup {formation, starter_ids, slot_order: true, tactics}
API -> SQ : save_lineup(..., slot_order=True)
SQ -> SQ : validate_lineup() (unchanged: counts, squad)
SQ -> F : assign_in_order() (each player in his line)
SQ -> DB : lineups.starter_ids = {"slots": [...]}
DB --> SQ : ok
SQ --> API : lineup (starter_ids in slot order, slot_order: true)
API --> UI : markSaved, "Not saved yet" hidden
@enduml
```

## Part B, state: the XI on the pitch

```plantuml
@startuml
[*] --> Saved : load the saved lineup
Saved --> Unsaved : legal swap (drag, or tap / Enter twice,\nor a bench player) / Reset to auto
Saved --> Saved : illegal swap (refused, snaps back)
Unsaved --> Unsaved : another legal swap
Unsaved --> Unsaved : illegal swap (refused, snaps back)
Unsaved --> Saved : Save (server validates again)
Saved --> Saved : formation change / Pick best XI\n(saved at once, as before)
note right of Saved
  A first tap or Enter only selects a player;
  the same player again or Escape cancels.
end note
@enduml
```
