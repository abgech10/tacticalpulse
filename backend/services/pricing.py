"""
Player pricing (Category C3, part 1: the starting price).

price = 4.0 + 10.0 * (0.7 * ability + 0.3 * market)      -> 4.0M .. 14.0M, one decimal
  ability = overall rating scaled 55..93  -> 0..1
  market  = log(value_eur) scaled 200k..105.5M -> 0..1  (log, because values span 3 orders of magnitude)

Ability dominates because ratings are what win simulated matches; the market term keeps the
dataset's sense of who is a star. With a 100M budget a 16-player squad averages 6.25M, about a
65-rated player, so buying stars forces cheaper picks elsewhere.
"""
import math

MIN_PRICE, PRICE_RANGE = 4.0, 10.0
OVERALL_LOW, OVERALL_HIGH = 55, 93
VALUE_LOW, VALUE_HIGH = 200_000, 105_500_000


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def initial_price(overall: int, value_eur: int) -> float:
    ability = _clamp01((overall - OVERALL_LOW) / (OVERALL_HIGH - OVERALL_LOW))
    market = _clamp01((math.log(max(value_eur, 1)) - math.log(VALUE_LOW))
                      / (math.log(VALUE_HIGH) - math.log(VALUE_LOW)))
    return round(MIN_PRICE + PRICE_RANGE * (0.7 * ability + 0.3 * market), 1)
