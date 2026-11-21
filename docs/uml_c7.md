# Diagram changes for chunk 7 (app shell, start page, messages, season analysis, email; build v6-C7)

PlantUML source; paste each block into plantuml.com or the PlantUML plugin of your editor. These blocks were not
rendered in the build sandbox (it has no PlantUML); they use the same constructs as `uml_c2.md`.

The match engine, the tactics engine, the lineup logic, the squad rules and Recruitment do not change, so their
diagrams stay as they are. The message groups need no schema change: they are read from the existing
`notifications.kind`.

## ER change: one new table (schema 8 -> 9)

```plantuml
@startuml
hide circle
skinparam linetype ortho

entity users {
  * id : INTEGER <<PK>>
  --
  username, password_hash, club_name, budget, created_at
}

entity email_settings <<new in v6-C7>> {
  * user_id : INTEGER <<PK, FK users.id, ON DELETE CASCADE>>
  --
  address : TEXT (empty until the manager sets it)
  season_over : INTEGER 0/1 (default 0)
  placed : INTEGER 0/1 (default 0)
  live_pause : INTEGER 0/1 (default 0)
  updated_at : TEXT
}

entity notifications {
  * id : INTEGER <<PK>>
  --
  user_id : INTEGER <<FK users.id>>
  kind : TEXT  (result | live (new value) | season | league | championship | welcome)
  text : TEXT
  link : TEXT
  is_read : INTEGER 0/1
  created_at : TEXT
}

users ||--o| email_settings : chooses which messages are emailed
users ||--o{ notifications : receives
note bottom of notifications
  Messages page groups (no column, read from kind):
  result -> Matches; live -> Live; everything else -> League news
end note
@enduml
```

## Classes: the email adapter, messages and the season analysis

```plantuml
@startuml
interface Sender {
  name : str
  send(to, subject, body)
  describe() : str
}
class ConsoleSender {
  name = "console"
  send() : writes the email to the server log ("tfa.email")
}
class SmtpSender {
  name = "smtp"
  host, port, sender, user, security
  - _password : kept in memory only
  __init__(env) : EmailConfigError naming missing settings
  send() : smtplib, STARTTLS or SSL, login, send_message
}
Sender <|.. ConsoleSender
Sender <|.. SmtpSender

class "email.py" as E <<module>> {
  EMAIL_TYPES : season_over | placed | live_pause
  sender_from_env(env) : console by default
  configure(sender=None, env=None) : falls back to console
  current_sender()
  send(to, subject, body) : the one interface
  get_settings(conn, user_id)
  save_settings(conn, user_id, data)
  compose(email_type, text, link) : subject and body
  queue(conn, user_id, email_type, text, link) : bool
}
E ..> Sender : sends with the configured one

class Connection <<sqlite3.Connection>> {
  after_commit : list of jobs
  commit() : commit, then run the jobs
  rollback() : roll back, drop the jobs
}
E ..> Connection : queue() appends a job

class "league_service.notify()" as N <<function>> {
  notify(conn, user_id, kind, text, link, email=None)
}
N ..> E : queue() when email= is given

class "messages.py" as M <<module>> {
  GROUPS = matches, live, news
  KIND_GROUP : result -> matches, live -> live
  group_of(kind) : else news
  counts(conn, user_id)
  listing(conn, user_id, group) : newest 100
  mark_read(conn, user_id, message_id) : NotFound if not yours
  mark_group_read(conn, user_id, group)
}

class LiveService {
  state(...) : at a pause calls _note_pause()
  decide(...) : calls _answered()
  - _note_pause(row, match, pause) : one 'live' message per pause
  - _answered(fixture_id, user_id) : its live messages read
  - _finish(...) : calls _answered()
}
LiveService ..> E : queue(..., "live_pause")

class AnalysisService {
  seasons(user_id) : league seasons, newest first
  season(user_id, league_id=None) : seasons, season, matches, standing
  - _decision_log(user_id, fixture_ids)
}
class "standings_engine.rank()" as R <<function>>
AnalysisService ..> R : table after each matchday
@enduml
```

## Sequence: a message and its email, sent only after the commit

```plantuml
@startuml
actor Manager
participant "api_user.py" as API
participant LeagueService as LS
participant "notify()" as N
participant "email.queue()" as Q
participant Connection as DB
participant "configured sender" as S

Manager -> API : POST /api/league/join
API -> LS : join(user_id)
LS -> N : notify(conn, user, "league", text, "league.html", email="placed")
N -> DB : INSERT INTO notifications
N -> Q : queue(conn, user, "placed", text, link)
Q -> DB : SELECT * FROM email_settings WHERE user_id = ?
alt opted in to "placed" and an address is set
  Q -> DB : after_commit.append(job)
else not opted in
  Q --> N : False (nothing queued)
end
LS -> DB : commit()
DB -> DB : COMMIT
DB -> S : job(): send(address, "TacticalPulse: You were placed in a league", body)
note right of S
  console: written to the server log
  smtp: sent; a failure is logged by its type only
end note
note over DB
  rollback() drops the jobs:
  no email for a message that was never saved
end note
@enduml
```

The same path carries `season_over` (a league season or a championship ends) and `live_pause` (below).

## Sequence: the live pause message

```plantuml
@startuml
actor Manager
participant "live.html / messages page" as UI
participant "api_user.py" as API
participant LiveService as LV
database notifications as NT

Manager -> UI : starts a live match
UI -> API : POST /api/fixtures/ID/live/start
API -> LV : state()
LV -> LV : the match stops at a pause (minute M)
LV -> NT : INSERT kind 'live', link live.html?fixture=ID&minute=M\nWHERE NOT EXISTS (same user, same link)
alt a row was inserted
  LV -> LV : email.queue(conn, user, "live_pause", text, link)
end
LV -> NT : commit
note right of LV : a refresh or a second tab finds the row and writes nothing

Manager -> UI : Messages > Live, opens the message
UI -> API : POST /api/messages/MSG/read
API -> NT : is_read = 1 (only the manager's own message)
UI -> UI : goes to live.html?fixture=ID&minute=M

Manager -> UI : answers the pause
UI -> API : POST /api/fixtures/ID/live/decide
API -> LV : decide()
LV -> NT : _answered(): this match's live messages read
note right of LV : the next pause makes a new message; the end of the match (_finish) marks them read too
@enduml
```

## Activity: the start page

```plantuml
@startuml
start
:GET / or /index.html;
if (session has a user_id\nand that user still exists?) then (yes)
  :index.html (the home page, as before);
else (no)
  :start.html (what TacticalPulse is,\nthe three things to do, Sign up, Log in);
endif
:headers Cache-Control: no-store and Vary: Cookie;
stop
@enduml
```

## Sequence: the season on the Analysis page

```plantuml
@startuml
actor Manager
participant "analysis.js" as JS
participant "GET /api/analysis/season" as API
participant AnalysisService as AS
participant "standings_engine.rank()" as R
database "fixtures, tactical_decisions" as DB

Manager -> JS : opens analysis.html
JS -> API : ?league_id= (optional, from the season picker)
API -> AS : season(user_id, league_id)
AS -> DB : the manager's league seasons, newest first
alt league_id is not one of them
  AS --> API : NotFound (404)
else no season at all
  AS --> API : seasons [], season null, matches []
end
AS -> DB : played fixtures in matchday order, the decision log
loop each of the manager's matches
  AS -> R : rank(teams, fixtures played up to this matchday, league rules)
  R --> AS : position and points after the matchday
  AS -> AS : running goal totals; formation from the stored report;\ntactics at kickoff and live calls from the log
end
AS -> AS : standing = LeagueService.standings(league)
AS --> API : seasons, season, matches, standing
API --> JS : JSON
JS -> JS : tiles, results in order, position line, goals bars, table\n(or "No season yet")
@enduml
```
