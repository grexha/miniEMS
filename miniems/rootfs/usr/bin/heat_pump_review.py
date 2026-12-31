"""Heat pump watch, looking back: the daily checks and the weekly evaluation for
a past period, on request (docs/user/waermepumpen-waechter.md, "Rückblick").

Read-only like the rest of the watch, and without side effects on it: no push,
no event log entry, nothing in the HA sensor, and no finding counts as already
reported. The only thing it adds to the watch are weeks not evaluated yet.

R5 and R6 are left out: they judge the current state and the short-lived state
history, not the long-term statistics.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from heat_pump_watch import (
    BASELINE_DAYS,
    PERSISTENT_RULES,
    Finding,
    Hours,
    check_consumption,
    check_day,
    checked_rules,
    consumption,
    find_pauses,
    of_day,
    pause_finding,
)

if TYPE_CHECKING:
    from heat_pump_watcher import HeatPumpWatcher

_LOGGER = logging.getLogger(__name__)

REVIEW_KEY = "hp_watch_review"
MAX_DAYS = 200
CHUNK_DAYS = 14
LEAD_DAYS = 7            # a pause that began before the period
RULES = ("R1", "R2", "R3", "R4", "R7", "R8")
_PAUSE_ROLES = ("ambient", "flow_setpoint")


class ReviewError(ValueError):
    """The period cannot be checked, or a review is already running."""


class DayCollector:
    """Turns the findings of consecutive days into a list without repeats."""

    def __init__(self) -> None:
        self.findings: list[dict[str, Any]] = []
        self.checked = dict.fromkeys(RULES, 0)
        self.incomplete: list[str] = []
        self.days: list[date] = []          # with enough data
        self._lasting: dict[str, dict[str, Any]] = {}

    def add_day(self, day: date, complete: bool, findings: list[Finding], checked: set[str]) -> None:
        if not complete:
            self.incomplete.append(str(day))
            return                          # a lasting condition is not judged
        self.days.append(day)
        for rule in checked:
            self.checked[rule] += 1
        present = set()
        for f in findings:
            if f.rule not in PERSISTENT_RULES:
                self._append(day, f)
                continue
            present.add(f.key)
            if (entry := self._lasting.get(f.key)) is not None:
                entry["until"] = str(day)
            else:
                self._lasting[f.key] = self._append(day, f)
        self._lasting = {k: e for k, e in self._lasting.items()
                         if k in present or e["rule"] not in checked}

    def add_pauses(self, hours: Hours, limits: Any) -> None:
        """Every pause once, on the first day it can be judged."""
        days = set(self.days)
        for p in find_pauses(hours, limits):
            day, last = p.start.date(), (p.end - timedelta(hours=1)).date()
            while day <= last and day not in days:
                day += timedelta(days=1)
            if day <= last:
                self._append(day, pause_finding(p, hours, limits))

    def _append(self, day: date, f: Finding) -> dict[str, Any]:
        entry = {"day": str(day), "until": str(day), **f.to_dict()}
        self.findings.append(entry)
        return entry

    def result(self) -> dict[str, Any]:
        found = sorted(self.findings, key=lambda e: (e["day"], e["rule"]), reverse=True)
        return {
            "days": len(self.days), "incomplete": self.incomplete,
            "rules": [{"rule": r, "days": self.checked[r],
                       "count": sum(1 for f in found if f["rule"] == r)} for r in RULES],
            "findings": found,
        }


class HeatPumpReview:
    """One review at a time, as a background task."""

    def __init__(self, watcher: "HeatPumpWatcher") -> None:
        self._w = watcher
        self._task: asyncio.Task[None] | None = None
        self._state = "idle"                # idle | running | done | cancelled | error
        self._error: str | None = None
        self._done = self._total = 0
        self._result: dict[str, Any] | None = None

    async def restore(self) -> None:
        saved = await self._w.store.get_state(REVIEW_KEY)
        self._result = saved if isinstance(saved, dict) else None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> dict[str, Any]:
        return {"state": self._state, "error": self._error, "max_days": MAX_DAYS,
                "progress": round(100 * self._done / self._total) if self._total else 0,
                "result": self._result}

    def start(self, first: date | None, last: date | None, now: datetime) -> None:
        if self.running:
            raise ReviewError("a review is already running")
        if first is None or last is None:
            raise ReviewError("from and to must be dates (YYYY-MM-DD)")
        if last < first:
            raise ReviewError("the period ends before it begins")
        if last >= now.date():
            raise ReviewError("the period must end yesterday at the latest")
        if (last - first).days >= MAX_DAYS:
            raise ReviewError(f"at most {MAX_DAYS} days")
        self._state, self._error, self._done, self._total = "running", None, 0, 1
        self._task = asyncio.create_task(self._run(first, last, now), name="hp_watch_review")
        self._task.add_done_callback(self._finished)

    async def cancel(self) -> None:
        if self.running:
            assert self._task is not None
            self._task.cancel()
            await asyncio.wait({self._task})

    def _finished(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            self._state = "cancelled"
        elif (exc := task.exception()) is not None:
            self._state, self._error = "error", str(exc) or type(exc).__name__
            _LOGGER.warning("Heat pump review failed: %s", exc)
        else:
            self._state = "done"

    async def _run(self, first: date, last: date, now: datetime) -> None:
        weeks = self._w.missing_weeks(first, last)
        self._total = (last - first).days // CHUNK_DAYS + 1 + len(weeks)
        result = await self._days(first, last, now.date())
        new = []
        reference = await self._w.reference_result() if weeks else None
        for monday in weeks:
            week = await self._w.evaluate_week(monday, reference)
            # Without heat or electricity in the statistics there is no SPF.
            if week is not None and week["cop"]:
                new.append(week)
            self._done += 1
        # Written only now: a cancelled or failed review changes nothing.
        result |= {"from": str(first), "to": str(last), "weeks_added": len(new),
                   "checked_at": now.isoformat(timespec="seconds")}
        await self._w.add_weeks(new)
        await self._w.store.set_state(REVIEW_KEY, result)
        self._result = result
        _LOGGER.info("Heat pump review %s – %s: %d finding(s), %d week(s) added",
                     first, last, len(result["findings"]), len(new))

    async def _days(self, first: date, last: date, today: date) -> dict[str, Any]:
        w, out = self._w, DayCollector()
        roles = w.daily_roles()
        # Kept for the whole period, but only what a pause is made of.
        slim: Hours = {}

        def keep(hours: Hours) -> None:
            slim.update({ts: {r: row[r] for r in _PAUSE_ROLES if r in row}
                         for ts, row in hours.items()})

        energy = await w.energy(first - timedelta(days=BASELINE_DAYS + 1), last)
        reference = await w.reference_energy() if energy else {}
        # The day before belongs to the first day's room check (R4).
        hours = await w.hours(roles, first - timedelta(days=LEAD_DAYS), first - timedelta(days=1))
        keep(hours)
        start = first
        while start <= last:
            stop = min(start + timedelta(days=CHUNK_DAYS - 1), last)
            hours = of_day(hours, start - timedelta(days=1)) | await w.hours(roles, start, stop)
            keep(hours)
            for i in range((stop - start).days + 1):
                day = start + timedelta(days=i)
                complete, findings = check_day(hours, day, w.rooms, w.limits, pauses=False)
                checked = checked_rules(hours, day, w.rooms)
                judged = consumption(energy, day, reference, w.limits)
                if judged is not None:
                    checked.add("R8")
                    findings += check_consumption(judged)
                out.add_day(day, complete, findings, checked)
                await asyncio.sleep(0)      # the EMS loop goes first
            self._done += 1
            start = stop + timedelta(days=1)
        # One more day, so that a pause over midnight has its real length.
        after = last + timedelta(days=1)
        if after <= today:
            keep(await w.hours({r: roles[r] for r in _PAUSE_ROLES}, after, after))
        out.add_pauses(slim, w.limits)
        return out.result()
