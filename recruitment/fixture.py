"""
Build a schema-faithful CSV of SYNTHETIC recruitment scores from players_21.csv (fixed seed).

    python -m recruitment.fixture                     # full size: every CSV row (18,944 ids)
    python -m recruitment.fixture --rows 1500         # a small one that still has every case
    python -m recruitment.fixture --append --version FIXTURE-synthetic-2 --scored-at 2026-02-01T09:00:00
    python -m recruitment.fixture --append --version FIXTURE-broken-3 --scored-at 2026-03-01T09:00:00 --break truncate

(v6-C8: a tool of the recruitment service; it reads the dataset file, which the running service never does.)

The values are NOT the owner's model: model_version starts with FIXTURE and the model values are the
market value times seeded random noise. It contains every case the real table has: ids with no app
player (no club) and, like the live table (first live check, 16 Nov 2026), no model value for them,
market value 0 with Infinity and NaN gaps, unclustered goalkeepers, and all four clusters.
"""
from __future__ import annotations

import argparse
import csv
import math
import random
from pathlib import Path
from typing import Dict, List, Optional

from recruitment import config
from recruitment.source import COLUMNS

DEFAULT_OUT = Path(config.PLAYERS_CSV).parent.parent / "recruitment_scores_FIXTURE.csv"
DEFAULT_VERSION = "FIXTURE-synthetic-1"
DEFAULT_SCORED_AT = "2026-01-15T09:00:00"
CLUSTERS = {-1: "Unclustered", 0: "Development/High-Risk Assets", 1: "Premium Blue-Chip Assets",
            2: "Highly Efficient Mid-Tier Talents", 3: "Elite Veteran Performance Units"}
GROUPS = {"GK": "GK", "CB": "DEF", "LB": "DEF", "RB": "DEF", "LWB": "DEF", "RWB": "DEF", "CDM": "MID", "CM": "MID",
          "CAM": "MID", "LM": "MID", "RM": "MID"}
NOISE_SD = 0.30               # synthetic: log-normal spread of model / market


def _num(text, default=0.0) -> float:
    try:
        return float(str(text).strip() or default)
    except ValueError:
        return default


def build_rows(csv_path=None, version: str = DEFAULT_VERSION, scored_at: str = DEFAULT_SCORED_AT,
               seed: int = 1) -> List[Dict[str, object]]:
    out = []
    with open(csv_path or config.PLAYERS_CSV, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            sid = int(_num(r.get("sofifa_id")))
            first = (r.get("player_positions") or "").split(",")[0].strip().upper()
            group = GROUPS.get(first, "ATT")
            age, overall = int(_num(r.get("age"), 25)), int(_num(r.get("overall"), 60))
            market = _num(r.get("value_eur"))
            has_club = bool((r.get("club_name") or "").strip())
            rng = random.Random(f"{seed}:{sid}")
            if not has_club:
                model, gap = None, None                          # the live table leaves players without a club unscored
            elif market > 0:
                bias = 0.12 if age < 23 else (-0.08 if age > 30 else 0.0)
                model = max(1000.0, round(market * math.exp(rng.gauss(bias, NOISE_SD)) / 1000) * 1000)
                gap = (model - market) / market * 100
            else:
                model = max(1000.0, round(rng.uniform(50_000, 400_000) / 1000) * 1000)
                gap = math.inf if sid % 2 else math.nan          # the table has both for a market value of 0
            if group == "GK":
                cluster = -1
            elif market >= 30_000_000:
                cluster = 1
            elif age >= 30 and overall >= 76:
                cluster = 3
            elif age <= 23 and market < 3_000_000:
                cluster = 0
            else:
                cluster = 2
            out.append({"sofifa_id": sid, "short_name": r.get("short_name", ""), "age": age, "position_group": group,
                        "market_value_eur": int(market), "model_value_eur": None if model is None else int(model),
                        "value_gap_pct": gap if gap is None or not math.isfinite(gap) else round(gap, 4),
                        "cluster_id": cluster, "cluster_name": CLUSTERS[cluster], "is_anomaly": 0,
                        "is_goalkeeper": int(group == "GK"), "model_version": version, "scored_at": scored_at,
                        "_has_club": has_club})
    return out


def small(rows: List[Dict[str, object]], n: int) -> List[Dict[str, object]]:
    """A subset of about n rows that still has every case."""
    picks, seen = [], set()

    def take(pred, k):
        have = sum(1 for p in picks if pred(p))
        for r in rows:
            if have >= k:
                break
            if r["sofifa_id"] not in seen and pred(r):
                picks.append(r); seen.add(r["sofifa_id"]); have += 1
    take(lambda r: not r["_has_club"], 10)
    take(lambda r: r["market_value_eur"] == 0 and r["_has_club"] and math.isinf(r["value_gap_pct"]), 5)
    take(lambda r: r["market_value_eur"] == 0 and r["_has_club"] and math.isnan(r["value_gap_pct"]), 5)
    take(lambda r: r["cluster_id"] == -1, 20)
    for c in (0, 1, 2, 3):
        take(lambda r, c=c: r["cluster_id"] == c, 20)
    take(lambda r: True, n)
    return picks


def breakage(rows: List[Dict[str, object]], kind: Optional[str]) -> List[Dict[str, object]]:
    if kind == "truncate":
        return rows[: len(rows) * 3 // 10]
    if kind == "bad_model":
        rows = [dict(r) for r in rows]
        for r in [r for r in rows if r.get("_has_club", True)][:3]:   # app players: rows without one are skipped
            r["model_value_eur"] = 0
        return rows
    if kind == "duplicate":
        return rows + [dict(rows[0])]
    return rows


def write(rows: List[Dict[str, object]], path, append: bool = False) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not (append and path.exists())
    fmt = lambda v: ("Infinity" if v > 0 else "-Infinity") if isinstance(v, float) and math.isinf(v) else \
        ("NaN" if isinstance(v, float) and math.isnan(v) else v)
    with open(path, "w" if new else "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(COLUMNS)
        for r in rows:
            w.writerow([fmt(r[c]) for c in COLUMNS])
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write a synthetic recruitment_scores CSV (not the owner's model).")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--rows", type=int, default=0, help="about this many rows (0 = every CSV row)")
    ap.add_argument("--version", default=DEFAULT_VERSION)
    ap.add_argument("--scored-at", default=DEFAULT_SCORED_AT)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--append", action="store_true", help="add a version to an existing file")
    ap.add_argument("--break", dest="broken", choices=["truncate", "bad_model", "duplicate"])
    args = ap.parse_args(argv)
    rows = build_rows(version=args.version, scored_at=args.scored_at, seed=args.seed)
    if args.rows:
        rows = small(rows, args.rows)
    rows = breakage(rows, args.broken)
    path = write(rows, args.out, args.append)
    print(f"Wrote {len(rows):,} synthetic rows of {args.version} to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
