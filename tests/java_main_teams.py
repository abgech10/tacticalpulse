"""The two teams from the original Java Main.java, as engine dicts (used as a regression fixture)."""
def P(name, rating, stamina, role, starter, aggr, inj, num, age=25):
    return {"name": name, "age": age, "role": role, "rating": rating, "stamina": stamina, "aggression": aggr,
            "injury_prone": inj, "conduct": True, "is_starter": starter, "shirt_number": num}
def home():
    s = [P("Alpha-GK", 8, 9.0, "Goalkeeper", True, False, False, 9)]
    s += [P(f"Alpha-DEF{i}", 6, 8.5+i*0.2, "Defender", True, False, True, 9) for i in range(4)]
    s += [P(f"Alpha-MID{i}", 9, 8.0+i*0.2, "Midfielder", True, True, True, 8) for i in range(3)]
    s += [P(f"Alpha-ATT{i}", 9, 9.0+i*0.1, "Attacker", True, True, True, 7) for i in range(3)]
    b = [P("Alpha-Bench1", 6, 7.5, "Defender", False, False, True, 6), P("Alpha-Bench2", 7, 7.8, "Midfielder", False, True, True, 7),
         P("Alpha-Bench3", 8, 8.0, "Attacker", False, True, True, 8), P("Alpha-BenchGK", 7, 7.0, "Goalkeeper", False, False, False, 7)]
    return {"name": "Alpha FC", "formation": (4,3,3), "league_strength": 7, "coach_rating": 8, "starters": s, "bench": b}
def away():
    s = [P("Beta-GK", 7, 8.5, "Goalkeeper", True, False, False, 8)]
    s += [P(f"Beta-DEF{i}", 6, 7.0+i*0.2, "Defender", True, False, True, 8) for i in range(3)]
    s += [P(f"Beta-MID{i}", 7, 8.0+i*0.1, "Midfielder", True, True, True, 7) for i in range(5)]
    s += [P(f"Beta-ATT{i}", 7, 8.5-i*0.2, "Attacker", True, True, True, 6) for i in range(2)]
    b = [P("Beta-Bench1", 6, 7.3, "Defender", False, False, True, 7), P("Beta-Bench2", 7, 7.7, "Midfielder", False, True, True, 6),
         P("Beta-Bench3", 8, 8.1, "Attacker", False, True, True, 8), P("Beta-BenchGK", 6, 6.8, "Goalkeeper", False, False, False, 7)]
    return {"name": "Beta United", "formation": (3,5,2), "league_strength": 8, "coach_rating": 7, "starters": s, "bench": b}
REF = {"rating": 8, "patience": False}
