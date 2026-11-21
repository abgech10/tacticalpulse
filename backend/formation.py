"""
Formation slots and lanes (Sprint 5). Pure Python: used by the engine, the services and the UI.

Every formation the site offers is turned into 11 named slots with pitch coordinates
(x: 0 = left touchline .. 100 = right; y: 0 = opponent goal .. 140 = own goal, matching the
SVG pitch). The lane of a slot (L / C / R) comes from its x position.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

LANES = ("L", "C", "R")

# slot name -> (x, y)
GK = [("GK", 50, 130)]
BACKS = {
    3: [("LCB", 28, 108), ("CB", 50, 111), ("RCB", 72, 108)],
    4: [("LB", 14, 104), ("LCB", 38, 110), ("RCB", 62, 110), ("RB", 86, 104)],
    5: [("LWB", 9, 98), ("LCB", 30, 110), ("CB", 50, 112), ("RCB", 70, 110), ("RWB", 91, 98)],
}
MIDS = {
    3: [("LCM", 30, 74), ("CM", 50, 80), ("RCM", 70, 74)],
    4: [("LM", 12, 70), ("LCM", 38, 78), ("RCM", 62, 78), ("RM", 88, 70)],
    5: [("LM", 9, 66), ("LCM", 31, 76), ("CM", 50, 82), ("RCM", 69, 76), ("RM", 91, 66)],
}
ATTS = {
    1: [("ST", 50, 32)],
    2: [("LST", 38, 34), ("RST", 62, 34)],
    3: [("LW", 15, 40), ("ST", 50, 30), ("RW", 85, 40)],
}
ROLE_OF_LINE = {"GK": "Goalkeeper", "back": "Defender", "mid": "Midfielder", "att": "Attacker"}

# Which listed positions suit a slot, best first (FIFA 21 position codes).
SLOT_POSITIONS = {
    "GK": ["GK"],
    "LB": ["LB", "LWB"], "RB": ["RB", "RWB"], "LWB": ["LWB", "LB", "LM"], "RWB": ["RWB", "RB", "RM"],
    "LCB": ["CB"], "CB": ["CB"], "RCB": ["CB"],
    "LM": ["LM", "LW", "LWB"], "RM": ["RM", "RW", "RWB"],
    "LCM": ["CM", "CDM", "CAM"], "CM": ["CM", "CDM", "CAM"], "RCM": ["CM", "CDM", "CAM"],
    "LW": ["LW", "LM", "LF"], "RW": ["RW", "RM", "RF"],
    "ST": ["ST", "CF"], "LST": ["ST", "CF", "LS"], "RST": ["ST", "CF", "RS"],
}


def parse(formation) -> Tuple[int, int, int]:
    if isinstance(formation, str):
        formation = tuple(int(x) for x in formation.split("-"))
    return int(formation[0]), int(formation[1]), int(formation[2])


def lane_of_x(x: float) -> str:
    return "L" if x < 34 else "R" if x > 66 else "C"


def slots(formation) -> List[Dict]:
    d, m, a = parse(formation)
    out = []
    for line, group in (("GK", GK), ("back", BACKS.get(d, [])), ("mid", MIDS.get(m, [])), ("att", ATTS.get(a, []))):
        for name, x, y in group:
            out.append({"slot": name, "x": x, "y": y, "lane": lane_of_x(x), "role": ROLE_OF_LINE[line]})
    return out


def _positions(player: Dict) -> List[str]:
    text = player.get("positions") or player.get("source_position") or ""
    return [p.strip().upper() for p in text.split(",") if p.strip()]


def _match(slot_name: str, player: Dict) -> int:
    """3 = the slot's best position is the player's main one, 2 = listed main position fits,
    1 = a listed position fits, 0 = none (plays out of position)."""
    wanted = SLOT_POSITIONS.get(slot_name, [])
    listed = _positions(player)
    if not listed or not wanted:
        return 0
    if listed[0] == wanted[0]:
        return 3
    if listed[0] in wanted:
        return 2
    return 1 if any(p in wanted for p in listed) else 0


def assign(formation, starters: Sequence[Dict]) -> List[Dict]:
    """Put each starter in a slot of his role. Flank slots are filled first (they are the
    most specific), each by the best positional match, then by rating."""
    layout = slots(formation)
    free = list(starters)
    order = sorted(range(len(layout)), key=lambda i: (layout[i]["lane"] == "C", i))
    result: List[Optional[Dict]] = [None] * len(layout)
    for i in order:
        s = layout[i]
        candidates = [p for p in free if p.get("role") == s["role"]] or free
        if not candidates:
            continue
        best = max(candidates, key=lambda p: (_match(s["slot"], p), p.get("rating", 0), str(p.get("name", ""))))
        free.remove(best)
        result[i] = {**s, "player": best, "natural": _match(s["slot"], best) > 0}
    return [r for r in result if r is not None]


def assign_in_order(formation, starters: Sequence[Dict]) -> List[Dict]:
    """The coach's own placement (v6-C2, Part B): starters[i] plays in slots(formation)[i]. Every player must belong to
    his slot's line - a midfielder can never fill a defender's spot - else ValueError. Same shape as assign()."""
    layout = slots(formation)
    if len(starters) != len(layout):
        raise ValueError(f"A {formation} needs {len(layout)} players in slot order, got {len(starters)}")
    out = []
    for s, p in zip(layout, starters):
        if p.get("role") != s["role"]:
            raise ValueError(f"{p.get('name', 'That player')} is a {str(p.get('role', '')).lower()} and cannot take the "
                             f"{s['slot']} spot ({s['role'].lower()}s only)")
        out.append({**s, "player": p, "natural": _match(s["slot"], p) > 0})
    return out


def lane_ratings(assigned: Sequence[Dict]) -> Dict[str, Dict[str, float]]:
    """Attack and defence rating (0-10) per lane from the players in that lane's slots.
    Attack weighs attackers and midfielders most, defence weighs defenders and midfielders."""
    attack_w = {"Attacker": 1.0, "Midfielder": 0.7, "Defender": 0.35, "Goalkeeper": 0.0}
    defence_w = {"Defender": 1.0, "Midfielder": 0.6, "Attacker": 0.2, "Goalkeeper": 0.5}
    out = {}
    for lane in LANES:
        members = [a for a in assigned if a["lane"] == lane]
        def avg(weights):
            pairs = [(weights[m["role"]], m["player"].get("rating", 6.0)) for m in members if weights[m["role"]] > 0]
            total = sum(w for w, _ in pairs)
            return round(sum(w * r for w, r in pairs) / total, 2) if total else 5.0
        out[lane] = {"attack": avg(attack_w), "defence": avg(defence_w)}
    return out
