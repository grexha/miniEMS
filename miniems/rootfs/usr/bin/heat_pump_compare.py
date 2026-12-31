"""Heat pump watch, before and after a change: the days before a day against
the days after it, at the same outdoor temperature
(docs/user/waermepumpen-waechter.md, "Vorher und nachher").

Pure functions on hour rows (heat_pump_watch.Hours), read-only like the rest of
the watch. The day of the change itself belongs to neither side.
"""
from __future__ import annotations

import math
import statistics
from datetime import date, timedelta
from typing import Any

from heat_pump_watch import (
    MIN_HOURS_PER_CLASS,
    TEMP_CLASS_K,
    Hours,
    Limits,
    Room,
    Row,
    baseline,
    compare,
    daily_energy,
    evaluate_period,
    is_pure_heating,
    room_role,
)

DEFAULT_DAYS = 14
MIN_DAYS = 3
MAX_DAYS = 60
# Fewer complete days than this on one side: shown, but marked as too few.
ENOUGH_DAYS = 7
MIN_HOURS_FOR_DAY_COP = 3
SETTINGS = ("offset", "room_setpoint")
_MOVED_K = 0.01


def periods(day: date, days: int, today: date) -> tuple[tuple[date, date], tuple[date, date]]:
    """((first, last) before, (first, last) after); after ends yesterday at the latest."""
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise ValueError(f"days must be between {MIN_DAYS} and {MAX_DAYS}")
    after = day + timedelta(days=1), min(day + timedelta(days=days), today - timedelta(days=1))
    if after[1] < after[0]:
        raise ValueError("at least one full day must have passed since the change")
    return (day - timedelta(days=days), day - timedelta(days=1)), after


def _between(hours: Hours, period: tuple[date, date]) -> Hours:
    return {ts: row for ts, row in hours.items() if period[0] <= ts.date() <= period[1]}


def _by_temp(hours: Hours, role: str, above: float | None = None) -> dict[int, list[float]]:
    out: dict[int, list[float]] = {}
    for row in hours.values():
        ambient, value = _mean(row, "ambient"), _mean(row, role)
        if ambient is None or value is None or (above is not None and value < above):
            continue
        out.setdefault(math.floor(ambient / TEMP_CLASS_K), []).append(value)
    return {c: v for c, v in out.items() if len(v) >= MIN_HOURS_PER_CLASS}


def _mean(row: Row, role: str) -> float | None:
    return row.get(role, {}).get("mean")


def same_temp(before: Hours, after: Hours, role: str,
              above: float | None = None) -> dict[str, float] | None:
    """Mean of ``role`` on both sides, over the 3-K classes of the outdoor
    temperature that occur on both and weighted alike. None without a common one."""
    b, a = _by_temp(before, role, above), _by_temp(after, role, above)
    common = b.keys() & a.keys()
    if not common:
        return None
    total = sum(len(a[c]) for c in common)
    was = sum(sum(b[c]) / len(b[c]) * len(a[c]) for c in common) / total
    now = sum(sum(a[c]) for c in common) / total
    return {"before": round(was, 1), "after": round(now, 1), "delta": round(now - was, 1)}


def energy_per_day(before: Hours, after: Hours, plus: str, minus: str,
                   limits: Limits) -> dict[str, Any] | None:
    """kWh per day after the change against the line through the days before it.

    ``noise_pct``: differences below this also occur without any change (two
    standard errors, from the scatter of the days before)."""
    base = baseline(daily_energy(before, plus, minus).values(), limits, min_days=ENOUGH_DAYS)
    if base is None:
        return None
    pairs = [(d.kwh, e) for d in daily_energy(after, plus, minus).values()
             if (e := base.expected(d.ambient_c)) is not None]
    if not pairs:
        return None
    n = len(pairs)
    actual, expected = sum(k for k, _ in pairs) / n, sum(e for _, e in pairs) / n
    if expected <= 0:
        return None
    # The line itself used up two degrees of freedom.
    scatter = base.spread * math.sqrt(base.days / (base.days - 2))
    noise = 2 * scatter * math.sqrt(1 / n + 1 / base.days)
    return {"days": n, "actual_kwh": round(actual, 1), "expected_kwh": round(expected, 1),
            "delta_pct": round((actual / expected - 1) * 100, 1),
            "noise_pct": round(noise / expected * 100, 1),
            "clear": abs(actual - expected) > noise}


def cop_noise_pct(before: Hours, after: Hours, classes: list[dict[str, Any]]) -> float | None:
    """How far the efficiency differs by chance (two standard errors). Taken from
    whole days: the hours of a day share its weather and are not independent."""
    usual = {c["from_c"]: c["ref_cop"] for c in classes}
    error = 0.0
    for side in (before, after):
        days: dict[date, list[tuple[float, float]]] = {}
        for ts, row in side.items():
            if not is_pure_heating(row):
                continue
            cop = usual.get(math.floor(row["ambient"]["mean"] / TEMP_CLASS_K) * TEMP_CLASS_K)
            if cop:
                days.setdefault(ts.date(), []).append(
                    (row["thermal"]["change"], row["power"]["change"] * cop))
        ratios = [sum(h for h, _ in v) / e for v in days.values()
                  if len(v) >= MIN_HOURS_FOR_DAY_COP and (e := sum(x for _, x in v)) > 0]
        if len(ratios) < MIN_DAYS:
            return None
        error += statistics.variance(ratios) / len(ratios)
    return round(200 * math.sqrt(error), 1)


def moved_on(hours: Hours, role: str) -> set[date]:
    """Days on which a setting took more than one value."""
    seen: dict[date, list[float]] = {}
    for ts, row in hours.items():
        values = row.get(role, {})
        seen.setdefault(ts.date(), []).extend(v for k in ("min", "max") if (v := values.get(k)) is not None)
    out = {d for d, v in seen.items() if v and max(v) - min(v) > _MOVED_K}
    # Changed exactly at midnight: each day has one value, but not the same.
    known = sorted((d, v[0]) for d, v in seen.items() if v and d not in out)
    out |= {d2 for (d1, a), (d2, b) in zip(known, known[1:])
            if d2 - d1 == timedelta(days=1) and abs(a - b) > _MOVED_K}
    return out


def compare_change(hours: Hours, day: date, before: tuple[date, date], after: tuple[date, date],
                   rooms: list[Room], limits: Limits) -> dict[str, Any]:
    b, a = _between(hours, before), _between(hours, after)
    was, now = evaluate_period(b, *before, limits), evaluate_period(a, *after, limits)
    efficiency = compare(now, was)
    noise = cop_noise_pct(b, a, efficiency["classes"])
    delta = efficiency["delta_pct"]
    side = ("from", "to", "days", "ambient_c", "starts", "pause_hours")
    return {
        "day": str(day),
        "before": {k: was[k] for k in side}, "after": {k: now[k] for k in side},
        "enough": min(was["days"], now["days"]) >= ENOUGH_DAYS,
        "cop": {"delta_pct": delta, "noise_pct": noise, "classes": efficiency["classes"],
                "clear": delta is not None and noise is not None and abs(delta) > noise},
        "power": energy_per_day(b, a, "power", "hw_power", limits),
        "heat": energy_per_day(b, a, "thermal", "hw_thermal", limits),
        # Hours with the heating paused would pull the mean down.
        "flow": same_temp(b, a, "flow_setpoint", limits.pause_setpoint_c),
        "rooms": [{"name": r.name, **t} for r in rooms
                  if (t := same_temp(b, a, room_role(r))) is not None],
        "other_changes": sorted({(str(d), role) for role in SETTINGS
                                 for d in moved_on(hours, role) if d != day}),
    }
