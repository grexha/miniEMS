"""Heat pump watch – the rules, as pure functions (docs/user/waermepumpen-waechter.md).

Strictly read-only: nothing here (or in heat_pump_watcher.py, which feeds
these functions) ever calls a service or writes to the heat pump.

Input is Home Assistant's long-term statistics in hour buckets, merged into
one row per hour (``merge_hours``). Every check returns ``Finding`` objects;
the texts exist in German and English like in reason_text.py.

A finding's ``key`` decides whether it is new: findings about an event carry
the event's date, findings about a lasting condition (room too cold, sensor
dead) do not – see PERSISTENT_RULES.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable

# Fewer hours than this with flow setpoint and outdoor temperature: no checks.
MIN_HOURS_PER_DAY = 20
# Pause hours at most this far apart belong to the same heating pause.
PAUSE_MAX_GAP_H = 3
# A sensor that reported nothing for this long counts as dead …
DEAD_AFTER = timedelta(hours=24)
# … and one that is unavailable for this long; shorter outages (HA or the
# heat pump integration restarting during the check) are normal.
UNAVAILABLE_AFTER = timedelta(hours=1)
# Weekly evaluation: an hour counts as pure heating from this runtime (h).
PURE_HEATING_RUNTIME_H = 0.95
TEMP_CLASS_K = 3
MIN_HOURS_PER_CLASS = 5
# R8: what is usual comes from the days before, or from the reference period.
BASELINE_DAYS = 28
MIN_BASELINE_DAYS = 10
# Not judged further than this outside the temperatures the baseline has seen:
# in hard frost the consumption rises faster than the line.
BASELINE_MARGIN_K = 2.0
# Besides excess_pct, the excess must be this many times the usual scatter.
EXCESS_SPREADS = 1.5

_UNAVAILABLE = ("unavailable", "unknown", "", None)

# Conditions that last: reported once, again only after they were gone.
PERSISTENT_RULES = frozenset({"R4", "R5", "R8"})
# Pushed at once; everything else only shows up on the page.
URGENT_RULES = frozenset({"R1", "R4", "R5", "R7", "R8"})


@dataclass(frozen=True)
class Room:
    name: str
    entity_id: str
    target_c: float | None = None    # None = only checked for a dead sensor


@dataclass(frozen=True)
class Limits:
    heating_limit_c: float = 15.0
    pause_setpoint_c: float = 20.0
    pause_min_h: int = 4
    jump_k: float = 3.0
    max_starts: int = 6
    room_delta_k: float = 1.0
    excess_pct: float = 20.0


@dataclass(frozen=True)
class Finding:
    rule: str
    key: str
    de: str
    en: str
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def urgent(self) -> bool:
        return self.rule in URGENT_RULES

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "key": self.key, "urgent": self.urgent,
                "text": {"de": self.de, "en": self.en}, "data": self.data}


@dataclass(frozen=True)
class Change:
    """R6: a setting that was changed. Logged, never a finding."""
    ts: datetime
    what: str            # "offset" | "room_setpoint" | "energy_manager"
    old: str
    new: str

    def to_dict(self) -> dict[str, Any]:
        return {"ts": self.ts.isoformat(timespec="seconds"), "what": self.what,
                "old": self.old, "new": self.new}


# One row per hour: role → {"mean": …, "min": …, "max": …, "change": …}
Row = dict[str, dict[str, float]]
Hours = dict[datetime, Row]


# ── Input ────────────────────────────────────────────────────────────────────

def parse_rooms(raw: str) -> tuple[list[Room], list[str]]:
    """"Name:sensor.x:21.5, Name:sensor.y" → rooms and the parts not understood."""
    rooms: list[Room] = []
    bad: list[str] = []
    for part in (p.strip() for p in (raw or "").split(",")):
        if not part:
            continue
        bits = [b.strip() for b in part.split(":")]
        target: float | None = None
        ok = len(bits) in (2, 3) and bool(bits[0]) and bits[1].startswith("sensor.")
        if ok and len(bits) == 3 and bits[2]:
            try:
                target = float(bits[2])
            except ValueError:
                ok = False
            else:
                ok = 5.0 <= target <= 35.0
        if ok:
            rooms.append(Room(bits[0], bits[1], target))
        else:
            bad.append(part)
    return rooms, bad


def merge_hours(stats: dict[str, list[dict[str, Any]]], roles: dict[str, str]) -> Hours:
    """HA statistics per entity → one row per local hour. ``roles``: role → entity."""
    out: Hours = {}
    for role, entity in roles.items():
        for r in stats.get(entity) or []:
            if r.get("start") is None:
                continue
            values = {k: float(r[k]) for k in ("mean", "min", "max", "change")
                      if r.get(k) is not None}
            if values:
                ts = datetime.fromtimestamp(r["start"] / 1000).astimezone()
                out.setdefault(ts, {})[role] = values
    return dict(sorted(out.items(), key=lambda kv: kv[0].timestamp()))


def of_day(hours: Hours, day: date) -> Hours:
    return {ts: row for ts, row in hours.items() if ts.date() == day}


def hours_in_day(day: date) -> int:
    """24, except on the two days the clock changes."""
    start = datetime.combine(day, datetime.min.time()).astimezone()
    end = datetime.combine(day + timedelta(days=1), datetime.min.time()).astimezone()
    return round((end.timestamp() - start.timestamp()) / 3600)


def _get(row: Row, role: str, kind: str = "mean") -> float | None:
    return row.get(role, {}).get(kind)


def usable_hours(hours: Hours, day: date) -> int:
    return sum(1 for row in of_day(hours, day).values()
               if _get(row, "flow_setpoint") is not None and _get(row, "ambient") is not None)


def _num(v: float, digits: int = 1) -> tuple[str, str]:
    """(German, English) spelling of a number."""
    s = f"{v:.{digits}f}"
    return s.replace(".", ","), s


# ── R1 – heating pause ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class Pause:
    start: datetime      # start of the first pause hour
    end: datetime        # end of the last pause hour
    hours: int           # hours with a pause in them, without the gaps in between


def find_pauses(hours: Hours, limits: Limits) -> list[Pause]:
    pauses: list[Pause] = []
    for ts, row in hours.items():
        # The minimum, not the mean: the hours in which a pause begins and ends
        # belong to it. Short dips do not add up to pause_min_h.
        setpoint, ambient = _get(row, "flow_setpoint", "min"), _get(row, "ambient")
        if setpoint is None or ambient is None:
            continue
        if setpoint >= limits.pause_setpoint_c or ambient >= limits.heating_limit_c:
            continue
        end = ts + timedelta(hours=1)
        last = pauses[-1] if pauses else None
        if last and (ts.timestamp() - last.end.timestamp()) / 3600 <= PAUSE_MAX_GAP_H:
            pauses[-1] = Pause(last.start, end, last.hours + 1)
        else:
            pauses.append(Pause(ts, end, 1))
    return [p for p in pauses if p.hours >= limits.pause_min_h]


def check_pauses(hours: Hours, day: date, limits: Limits) -> list[Finding]:
    """Pauses touching ``day``. ``hours`` should reach back further, so that a
    pause over midnight is seen as one."""
    return [pause_finding(p, hours, limits) for p in find_pauses(hours, limits)
            if p.start.date() <= day <= (p.end - timedelta(hours=1)).date()]


def pause_finding(p: Pause, hours: Hours, limits: Limits) -> Finding:
    """``hours``: the window the pause was found in."""
    first, last = next(iter(hours)), next(reversed(hours))
    # Cut off by the window: the real start is unknown and would move
    # every day, so the key must not contain it.
    key = "R1:ongoing" if p.start == first else f"R1:{p.start.isoformat()}"
    span = f"{p.start:%d.%m. %H:%M} – {p.end:%d.%m. %H:%M}"
    running = p.end == last + timedelta(hours=1)   # not over when checked
    least = ("mindestens ", "at least ") if running else ("", "")
    return Finding(
        "R1", key,
        f"Heizpause von {least[0]}{p.hours} h ({span}), obwohl es draußen kälter als "
        f"{_num(limits.heating_limit_c, 0)[0]} °C war",
        f"Heating paused for {least[1]}{p.hours} h ({span}) although it was colder than "
        f"{_num(limits.heating_limit_c, 0)[1]} °C outside",
        {"start": p.start.isoformat(), "end": p.end.isoformat(), "hours": p.hours,
         "running": running})


# ── R2 – jump in the flow setpoint ───────────────────────────────────────────

def _moved(row: Row, role: str) -> bool:
    lo, hi = _get(row, role, "min"), _get(row, role, "max")
    return lo is not None and hi is not None and hi - lo > 0.01


def find_jumps(hours: Hours, limits: Limits) -> list[tuple[datetime, float]]:
    out = []
    for ts, row in hours.items():
        lo, hi = _get(row, "flow_setpoint", "min"), _get(row, "flow_setpoint", "max")
        if lo is None or hi is None or lo <= limits.pause_setpoint_c:
            continue
        # Setpoints are in 0.1 K steps: 3.0 K must not fail on 2.9999.
        if hi - lo < limits.jump_k - 1e-6:
            continue
        if _moved(row, "offset") or _moved(row, "room_setpoint"):
            continue
        out.append((ts, hi - lo))
    return out


def check_jumps(hours: Hours, day: date, limits: Limits) -> list[Finding]:
    jumps = find_jumps(of_day(hours, day), limits)
    if not jumps:
        return []
    top = max(k for _, k in jumps)
    at = ", ".join(f"{ts:%H}" for ts, _ in jumps)
    n = len(jumps)
    return [Finding(
        "R2", f"R2:{day}",
        f"Vorlauf-Soll am {day:%d.%m.} um bis zu {_num(top)[0]} K gesprungen "
        f"({n}×, Stunde {at}), ohne dass Offset oder Raumsoll geändert wurde",
        f"Flow setpoint jumped by up to {_num(top)[1]} K on {day:%d.%m.} "
        f"({n}×, hour {at}) without a change of offset or room setpoint",
        {"hours": [ts.isoformat() for ts, _ in jumps], "max_k": round(top, 1)})]


# ── R3 – many compressor starts, R7 – heating rod ────────────────────────────

def _sum(rows: Iterable[Row], role: str) -> float:
    return sum(_get(r, role, "change") or 0.0 for r in rows)


def check_starts(hours: Hours, day: date, limits: Limits) -> list[Finding]:
    n = round(_sum(of_day(hours, day).values(), "starts"))
    if n <= limits.max_starts:
        return []
    return [Finding("R3", f"R3:{day}",
                    f"{n} Verdichterstarts am {day:%d.%m.} (Grenze {limits.max_starts})",
                    f"{n} compressor starts on {day:%d.%m.} (limit {limits.max_starts})",
                    {"starts": n})]


def check_heating_rod(hours: Hours, day: date) -> list[Finding]:
    h = _sum(of_day(hours, day).values(), "heating_rod")
    if h <= 0:
        return []
    de, en = _num(h, 2)
    return [Finding("R7", f"R7:{day}", f"Heizstab lief am {day:%d.%m.} ({de} h)",
                    f"Heating rod ran on {day:%d.%m.} ({en} h)", {"runtime_h": round(h, 2)})]


# ── R4 – room too cold ───────────────────────────────────────────────────────

def room_role(room: Room) -> str:
    return f"room:{room.entity_id}"


def _day_mean(hours: Hours, day: date, role: str) -> float | None:
    v = [m for r in of_day(hours, day).values() if (m := _get(r, role)) is not None]
    return sum(v) / len(v) if len(v) >= MIN_HOURS_PER_DAY else None


def check_rooms(hours: Hours, day: date, rooms: list[Room], limits: Limits) -> list[Finding]:
    out = []
    for room in rooms:
        if room.target_c is None:
            continue
        means = [_day_mean(hours, d, room_role(room)) for d in (day - timedelta(days=1), day)]
        if any(m is None or m >= room.target_c - limits.room_delta_k for m in means):
            continue
        (m_de, m_en), (t_de, t_en) = _num(means[1]), _num(room.target_c)
        out.append(Finding(
            "R4", f"R4:{room.entity_id}",
            f"{room.name} ist seit mindestens 2 Tagen zu kalt: {m_de} °C statt {t_de} °C",
            f"{room.name} has been too cold for at least 2 days: {m_en} °C instead of {t_en} °C",
            {"mean_c": round(means[1], 1), "target_c": room.target_c}))
    return out


# ── R5 – dead sensor ─────────────────────────────────────────────────────────

def _ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else None


def check_sensors(states: dict[str, dict[str, Any]], entities: dict[str, str],
                  live: set[str], now: datetime) -> list[Finding]:
    """``entities``: entity → label. ``live``: entities that must keep
    reporting; counters and settings may rightly stay unchanged for days."""
    out = []
    for entity, label in entities.items():
        st = states.get(entity)
        if st is None:
            why = ("gibt es in Home Assistant nicht", "does not exist in Home Assistant")
        elif st.get("state") in _UNAVAILABLE:
            since = _ts(st.get("last_changed"))
            if since is not None and now - since < UNAVAILABLE_AFTER:
                continue
            why = ("ist nicht verfügbar", "is unavailable")
        else:
            seen = _ts(st.get("last_reported") or st.get("last_updated"))
            if entity not in live or seen is None or now - seen < DEAD_AFTER:
                continue
            why = ("liefert seit über 24 h keine Werte", "has not reported for over 24 h")
        out.append(Finding("R5", f"R5:{entity}", f"Fühler {label} {why[0]}",
                           f"Sensor {label} {why[1]}", {"entity_id": entity}))
    return out


# ── R6 – settings that were changed ──────────────────────────────────────────

def _same(a: str, b: str) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except ValueError:
        return a == b


def find_changes(history: list[dict[str, Any]], what: str, day: date) -> list[Change]:
    """``history``: [{"ts": datetime, "state": str}, …], oldest first, starting
    with the state before ``day``. Outages in between are not a change."""
    out: list[Change] = []
    prev: str | None = None
    for h in history:
        state = h.get("state")
        if state in _UNAVAILABLE:
            continue
        if prev is not None and not _same(prev, state) and h["ts"].astimezone().date() == day:
            out.append(Change(h["ts"].astimezone(), what, prev, state))
        prev = state
    return out


# ── R8 – more electricity than usual ─────────────────────────────────────────

@dataclass(frozen=True)
class DayEnergy:
    ambient_c: float
    kwh: float


@dataclass(frozen=True)
class Baseline:
    """Energy per day over the outdoor temperature, as a straight line."""
    base_kwh: float
    per_k_kwh: float
    spread: float
    coldest_c: float
    warmest_c: float
    days: int
    heating_limit_c: float

    def expected(self, ambient_c: float) -> float | None:
        """None where the line says nothing."""
        if (ambient_c >= self.heating_limit_c
                or not self.coldest_c - BASELINE_MARGIN_K <= ambient_c <= self.warmest_c + BASELINE_MARGIN_K):
            return None
        return max(0.0, self.base_kwh + self.per_k_kwh * ambient_c)


@dataclass(frozen=True)
class Consumption:
    """Heating electricity of a day against what is usual at its temperature."""
    ambient_c: float
    kwh: float
    expected_kwh: float
    limit_kwh: float

    @property
    def excess(self) -> bool:
        return self.kwh > self.limit_kwh


def _net_kwh(rows: list[Row], plus: str, minus: str) -> float | None:
    """``plus`` without ``minus``; None if an hour is missing, because the
    counter then catches up later and the day would look too low or too high."""
    needed = [plus, minus] if any(minus in r for r in rows) else [plus]
    if any(_get(r, role, "change") is None for r in rows for role in needed):
        return None
    return _sum(rows, plus) - _sum(rows, minus)


def daily_energy(hours: Hours, plus: str = "power", minus: str = "hw_power") -> dict[date, DayEnergy]:
    """Complete days only."""
    days: dict[date, list[Row]] = {}
    for ts, row in hours.items():
        days.setdefault(ts.date(), []).append(row)
    out = {}
    for d, rows in days.items():
        ambient = [a for r in rows if (a := _get(r, "ambient")) is not None]
        kwh = _net_kwh(rows, plus, minus)
        if kwh is not None and len(rows) >= hours_in_day(d) and len(ambient) >= MIN_HOURS_PER_DAY:
            out[d] = DayEnergy(sum(ambient) / len(ambient), kwh)
    return out


def baseline(days: Iterable[DayEnergy], limits: Limits,
             min_days: int = MIN_BASELINE_DAYS) -> Baseline | None:
    points = [(d.ambient_c, d.kwh) for d in days if d.ambient_c < limits.heating_limit_c]
    line = _line(points) if len(points) >= min_days else None
    if line is None:
        return None
    temps = [t for t, _ in points]
    return Baseline(line["base_kwh"], line["per_k_kwh"], line["spread_kwh"],
                    min(temps), max(temps), len(points), limits.heating_limit_c)


def reference_energy(daily: list[dict[str, Any]]) -> dict[date, DayEnergy]:
    """The days of an evaluated period (evaluate_period), without those with gaps."""
    return {date.fromisoformat(d["day"]): DayEnergy(d["ambient_c"], d["heating_kwh"])
            for d in daily if d["ambient_c"] is not None and not d.get("gap")}


def consumption(days: dict[date, DayEnergy], day: date, reference: dict[date, DayEnergy],
                limits: Limits) -> list[Consumption] | None:
    """The day before and ``day``; None if they cannot be judged. Neither of
    them is part of what they are compared with."""
    pair = [day - timedelta(days=1), day]
    if any(d not in days for d in pair):
        return None
    base = baseline((e for d, e in reference.items() if d not in pair), limits)
    if base is None:
        first = pair[0] - timedelta(days=BASELINE_DAYS)
        base = baseline((e for d, e in days.items() if first <= d < pair[0]), limits)
    if base is None:
        return None
    out = []
    for d in pair:
        e = base.expected(days[d].ambient_c)
        if e is None:
            return None
        out.append(Consumption(days[d].ambient_c, days[d].kwh, e,
                               e + max(e * limits.excess_pct / 100, EXCESS_SPREADS * base.spread)))
    return out


def check_consumption(judged: list[Consumption] | None) -> list[Finding]:
    if not judged or not all(c.excess for c in judged):
        return []
    c = judged[-1]
    (k_de, k_en), (e_de, e_en), (t_de, t_en) = _num(c.kwh), _num(c.expected_kwh), _num(c.ambient_c)
    return [Finding(
        "R8", "R8:power",
        f"Die Heizung braucht seit mindestens 2 Tagen mehr Strom als üblich: {k_de} kWh am Tag "
        f"statt etwa {e_de} kWh bei {t_de} °C",
        f"Heating has used more electricity than usual for at least 2 days: {k_en} kWh per day "
        f"instead of about {e_en} kWh at {t_en} °C",
        {"kwh": round(c.kwh, 1), "expected_kwh": round(c.expected_kwh, 1),
         "ambient_c": round(c.ambient_c, 1)})]


# ── Daily check ──────────────────────────────────────────────────────────────

def check_day(hours: Hours, day: date, rooms: list[Room], limits: Limits,
              pauses: bool = True) -> tuple[bool, list[Finding]]:
    """R1–R4 and R7. (False, []) when the day has too little data. Looking
    back over many days, R1 is judged over the whole period instead (pauses)."""
    if usable_hours(hours, day) < MIN_HOURS_PER_DAY:
        return False, []
    return True, [*(check_pauses(hours, day, limits) if pauses else ()), *check_jumps(hours, day, limits),
                  *check_starts(hours, day, limits), *check_rooms(hours, day, rooms, limits),
                  *check_heating_rod(hours, day)]


def checked_rules(hours: Hours, day: date, rooms: list[Room]) -> set[str]:
    """The rules with data on a complete ``day``: no finding only means
    something if the rule could look."""
    rows = of_day(hours, day).values()
    out = {"R1", "R2"}
    out |= {rule for rule, role in (("R3", "starts"), ("R7", "heating_rod"))
            if any(_get(r, role, "change") is not None for r in rows)}
    if any(room.target_c is not None and all(
            _day_mean(hours, d, room_role(room)) is not None
            for d in (day - timedelta(days=1), day)) for room in rooms):
        out.add("R4")
    return out


# ── Weekly evaluation ────────────────────────────────────────────────────────

# Without one of these an hour says nothing about the efficiency.
_EFFICIENCY_ROLES = ("thermal", "power")


def _ratio(heat: float, power: float) -> float | None:
    return round(heat / power, 2) if power > 0 else None


def is_pure_heating(row: Row) -> bool:
    return ((_get(row, "heating_runtime", "change") or 0.0) >= PURE_HEATING_RUNTIME_H
            and not _get(row, "hw_runtime", "change")
            and not _get(row, "defrost_runtime", "change")
            and _get(row, "ambient") is not None
            and all(_get(row, r, "change") is not None for r in _EFFICIENCY_ROLES))


def efficiency_by_temp(hours: Hours) -> list[dict[str, Any]]:
    """Heat / electricity of pure heating hours, per 3 K of outdoor temperature."""
    classes: dict[int, list[Row]] = {}
    for row in hours.values():
        if is_pure_heating(row):
            lo = math.floor(row["ambient"]["mean"] / TEMP_CLASS_K) * TEMP_CLASS_K
            classes.setdefault(lo, []).append(row)
    return [{"from_c": lo, "to_c": lo + TEMP_CLASS_K, "hours": len(rows),
             "cop": _ratio(_sum(rows, "thermal"), _sum(rows, "power"))}
            for lo, rows in sorted(classes.items()) if len(rows) >= MIN_HOURS_PER_CLASS]


def _line(points: list[tuple[float, float]]) -> dict[str, float] | None:
    """Least squares y = base + slope · x; None without a spread in x."""
    if len(points) < 5:
        return None
    mx = sum(x for x, _ in points) / len(points)
    my = sum(y for _, y in points) / len(points)
    var = sum((x - mx) ** 2 for x, _ in points)
    if var < 1.0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / var
    base = my - slope * mx
    spread = math.sqrt(sum((y - base - slope * x) ** 2 for x, y in points) / len(points))
    return {"base_kwh": round(base, 2), "per_k_kwh": round(slope, 3), "spread_kwh": round(spread, 2)}


def evaluate_period(hours: Hours, first: date, last: date, limits: Limits) -> dict[str, Any]:
    """Efficiency and counts of ``first`` … ``last`` (both included). Totals use
    complete days only."""
    window = {ts: r for ts, r in hours.items() if first <= ts.date() <= last}
    days: dict[date, list[Row]] = {}
    for ts, row in window.items():
        days.setdefault(ts.date(), []).append(row)
    days = {d: rows for d, rows in days.items() if len(rows) >= hours_in_day(d)}
    rows = [r for rs in days.values() for r in rs]

    daily = []
    for d, rs in days.items():
        amb = [a for r in rs if (a := _get(r, "ambient")) is not None]
        daily.append({
            "day": str(d),
            "ambient_c": round(sum(amb) / len(amb), 1) if amb else None,
            "heating_kwh": round(_sum(rs, "power") - _sum(rs, "hw_power"), 2),
            "pv_kwh": round(_sum(rs, "pv"), 1) if any("pv" in r for r in rs) else None,
            "gap": _net_kwh(rs, "power", "hw_power") is None,
        })
    known = [d for d in daily if d["ambient_c"] is not None]
    return {
        "from": str(first), "to": str(last), "days": len(days),
        "ambient_c": round(sum(d["ambient_c"] for d in known) / len(known), 1) if known else None,
        "cop": _ratio(_sum(rows, "thermal"), _sum(rows, "power")),
        "hw_cop": _ratio(_sum(rows, "hw_thermal"), _sum(rows, "hw_power")),
        "starts": round(_sum(rows, "starts")),
        "defrosts": round(_sum(rows, "defrosts")),
        "pause_hours": sum(1 for r in rows if (s := _get(r, "flow_setpoint")) is not None
                           and s < limits.pause_setpoint_c),
        "classes": efficiency_by_temp(window),
        "heating_line": _line([(d["ambient_c"], d["heating_kwh"]) for d in known]),
        "daily": daily,
    }


def compare(week: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    """The week against the reference period at the same outdoor temperature."""
    ref_by = {c["from_c"]: c for c in ref["classes"]}
    classes = []
    for c in week["classes"]:
        r = ref_by.get(c["from_c"])
        if r and r["cop"] and c["cop"]:
            classes.append({**c, "ref_cop": r["cop"], "ref_hours": r["hours"],
                            "delta_pct": round((c["cop"] / r["cop"] - 1) * 100, 1)})
    out: dict[str, Any] = {"from": ref["from"], "to": ref["to"], "classes": classes,
                           "delta_pct": None, "expected_kwh": None, "actual_kwh": None}
    if classes:
        total = sum(c["hours"] for c in classes)
        out["delta_pct"] = round(sum(c["delta_pct"] * c["hours"] for c in classes) / total, 1)
    line = ref.get("heating_line")
    known = [d for d in week["daily"] if d["ambient_c"] is not None]
    if line and known:
        out["expected_kwh"] = round(sum(max(0.0, line["base_kwh"] + line["per_k_kwh"] * d["ambient_c"])
                                        for d in known), 1)
        out["actual_kwh"] = round(sum(d["heating_kwh"] for d in known), 1)
    return out
