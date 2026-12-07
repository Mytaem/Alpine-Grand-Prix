"""Sector timing presentation data. Durations are measured by the fixed-step race."""
import math


def sector_rows(car):
    """(duration, personal-best comparison) for the current or just-finished lap.

    Keep the preceding lap's remaining sectors visible until they are replaced.
    Compare each displayed sector only with laps completed before that sector's lap.
    """
    rows = []
    previous = car.sector_history[-1] if car.sector_history else (None,) * 3
    for i, split in enumerate(car.sector_splits):
        if split is not None:
            before = car.sector_splits[i - 1] if i else 0.
            duration = split - before if before is not None else None
            history = car.sector_history
        else:
            duration = previous[i]
            history = car.sector_history[:-1]
        best = min((lap[i] for lap in history if lap[i] is not None), default=math.inf)
        delta = duration - best if duration is not None and math.isfinite(best) else None
        rows.append((duration, delta))
    return rows


def ideal_lap(car):
    """Sum of the best completed sector times in this race, or None without all three."""
    best = [min((lap[i] for lap in car.sector_history if lap[i] is not None),
                default=math.inf) for i in range(3)]
    return sum(best) if all(math.isfinite(v) for v in best) else None
