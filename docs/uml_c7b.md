# Diagram changes for chunk 7b (shortlist note on the row, "Change a player"; build v6-C7b)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor. These blocks were not
rendered in the build sandbox (it has no PlantUML); they use the same constructs as `uml_c7.md`.

No table or column changes (schema stays 9). The match engine's rules, the squad rules, the lineup validation, the
Recruitment scores and the email adapter do not change. The shortlist note on the row uses the existing
`PUT /api/recruitment/shortlist/<player_id>`, so its diagrams from chunk 6B stay as they are.

## Classes: what "Change a player" adds

```plantuml
@startuml
class "coaching.py" as C <<module>> {
  SUBSTITUTION_LIMIT = 5 (the engine's)
  options_for(match, side) : unchanged, incl. "Fresh legs"
  change_picker(match, side) : available, reason, used, limit, off, on
  change_option(match, side, out, in) : option "change" or ValueError
  same_line_message(out, in) : refusal text or None
  change_preview(role, before, after, name, spot)
  change_impact(match, side, decisions) : "Tactics impact" lines
  evaluate(match, side, options) : unchanged
  verdict(evaluation, chosen) : unchanged
}
class LiveService {
  decide(fixture, user, option_id, minute, change=None)
  - _already_decided(..., option_id, change) : same pair = same option
  - _paused_view() : pause.change = change_picker()
  - _finish() : + change_impact() lines
}
class Match <<engine, unchanged>> {
  apply_decision(minute, side, change)
  - _decided_substitution(minute, team, sub)
}
class "substitute()" as S <<engine function, unchanged>> {
  bench, slot and lane, substitution_count
}
LiveService ..> C
LiveService ..> Match : rebuild and replay
C ..> Match : evaluation replays
Match ..> S
@enduml
```

## Sequence: a coach's change at a pause

```plantuml
@startuml
actor Coach
participant "live.html (live.js)" as UI
participant "POST /live/decide" as API
participant LiveService as LV
participant "coaching.py" as C
participant "Match (engine)" as M
database "live_matches, tactical_decisions" as DB

Coach -> UI : Change a player
UI -> UI : picker from pause.change (Take off / Bring on)
Coach -> UI : chooses a defender off, a midfielder on
UI --> Coach : "Same line only: ..." (Confirm disabled)
Coach -> UI : chooses a defender on
UI --> Coach : "Defender: 55 -> 61 rating (+6); ... plays in defence, at right centre-back."
alt Cancel
  UI -> UI : back to the options (nothing is sent)
else Confirm
  UI -> API : {option_id: "change", minute, change: {out, in}}
  API -> LV : decide(...)
  LV -> M : rebuild to the pause (seed + stored decisions)
  LV -> C : change_option(match, side, out, in)
  alt a rule stops it (limit, already off, injured, sent off, other line)
    C --> API : ValueError -> 400 with the message (match unchanged)
  else allowed
    LV -> C : evaluate(assistant's options + the change)
    LV -> C : verdict(evaluation, "change")
    LV -> DB : compare-and-swap the decision list (with players)\n+ one tactical_decisions row
    alt another request already decided this pause
      LV --> API : same pair: the stored verdict / other pair: 409
    end
    LV -> M : rebuild: apply_decision -> _decided_substitution -> substitute()
    LV --> UI : verdict (call, momentum, reason) + the match to the next pause
  end
end
@enduml
```

## Sequence: the change in the report

```plantuml
@startuml
participant LiveService as LV
participant "coaching.change_impact()" as CI
participant "Match (engine)" as M
database fixtures as F

LV -> M : run to full time, result()
M --> LV : events, teams, tactics_impact (engine lines)
LV -> CI : decisions with option "change"
CI --> LV : "Coach's change, 60': N. Smith on for J. MacKenzie (defender, rating 55 -> 61). From then on: 1-0; ..."
LV -> LV : result.decisions = decisions; tactics_impact[side] += the lines
LV -> F : store_result (the replay page and Analysis read it)
@enduml
```
