"""Pick a starting XI and a bench from a squad for a given formation."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

OUTFIELD_ROLES = ("Defender", "Midfielder", "Attacker")


def parse_formation(text: str) -> Tuple[int, int, int]:
    parts = [int(x) for x in text.split("-")]
    if len(parts) != 3 or sum(parts) != 10 or min(parts) < 0:
        raise ValueError(f"Invalid formation: {text}")
    return parts[0], parts[1], parts[2]


def _best_first(players: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(players, key=lambda p: (-p["rating"], p["name"]))


def build_lineup(squad: List[Dict[str, Any]], formation: Tuple[int, int, int],
                 bench_size: int = 7) -> Dict[str, Any]:
    """
    Starters: the best goalkeeper, then the best N defenders / midfielders / attackers
    by rating. Starters are returned in that order (goalkeeper, then each line from best
    to worst) because the engine always uses the FIRST player of a role for that team's
    shots and assists - so the best attacker takes the shots.

    If a squad has too few natural players for a line, the best remaining outfield players
    fill the gap and play out of position (they get the line's role). That is reported in
    `notes`.

    Bench: the best spare goalkeeper, at least one spare of each outfield role when the
    squad has one (injury replacements need the same role), then the best remaining players.
    """
    notes: List[str] = []
    by_role: Dict[str, List[Dict[str, Any]]] = {r: _best_first([p for p in squad if p["role"] == r])
                                                for r in ("Goalkeeper",) + OUTFIELD_ROLES}
    wanted = dict(zip(OUTFIELD_ROLES, formation))

    chosen: Dict[str, List[Dict[str, Any]]] = {"Goalkeeper": by_role["Goalkeeper"][:1]}
    for role in OUTFIELD_ROLES:
        chosen[role] = list(by_role[role][:wanted[role]])

    used = {id(p) for group in chosen.values() for p in group}
    pool = _best_first([p for r in OUTFIELD_ROLES for p in by_role[r] if id(p) not in used])
    for role in OUTFIELD_ROLES:
        missing = wanted[role] - len(chosen[role])
        for _ in range(max(0, missing)):
            if not pool:
                break
            filler = dict(pool.pop(0))
            notes.append(f"{filler['name']} ({filler['role']}) plays as {role}")
            filler["natural_role"] = filler["role"]
            filler["role"] = role
            chosen[role].append(filler)
    if not chosen["Goalkeeper"]:
        raise ValueError("Squad has no goalkeeper")

    starters: List[Dict[str, Any]] = list(chosen["Goalkeeper"])
    for role in OUTFIELD_ROLES:
        starters.extend(_best_first(chosen[role]))
    if len(starters) < 11:
        raise ValueError("Squad is too small to field 11 players")
    for p in starters:
        p["is_starter"] = True

    # bench
    starter_keys = {(p["name"], p["shirt_number"], p.get("natural_role", p["role"])) for p in starters}
    spare = [p for p in _best_first(squad)
             if (p["name"], p["shirt_number"], p["role"]) not in starter_keys]
    bench: List[Dict[str, Any]] = []
    for role in ("Goalkeeper",) + OUTFIELD_ROLES:
        first = next((p for p in spare if p["role"] == role), None)
        if first is not None:
            bench.append(first)
            spare.remove(first)
    for p in spare:
        if len(bench) >= bench_size:
            break
        bench.append(p)
    bench = _best_first(bench)[:bench_size]
    for p in bench:
        p["is_starter"] = False
    return {"starters": starters, "bench": bench, "notes": notes}
