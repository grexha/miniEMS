"""Heat pump watch – fetches the data, runs the rules once a day and reports
(docs/user/waermepumpen-waechter.md). The rules are in heat_pump_watch.py.

Read-only by construction: this module gets no service caller. It reads HA's
recorder (long-term statistics, state history) and the current states, and
writes only to the add-on's own database and event log – and, if a topic is
set, one ntfy message.

Runs as its own task next to the EMS loop, so a slow recorder query can never
delay a control decision.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable

import aiohttp

import ha_ws_api
from config_loader import parse_hhmm
from event_log import LogEntry
from heat_pump_compare import compare_change, periods
from heat_pump_review import HeatPumpReview
from heat_pump_watch import (
    BASELINE_DAYS,
    PERSISTENT_RULES,
    DayEnergy,
    Finding,
    Hours,
    Limits,
    Room,
    check_consumption,
    check_day,
    check_sensors,
    compare,
    consumption,
    daily_energy,
    evaluate_period,
    find_changes,
    merge_hours,
    parse_rooms,
    reference_energy,
    room_role,
)

if TYPE_CHECKING:
    from config_loader import Config
    from event_log import EventLog
    from store import EnergyStore

_LOGGER = logging.getLogger(__name__)

STATE_KEY = "hp_watch"
REFERENCE_KEY = "hp_watch_reference"
WINDOW_DAYS = 8           # the day itself plus a week, for pauses and streaks
CHUNK_DAYS = 14           # one recorder query; keeps a message well below 4 MB
RETRY_AFTER = timedelta(minutes=15)
TICK_SEC = 60
# HA compiles the last hour of a day shortly after midnight.
EARLIEST_RUN = time(0, 20)
KEEP_REPORTED_DAYS = 60
KEEP_FINDINGS = 60
KEEP_CHANGES = 60
KEEP_WEEKS = 60           # more than a year
MAX_REFERENCE_DAYS = 200

# role → Config field. Everything is optional; a rule without its entity is silent.
ROLE_FIELDS = {
    "ambient": "hp_watch_ambient_entity",
    "flow_setpoint": "hp_watch_flow_setpoint_entity",
    "offset": "hp_watch_offset_entity",
    "room_setpoint": "hp_watch_room_setpoint_entity",
    "starts": "hp_watch_starts_entity",
    "heating_rod": "hp_watch_heating_rod_entity",
    "thermal": "hp_watch_thermal_entity",
    "power": "hp_watch_power_entity",
    "hw_thermal": "hp_watch_hw_thermal_entity",
    "hw_power": "hp_watch_hw_power_entity",
    "heating_runtime": "hp_watch_heating_runtime_entity",
    "hw_runtime": "hp_watch_hw_runtime_entity",
    "defrost_runtime": "hp_watch_defrost_runtime_entity",
    "defrosts": "hp_watch_defrosts_entity",
    "pv": "hp_watch_pv_entity",
}
# Only the daily checks need these; the weekly evaluation needs the rest.
_DAILY_ROLES = ("ambient", "flow_setpoint", "offset", "room_setpoint", "starts", "heating_rod")
_CHANGE_ROLES = ("offset", "room_setpoint", "energy_manager")
# R8: electricity of the heating per day.
_ENERGY_ROLES = ("ambient", "power", "hw_power")
_WEEKLY_NEEDS = frozenset({"thermal", "power", "ambient", "heating_runtime"})
# Must keep reporting (R5); the others may stay unchanged for days.
_LIVE_ROLES = ("ambient", "flow_setpoint")

StatesFetcher = Callable[[], Awaitable[list[dict[str, Any]] | None]]


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone()


def parse_day(raw: str) -> date | None:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


class HeatPumpWatcher:
    def __init__(self, cfg: "Config", store: "EnergyStore", event_log: "EventLog",
                 states: StatesFetcher, api: Any = ha_ws_api) -> None:
        self._cfg = cfg
        self._store = store
        self._log = event_log
        self._states = states
        self._api = api
        self._lock = asyncio.Lock()
        self._data: dict[str, Any] = {}
        self._error: str | None = None
        self._retry_at: datetime | None = None
        self.review = HeatPumpReview(self)
        self.rooms, bad = parse_rooms(cfg.hp_watch_rooms)
        for part in bad:
            _LOGGER.warning("hp_watch_rooms: %r not understood (Name:sensor.x:21) – ignored", part)

    # ── Configuration ────────────────────────────────────────────────────

    @property
    def enabled(self) -> bool:
        return bool(self._cfg.hp_watch_enabled)

    @property
    def configured(self) -> bool:
        return bool(self._cfg.hp_watch_ambient_entity and self._cfg.hp_watch_flow_setpoint_entity)

    @property
    def limits(self) -> Limits:
        c = self._cfg
        return Limits(
            heating_limit_c=c.heating_limit_temp_c,
            pause_setpoint_c=c.hp_watch_pause_setpoint_c,
            pause_min_h=c.hp_watch_pause_min_h,
            jump_k=c.hp_watch_jump_k,
            max_starts=c.hp_watch_max_starts,
            room_delta_k=c.hp_watch_room_delta_k,
            excess_pct=c.hp_watch_excess_pct,
        )

    @property
    def store(self) -> "EnergyStore":
        return self._store

    def daily_roles(self) -> dict[str, str]:
        return {r: e for r, e in self._roles().items()
                if r in _DAILY_ROLES or r.startswith("room:")}

    def _roles(self) -> dict[str, str]:
        roles = {r: e for r, f in ROLE_FIELDS.items() if (e := getattr(self._cfg, f).strip())}
        roles.update({room_role(r): r.entity_id for r in self.rooms})
        return roles

    def _reference(self) -> tuple[date, date] | None:
        first, last = parse_day(self._cfg.hp_watch_ref_start), parse_day(self._cfg.hp_watch_ref_end)
        if first is None or last is None or not 0 <= (last - first).days < MAX_REFERENCE_DAYS:
            return None
        return first, last

    # ── State ────────────────────────────────────────────────────────────

    async def restore(self) -> None:
        data = await self._store.get_state(STATE_KEY)
        self._data = data if isinstance(data, dict) else {}
        await self.review.restore()

    async def _save(self) -> None:
        await self._store.set_state(STATE_KEY, self._data)

    def status(self) -> dict[str, Any]:
        """Short form for /api/status: what the HA sensor shows."""
        last = self._data.get("last") or {}
        findings = last.get("findings") or []
        return {
            "enabled": self.enabled, "configured": self.configured,
            "count": len(findings) if last else None,
            "day": last.get("day"), "complete": last.get("complete"),
            "checked_at": last.get("checked_at"), "error": self._error,
            "findings": [{"rule": f["rule"], "urgent": f["urgent"], "text": f["text"]}
                         for f in findings],
        }

    def details(self) -> dict[str, Any]:
        """Everything the page shows."""
        return {
            **self.status(),
            "time": self._cfg.hp_watch_time,
            "consumption": (self._data.get("last") or {}).get("consumption"),
            "rooms": [{"name": r.name, "target_c": r.target_c} for r in self.rooms],
            "notify": {"enabled": bool(self._cfg.hp_watch_notify_enabled),
                       "topic_set": bool(self._cfg.hp_watch_ntfy_topic),
                       "waiting": len(self._data.get("unsent") or [])},
            "history": self._data.get("history") or [],
            "changes": self._data.get("changes") or [],
            "weeks": self._data.get("weeks") or [],
            "reference_set": self._reference() is not None,
            "review": self.review.status(),
        }

    # ── Loop ─────────────────────────────────────────────────────────────

    async def loop(self) -> None:
        warned = False
        while True:
            try:
                # Read every time: the switch works without a restart.
                if self.enabled and self.configured:
                    await self.tick(datetime.now().astimezone())
                elif self.enabled and not warned:
                    warned = True
                    _LOGGER.warning("Heat pump watch: outdoor temperature or flow setpoint entity "
                                    "missing – nothing to check")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._fail(datetime.now().astimezone(), exc)
            await asyncio.sleep(TICK_SEC)

    def _fail(self, now: datetime, exc: Exception) -> None:
        self._error = str(exc) or type(exc).__name__
        self._retry_at = now + RETRY_AFTER
        _LOGGER.warning("Heat pump watch failed, next try %s: %s", f"{self._retry_at:%H:%M}", exc)

    def _due(self, now: datetime) -> bool:
        at = time(*(parse_hhmm(self._cfg.hp_watch_time) or (6, 30)))
        if now.time() < max(at, EARLIEST_RUN):
            return False
        return (self._data.get("last") or {}).get("day") != str(now.date() - timedelta(days=1))

    async def tick(self, now: datetime) -> None:
        if self._retry_at is not None and now < self._retry_at:
            return
        self._retry_at = None
        if self._due(now):
            await self.run(now)
        elif self._data.get("unsent"):
            async with self._lock:
                await self._push(now)

    async def run(self, now: datetime) -> dict[str, Any]:
        """Check yesterday; also the page's "check now". Raises on missing data."""
        async with self._lock:
            await self._run(now)
            self._error = None
            return self.details()

    async def _run(self, now: datetime) -> None:
        cfg, llt = self._cfg, self._cfg.long_lived_token
        day = now.date() - timedelta(days=1)
        roles = self._roles()
        # Up to now: a pause over midnight is reported with its real length.
        hours = await self.hours(self.daily_roles(), day - timedelta(days=WINDOW_DAYS - 1), now.date())

        states_raw = await self._states()
        if states_raw is None:
            raise RuntimeError("Home Assistant states unavailable")
        states = {s.get("entity_id"): s for s in states_raw}

        complete, findings = check_day(hours, day, self.rooms, self.limits)
        judged = consumption(await self.energy(day - timedelta(days=BASELINE_DAYS + 1), day), day,
                             await self.reference_energy(), self.limits) if complete else None
        findings += check_consumption(judged)
        findings += check_sensors(states, *self._watched_sensors(roles), now)
        changes = await self._changes(day, roles, llt)
        new = self._mark_new(findings, day, complete, judged is not None)

        last = {"day": str(day), "complete": complete,
                "checked_at": now.isoformat(timespec="seconds"),
                "findings": [f.to_dict() for f in findings],
                "consumption": {"kwh": round(judged[-1].kwh, 1),
                                "expected_kwh": round(judged[-1].expected_kwh, 1),
                                "ambient_c": round(judged[-1].ambient_c, 1)} if judged else None}
        self._data["last"] = last
        history = [{"day": str(day), **f.to_dict()} for f in new]
        self._data["history"] = (history + (self._data.get("history") or []))[:KEEP_FINDINGS]
        # "Check now" may repeat a day: its changes replace the earlier ones.
        kept = [c for c in self._data.get("changes") or [] if c["ts"][:10] != str(day)]
        self._data["changes"] = ([c.to_dict() for c in reversed(changes)] + kept)[:KEEP_CHANGES]
        if new and cfg.hp_watch_notify_enabled and cfg.hp_watch_ntfy_topic:
            self._data["unsent"] = ((self._data.get("unsent") or [])
                                    + [f.to_dict()["text"] for f in new if f.urgent])[-20:]
        # Saved before anything is sent: a crash must not report twice.
        await self._save()

        _LOGGER.info("Heat pump watch %s: %d finding(s), %d new%s", day, len(findings), len(new),
                     "" if complete else " – data incomplete")
        lang = await self._language()
        for f in new:
            await self._log_event("hp_watch", f.to_dict()["text"][lang], now)
        for c in changes if not self._already_logged(day) else []:
            await self._log_event("hp_watch_change", f"{c.what}: {c.old} → {c.new}", c.ts)
        self._data["changes_logged"] = str(day)
        await self._save()
        await self._push(now, lang)

        try:
            await self._weekly(day, roles)
        except Exception as exc:   # the daily result stands on its own
            _LOGGER.warning("Heat pump watch: weekly evaluation failed: %s", exc)

    def _already_logged(self, day: date) -> bool:
        return self._data.get("changes_logged") == str(day)

    # ── Data ─────────────────────────────────────────────────────────────

    async def hours(self, roles: dict[str, str], first: date, last: date) -> Hours:
        """Hour rows of ``first`` … ``last`` (both included)."""
        out: Hours = {}
        ids = sorted(set(roles.values()))
        start = first
        while ids and start <= last:
            stop = min(start + timedelta(days=CHUNK_DAYS), last + timedelta(days=1))
            stats = await self._api.get_hourly_statistics(
                ids, _midnight(start), _midnight(stop), self._cfg.long_lived_token)
            out.update(merge_hours(stats, roles))
            start = stop
        return out

    async def energy(self, first: date, last: date) -> dict[date, DayEnergy]:
        """Heating electricity per day (R8); empty without its counter."""
        roles = {r: e for r, e in self._roles().items() if r in _ENERGY_ROLES}
        if not {"ambient", "power"} <= set(roles):
            return {}
        return daily_energy(await self.hours(roles, first, last))

    async def reference_energy(self) -> dict[date, DayEnergy]:
        if not self._cfg.hp_watch_power_entity.strip():
            return {}
        reference = await self.reference_result()
        return reference_energy(reference["daily"]) if reference else {}

    async def compare_change(self, day: date, days: int, now: datetime) -> dict[str, Any]:
        """The days before a change against those after it. ValueError if the
        period makes no sense. Changes nothing, not even the watch's own state."""
        before, after = periods(day, days, now.date())
        hours = await self.hours(self._roles(), before[0], after[1])
        result = compare_change(hours, day, before, after, self.rooms, self.limits)
        # The energy manager has no statistics; only the list of changes knows it.
        listed = {(c["ts"][:10], c["what"]) for c in self._data.get("changes") or []
                  if str(before[0]) <= c["ts"][:10] <= str(after[1]) and c["ts"][:10] != str(day)}
        others = {tuple(c) for c in result["other_changes"]} | listed
        result["other_changes"] = [{"day": d, "what": w} for d, w in sorted(others)]
        return result

    def _watched_sensors(self, roles: dict[str, str]) -> tuple[dict[str, str], set[str]]:
        names = {r.entity_id: r.name for r in self.rooms}
        labels = {e: names.get(e, e) for e in roles.values()}
        live = {roles[r] for r in _LIVE_ROLES if r in roles} | set(names)
        return labels, live

    async def _changes(self, day: date, roles: dict[str, str], llt: str) -> list[Any]:
        entities = {r: roles[r] for r in _CHANGE_ROLES if r in roles}
        if self._cfg.hp_watch_energy_manager_entity:
            entities["energy_manager"] = self._cfg.hp_watch_energy_manager_entity
        if not entities:
            return []
        try:
            raw = await self._api.get_state_history(
                sorted(entities.values()), _midnight(day), _midnight(day + timedelta(days=1)), llt)
        except ha_ws_api.HAWebSocketError as exc:
            _LOGGER.warning("Heat pump watch: state history unavailable: %s", exc)
            return []
        out = []
        for what, entity in entities.items():
            history = [{"ts": datetime.fromtimestamp(ts, timezone.utc), "state": h.get("s")}
                       for h in raw.get(entity) or []
                       if (ts := h.get("lc", h.get("lu"))) is not None]
            out += find_changes(history, what, day)
        return sorted(out, key=lambda c: c.ts)

    async def _language(self) -> str:
        try:
            lang = await self._api.get_language(self._cfg.long_lived_token)
        except Exception:
            return "en"
        return "de" if lang.startswith("de") else "en"

    # ── Reporting: every finding once ────────────────────────────────────

    def _mark_new(self, findings: list[Finding], day: date, complete: bool,
                  consumption_judged: bool) -> list[Finding]:
        """The findings not reported yet. A lasting condition is forgotten once
        it is gone, so that it is reported again next time."""
        reported: dict[str, str] = dict(self._data.get("reported") or {})
        present = {f.key for f in findings}
        oldest = str(day - timedelta(days=KEEP_REPORTED_DAYS))
        for key, first_day in list(reported.items()):
            rule = key.split(":", 1)[0]
            lasting = rule in PERSISTENT_RULES or key == "R1:ongoing"
            if lasting:
                # Rooms and pauses are not judged on an incomplete day.
                judged = consumption_judged if rule == "R8" else complete or rule == "R5"
                if key not in present and judged:
                    del reported[key]
            elif first_day < oldest:
                del reported[key]
        new = [f for f in findings if f.key not in reported]
        reported.update({f.key: str(day) for f in new})
        self._data["reported"] = reported
        return new

    async def _log_event(self, entry_type: str, text: str, ts: datetime) -> None:
        await self._log.append(LogEntry(
            timestamp=ts.astimezone(timezone.utc).isoformat(timespec="seconds"),
            state=entry_type, entry_type=entry_type,
            battery_kwh_freetochange=0.0, battery_kwh_useable=0.0, predicted_load_kwh=None,
            reason=text,
        ))

    async def _push(self, now: datetime, lang: str | None = None) -> None:
        """Send what is waiting; on failure it stays and is tried again later."""
        texts = self._data.get("unsent") or []
        if not texts:
            return
        if not (self._cfg.hp_watch_notify_enabled and self._cfg.hp_watch_ntfy_topic):
            self._data["unsent"] = []
            await self._save()
            return
        lang = lang or await self._language()
        if await self.send_ntfy("\n".join(t[lang] for t in texts), lang):
            self._data["unsent"] = []
            await self._save()
        else:
            self._retry_at = now + RETRY_AFTER

    async def send_ntfy(self, message: str, lang: str) -> bool:
        """The topic works like a password, so it is never logged."""
        title = "Wärmepumpe auffällig" if lang == "de" else "Heat pump needs attention"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    self._cfg.hp_watch_ntfy_server.rstrip("/"),
                    json={"topic": self._cfg.hp_watch_ntfy_topic, "title": title,
                          "message": message, "priority": 4, "tags": ["thermometer"]},
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status == 200:
                        return True
                    _LOGGER.warning("ntfy: HTTP %d", resp.status)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            _LOGGER.warning("ntfy not reachable: %s", type(exc).__name__)
        return False

    async def test_push(self) -> bool:
        lang = await self._language()
        return await self.send_ntfy("Testnachricht von miniEMS" if lang == "de"
                                    else "Test message from miniEMS", lang)

    # ── Weekly evaluation ────────────────────────────────────────────────

    async def _weekly(self, day: date, roles: dict[str, str]) -> None:
        """The last full week, Monday to Sunday, once."""
        if not _WEEKLY_NEEDS <= set(roles):
            return
        last = day - timedelta(days=(day.weekday() + 1) % 7)   # the latest Sunday ≤ day
        first = last - timedelta(days=6)
        if self._evaluated(first):
            return
        week = await self.evaluate_week(first)
        if week is None:
            return
        self._merge_weeks([week])
        await self._save()
        _LOGGER.info("Heat pump watch: week %s – %s evaluated", first, last)

    def _reference_key(self) -> list[str] | None:
        ref_range = self._reference()
        return [str(d) for d in ref_range] if ref_range else None

    def _evaluated(self, monday: date) -> bool:
        """Already there, and against the current reference period?"""
        key = self._reference_key()
        return any(w["from"] == str(monday) and w.get("reference") == key
                   for w in self._data.get("weeks") or [])

    def _merge_weeks(self, new: list[dict[str, Any]]) -> None:
        """Latest first; a new evaluation replaces the earlier one."""
        weeks = {w["from"]: w for w in [*(self._data.get("weeks") or []), *new]}
        self._data["weeks"] = [weeks[k] for k in sorted(weeks, reverse=True)][:KEEP_WEEKS]

    async def add_weeks(self, new: list[dict[str, Any]]) -> None:
        if new:
            async with self._lock:
                self._merge_weeks(new)
                await self._save()

    def missing_weeks(self, first: date, last: date) -> list[date]:
        """Mondays of the full weeks in the period that are not evaluated yet."""
        if not _WEEKLY_NEEDS <= set(self._roles()):
            return []
        monday = first + timedelta(days=-first.weekday() % 7)
        out = []
        while monday + timedelta(days=6) <= last:
            if not self._evaluated(monday):
                out.append(monday)
            monday += timedelta(days=7)
        return out

    async def evaluate_week(self, first: date,
                            reference: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """The week from Monday ``first``; None without a complete day."""
        last = first + timedelta(days=6)
        week = evaluate_period(await self.hours(self._weekly_roles(), first, last),
                               first, last, self.limits)
        if not week["days"]:
            return None
        week["reference"] = self._reference_key()
        week["comparison"] = None
        ref_range = self._reference()
        # A week inside the reference period would be compared with itself.
        if ref_range and not (first <= ref_range[1] and last >= ref_range[0]):
            reference = reference or await self.reference_result()
            if reference:
                week["comparison"] = compare(week, reference)
        return week

    def _weekly_roles(self) -> dict[str, str]:
        return {r: e for r, e in self._roles().items() if not r.startswith("room:")}

    async def reference_result(self) -> dict[str, Any] | None:
        ref_range = self._reference()
        return await self._reference_result(ref_range, self._weekly_roles()) if ref_range else None

    async def _reference_result(self, period: tuple[date, date],
                                roles: dict[str, str]) -> dict[str, Any]:
        """Evaluated once and kept: weeks of hourly rows for up to 15 entities."""
        key = {"period": [str(d) for d in period], "roles": roles,
               "pause_c": self._cfg.hp_watch_pause_setpoint_c}
        cached = await self._store.get_state(REFERENCE_KEY)
        if isinstance(cached, dict) and cached.get("key") == key:
            return cached["result"]
        result = evaluate_period(await self.hours(roles, *period), *period, self.limits)
        if period[1] < date.today():   # still running: evaluate again next week
            await self._store.set_state(REFERENCE_KEY, {"key": key, "result": result})
        return result
