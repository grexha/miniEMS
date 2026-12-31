"""R8 (more electricity than usual) and the comparison before/after a change.
All values are invented."""
from datetime import date, datetime, timedelta

import httpx
import pytest

import heat_pump_compare as cmp
import heat_pump_watch as w
from config_loader import Config
from heat_pump_watch import DayEnergy, Limits, Room
from test_heat_pump_review import by_rule, review
from test_heat_pump_watcher import NOW, make  # noqa: F401
from web_server import create_app

L = Limits()
DAY = date(2025, 2, 12)
NONE: dict = {}


def ambient(day):
    """Between 0 and 8 °C, repeating every 5 days."""
    return 2.0 * (day.toordinal() % 5)


def energy(first, last, factor=None):
    """Usual: 30 kWh at 0 °C, 2 kWh less per K, with a little scatter."""
    out, d = {}, first
    while d <= last:
        t = ambient(d)
        out[d] = DayEnergy(t, (30 - 2 * t + (0.5 if d.toordinal() % 2 else -0.5)) * (factor or {}).get(d, 1))
        d += timedelta(days=1)
    return out


def days_back(n, factor=None):
    return energy(DAY - timedelta(days=n), DAY, factor)


PREV = DAY - timedelta(days=1)


class TestConsumption:
    def judge(self, days, reference=NONE, limits=L):
        return w.consumption(days, DAY, reference, limits)

    def test_usual_day_is_judged_and_fine(self):
        judged = self.judge(days_back(29))
        assert judged[-1].expected_kwh == pytest.approx(30 - 2 * ambient(DAY), abs=0.5)
        assert w.check_consumption(judged) == []

    def test_two_days_in_a_row_are_reported(self):
        [f] = w.check_consumption(self.judge(days_back(29, {PREV: 1.4, DAY: 1.4})))
        assert (f.rule, f.key, f.urgent) == ("R8", "R8:power", True)
        assert f.data["kwh"] > f.data["expected_kwh"] * 1.3
        assert "kWh" in f.de and "kWh" in f.en

    @pytest.mark.parametrize("factor", [{DAY: 1.4}, {PREV: 1.4}, {PREV: 1.15, DAY: 1.15}, {PREV: 0.5, DAY: 0.5}])
    def test_one_day_or_a_little_or_less_is_not(self, factor):
        assert w.check_consumption(self.judge(days_back(29, factor))) == []

    def test_wide_scatter_needs_more_than_the_percentage(self):
        rough = {DAY - timedelta(days=i): 1.5 if i % 3 else 0.5 for i in range(2, 30)}
        assert w.check_consumption(self.judge(days_back(29, {**rough, PREV: 1.4, DAY: 1.4}))) == []

    def test_not_judged_without_enough_days_or_with_a_gap(self):
        assert self.judge(days_back(10)) is None
        days = days_back(29)
        del days[PREV]
        assert self.judge(days) is None

    def test_not_judged_far_outside_the_known_temperatures_or_above_the_limit(self):
        for t in (-5.0, 11.0, 16.0):
            assert self.judge({**days_back(29), DAY: DayEnergy(t, 50.0)}) is None

    def test_reference_period_comes_first(self):
        # The last weeks were all too high: only the reference shows it.
        high = days_back(29, {DAY - timedelta(days=i): 1.5 for i in range(30)})
        assert w.check_consumption(self.judge(high)) == []
        ref = energy(date(2024, 12, 1), date(2024, 12, 20))
        assert w.check_consumption(self.judge(high, ref))
        too_short = energy(date(2024, 12, 1), date(2024, 12, 5))
        assert w.check_consumption(self.judge(high, too_short)) == []


def flat(v):
    return {"mean": v, "min": v, "max": v}


def hours(first, last, change=None, flow=(38.0, 38.0), kwh=(1.0, 1.0), room=(21.0, 21.0)):
    """Pure heating hours; each pair is (until, after) the day of the change."""
    out, d = {}, first
    while d <= last:
        i = int(change is not None and d >= change)
        for h in range(w.hours_in_day(d)):
            ts = (datetime(d.year, d.month, d.day).astimezone() + timedelta(hours=h)).astimezone()
            t = ambient(d)
            power = kwh[i] * (1.2 - 0.05 * t) * (1.02 if d.toordinal() % 2 else 0.98)
            out[ts] = {"ambient": flat(t), "flow_setpoint": flat(flow[i] - 0.3 * t), "offset": flat(0.0),
                       "room:sensor.a": flat(room[i]), "heating_runtime": {"change": 1.0},
                       "power": {"change": power}, "thermal": {"change": 4 * (1.2 - 0.05 * t)}}
        d += timedelta(days=1)
    return out


def test_daily_energy_skips_days_with_a_gap():
    data = hours(PREV, DAY)
    assert set(w.daily_energy(data)) == {PREV, DAY}
    row = data[datetime(DAY.year, DAY.month, DAY.day, 5).astimezone()]
    power = row.pop("power")
    assert set(w.daily_energy(data)) == {PREV}
    row["power"] = power
    for r in data.values():
        r["hw_power"] = {"change": 0.5}
    assert w.daily_energy(data)[DAY].kwh == pytest.approx(
        sum(r["power"]["change"] - 0.5 for ts, r in data.items() if ts.date() == DAY))
    del row["hw_power"]
    assert DAY not in w.daily_energy(data)


class TestCompare:
    CHANGE = date(2025, 1, 20)
    TODAY = date(2025, 2, 13)

    def run(self, days=14, extra=None, **kw):
        before, after = cmp.periods(self.CHANGE, days, self.TODAY)
        data = hours(before[0], after[1], self.CHANGE, **kw)
        if extra:
            extra(data)
        return cmp.compare_change(data, self.CHANGE, before, after,
                                  [Room("A", "sensor.a", 21.0), Room("B", "sensor.b")], L)

    def test_nothing_changed(self):
        r = self.run()
        assert r["before"]["to"] == "2025-01-19" and r["after"]["from"] == "2025-01-21"
        assert r["before"]["days"] == r["after"]["days"] == 14 and r["enough"]
        assert abs(r["cop"]["delta_pct"]) < 1.5 and not r["cop"]["clear"] and r["flow"]["delta"] == 0.0
        assert not r["power"]["clear"] and r["other_changes"] == []
        assert [x["name"] for x in r["rooms"]] == ["A"]

    def test_lower_flow_saves_electricity(self):
        r = self.run(flow=(38.0, 36.0), kwh=(1.0, 0.8), room=(21.0, 20.6))
        assert r["flow"]["delta"] == -2.0 and r["rooms"][0]["delta"] == -0.4
        assert r["cop"]["delta_pct"] == pytest.approx(25, abs=2) and r["cop"]["clear"]
        assert 0 < r["cop"]["noise_pct"] < 5
        assert r["power"]["delta_pct"] == pytest.approx(-20, abs=2) and r["power"]["clear"]
        assert abs(r["heat"]["delta_pct"]) < 1

    def test_other_changes_are_named(self):
        def offset(data):
            for ts, row in data.items():
                if ts.date() >= date(2025, 1, 28):
                    row["offset"] = flat(-1.0)
            data[datetime(2025, 1, 10, 9).astimezone()]["offset"] = {"mean": 0.2, "min": 0.0, "max": 0.5}
        assert self.run(extra=offset)["other_changes"] == [("2025-01-10", "offset"), ("2025-01-28", "offset")]

    def test_paused_hours_do_not_count_as_lower_flow(self):
        def pause(data):
            for ts, row in data.items():
                if ts.date() > self.CHANGE and ts.hour < 6:
                    row["flow_setpoint"] = flat(0.0)
        assert self.run(extra=pause)["flow"]["delta"] == 0.0

    def test_different_weather_is_not_compared(self):
        def cold(data):
            for ts, row in data.items():
                if ts.date() > self.CHANGE:
                    row["ambient"] = flat(-9.0)
        r = self.run(extra=cold)
        assert r["cop"]["delta_pct"] is r["power"] is r["flow"] is None and r["rooms"] == []

    def test_periods(self):
        before, after = cmp.periods(self.CHANGE, 30, self.TODAY)
        assert after[1] == self.TODAY - timedelta(days=1)
        with pytest.raises(ValueError):
            cmp.periods(self.TODAY - timedelta(days=1), 14, self.TODAY)
        for bad in (2, 61):
            with pytest.raises(ValueError):
                cmp.periods(self.CHANGE, bad, self.TODAY)

    def test_efficiency_that_varies_from_day_to_day_is_not_clear(self):
        def rough(data):
            for ts, row in data.items():
                row["thermal"] = {"change": row["thermal"]["change"] * (1.15 if ts.day % 3 else 0.8)}
        r = self.run(extra=rough, kwh=(1.0, 0.95))
        assert r["cop"]["noise_pct"] > 8 and not r["cop"]["clear"]

    def test_few_days_are_marked(self):
        assert self.run(days=5)["enough"] is False


# ── In the watcher ───────────────────────────────────────────────────────────

POWER = {"hp_watch_power_entity": "sensor.power", "hp_watch_offset_entity": ""}


def feed(watcher, high=()):
    """The usual consumption line, 50 % more on the days ``high``."""
    plain = watcher.api._row

    def row(entity, t):
        if entity == "sensor.out":
            return flat(ambient(t.date()))
        if entity == "sensor.power":
            return {"change": (30 - 2 * ambient(t.date()) + (t.toordinal() % 2)) / 24
                    * (1.5 if t.date() in high else 1)}
        return plain(entity, t)

    watcher.api._row = row


async def test_excess_is_reported_once_until_it_was_normal(make):
    watcher = make(**POWER)
    high = {PREV, DAY, DAY + timedelta(days=1)}
    feed(watcher, high)
    assert [f["rule"] for f in (await watcher.run(NOW))["findings"]] == ["R8"]
    d = await watcher.run(NOW + timedelta(days=1))
    assert d["count"] == 1 and len(d["history"]) == 1
    d = await watcher.run(NOW + timedelta(days=2))
    assert d["count"] == 0 and d["consumption"]["kwh"] > 0
    assert "R8:power" not in watcher._data["reported"]


async def test_without_the_counter_nothing_is_fetched_or_judged(make):
    watcher = make()
    assert (await watcher.run(NOW))["consumption"] is None
    assert min(q[1] for q in watcher.api.queries).date() == date(2025, 2, 5)


async def test_review_checks_the_consumption(make):
    watcher = make(**POWER)
    feed(watcher, {date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31)})
    r = (await review(watcher, date(2025, 1, 20)))["result"]
    [f] = r["findings"]
    assert (f["rule"], f["day"], f["until"]) == ("R8", "2025-01-30", "2025-01-31")
    assert by_rule(r)["R8"]["days"] == 24


async def test_compare_api(make):
    watcher = make(**POWER)
    watcher._data["changes"] = [{"ts": "2025-01-25T10:00:00+01:00", "what": "energy_manager", "old": "a", "new": "b"}]
    r = await watcher.compare_change(date(2025, 1, 20), 14, NOW)
    assert r["other_changes"] == [{"day": "2025-01-25", "what": "energy_manager"}]
    app = create_app({"mode": "Idle"}, Config(), store=None, hp_watch=watcher)
    transport = httpx.ASGITransport(app=app, client=("testclient", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        post = lambda **b: c.post("/api/hp_watch", json={"action": "compare", **b})  # noqa: E731
        assert (await post(day="2025-01-20", days=14)).status_code == 200
        for bad in ({}, {"day": "x"}, {"day": "2025-01-20", "days": "14"}, {"day": "2025-01-20", "days": 1},
                    {"day": str(date.today())}):
            assert (await post(**bad)).status_code == 400, bad
        watcher.api.fail = True
        assert (await post(day="2025-01-20")).status_code == 502
    assert "last" not in watcher._data


def test_cannot_write_to_ha():
    src = open(cmp.__file__, encoding="utf-8").read()
    assert "call_service" not in src and "/services" not in src
