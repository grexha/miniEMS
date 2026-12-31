"""heat_pump_watch.py: rules of the heat pump watch. All values are invented."""
from datetime import date, datetime, timedelta, timezone

import pytest

import heat_pump_watch as w
from heat_pump_watch import Limits, Room

DAY = date(2025, 2, 12)
PREV = DAY - timedelta(days=1)
L = Limits()


def ts(day=DAY, hour=0):
    return datetime(day.year, day.month, day.day, hour).astimezone()


def flat(v):
    return {"mean": v, "min": v, "max": v}


def make(days=(PREV, DAY), **extra):
    """Unremarkable hours: 5 °C outside, flow setpoint 35 °C."""
    return {ts(d, h): {"ambient": flat(5.0), "flow_setpoint": flat(35.0),
                       "offset": flat(0.0), "room_setpoint": flat(21.0), **extra}
            for d in days for h in range(24)}


def off(hours, day, *at):
    for h in at:
        hours[ts(day, h)]["flow_setpoint"] = flat(0.0)


def test_normal_day_has_no_findings():
    assert w.check_day(make(), DAY, [Room("A", "sensor.a", 20.0)], L) == (True, [])


def test_incomplete_day_is_not_judged():
    hours = make()
    off(hours, DAY, *range(10))
    for h in range(15, 20):
        del hours[ts(DAY, h)]
    assert w.check_day(hours, DAY, [], L) == (False, [])


class TestPause:
    def test_short_pause_is_ignored(self):
        hours = make()
        off(hours, DAY, 10, 11, 12)
        assert w.check_pauses(hours, DAY, L) == []

    def test_four_hours_are_reported(self):
        hours = make()
        off(hours, DAY, 10, 11, 12, 13)
        [f] = w.check_pauses(hours, DAY, L)
        assert f.rule == "R1" and f.data["hours"] == 4 and f.urgent

    def test_begin_and_end_hour_count(self):
        hours = make()
        off(hours, DAY, 11, 12)
        for h in (10, 13):   # paused only for part of the hour
            hours[ts(DAY, h)]["flow_setpoint"] = {"mean": 25.0, "min": 0.0, "max": 35.0}
        assert w.check_pauses(hours, DAY, L)[0].data["hours"] == 4

    def test_gap_up_to_three_hours_is_one_pause(self):
        hours = make()
        off(hours, DAY, 4, 5, 9, 10)
        [p] = w.find_pauses(hours, L)
        assert p.hours == 4 and p.end == ts(DAY, 11)

    def test_longer_gap_splits(self):
        hours = make()
        off(hours, DAY, 4, 5, 10, 11)
        assert w.find_pauses(hours, L) == []

    def test_warm_weather_is_no_pause(self):
        hours = make()
        off(hours, DAY, *range(8, 18))
        for h in range(8, 18):
            hours[ts(DAY, h)]["ambient"] = flat(16.0)
        assert w.check_pauses(hours, DAY, L) == []

    def test_over_midnight_same_key_on_both_days(self):
        next_day = DAY + timedelta(days=1)
        hours = make((PREV, DAY, next_day))
        off(hours, DAY, 20, 21, 22, 23)
        off(hours, next_day, 0, 1, 2)
        a, b = w.check_pauses(hours, DAY, L), w.check_pauses(hours, next_day, L)
        assert a[0].key == b[0].key and b[0].data["hours"] == 7
        assert w.check_pauses(hours, PREV, L) == []

    def test_pause_still_running(self):
        hours = make()
        off(hours, DAY, 20, 21, 22, 23)
        assert "mindestens 4 h" in w.check_pauses(hours, DAY, L)[0].de
        hours |= make((DAY + timedelta(days=1),))
        assert "von 4 h" in w.check_pauses(hours, DAY, L)[0].de

    def test_pause_older_than_the_window_has_a_stable_key(self):
        hours = make()
        off(hours, PREV, *range(24))
        off(hours, DAY, *range(24))
        assert w.check_pauses(hours, DAY, L)[0].key == "R1:ongoing"


class TestJump:
    def jump(self, k, **row):
        hours = make()
        hours[ts(DAY, 5)].update(flow_setpoint={"mean": 36.0, "min": 35.0, "max": 35.0 + k}, **row)
        return w.check_jumps(hours, DAY, L)

    def test_jump_is_reported_but_not_urgent(self):
        [f] = self.jump(4.0)
        assert f.rule == "R2" and f.data["max_k"] == 4.0 and not f.urgent

    def test_small_step_is_normal(self):
        assert self.jump(2.9) == []

    @pytest.mark.parametrize("role", ["offset", "room_setpoint"])
    def test_explained_by_a_changed_setting(self, role):
        assert self.jump(4.0, **{role: {"mean": 1.0, "min": 0.0, "max": 4.0}}) == []

    def test_end_of_a_pause_is_no_jump(self):
        hours = make()
        hours[ts(DAY, 5)]["flow_setpoint"] = {"mean": 20.0, "min": 0.0, "max": 35.0}
        assert w.check_jumps(hours, DAY, L) == []

    def test_several_jumps_are_one_finding(self):
        hours = make()
        for h in (5, 15):
            hours[ts(DAY, h)]["flow_setpoint"] = {"mean": 36.0, "min": 35.0, "max": 39.0}
        [f] = w.check_jumps(hours, DAY, L)
        assert len(f.data["hours"]) == 2 and "05, 15" in f.de


def test_starts_above_the_limit():
    hours = make()
    for h in range(6):
        hours[ts(DAY, h)]["starts"] = {"change": 1.0}
    assert w.check_starts(hours, DAY, L) == []
    hours[ts(DAY, 7)]["starts"] = {"change": 1.0}
    assert w.check_starts(hours, DAY, L)[0].data == {"starts": 7}


def test_heating_rod():
    hours = make(heating_rod={"change": 0.0})
    assert w.check_heating_rod(hours, DAY) == []
    hours[ts(DAY, 3)]["heating_rod"] = {"change": 0.25}
    [f] = w.check_heating_rod(hours, DAY)
    assert f.urgent and "0,25 h" in f.de and "0.25 h" in f.en


class TestRoom:
    ROOM = Room("Example", "sensor.example", 21.0)

    def check(self, prev, day, room=ROOM):
        hours = make()
        for t in hours:
            hours[t][w.room_role(room)] = flat(prev if t.date() == PREV else day)
        return w.check_rooms(hours, DAY, [room], L)

    def test_two_cold_days(self):
        [f] = self.check(19.5, 19.4)
        assert f.key == "R4:sensor.example" and "19,4 °C" in f.de

    def test_one_cold_day_is_not_enough(self):
        assert self.check(20.5, 19.4) == []

    def test_exactly_one_kelvin_is_fine(self):
        assert self.check(20.0, 20.0) == []

    def test_without_target(self):
        assert self.check(5.0, 5.0, Room("X", "sensor.x")) == []


class TestSensors:
    NOW = datetime(2025, 2, 13, 6, 30, tzinfo=timezone.utc)

    def check(self, live=("sensor.a",), **state):
        states = {"sensor.a": state} if state else {}
        return w.check_sensors(states, {"sensor.a": "A"}, set(live), self.NOW)

    def ago(self, **kw):
        return (self.NOW - timedelta(**kw)).isoformat()

    def test_missing_entity(self):
        assert self.check()[0].key == "R5:sensor.a"

    def test_unavailable(self):
        assert self.check(state="unavailable", last_changed=self.ago(hours=3))

    def test_short_outage_is_ignored(self):
        assert not self.check(state="unavailable", last_changed=self.ago(minutes=5))

    def test_silent_for_a_day(self):
        assert self.check(state="20.1", last_reported=self.ago(hours=25))

    def test_unchanged_but_reporting(self):
        assert not self.check(state="20.1", last_updated=self.ago(days=3),
                              last_reported=self.ago(minutes=1))

    def test_setting_may_stay_unchanged(self):
        assert not self.check(live=(), state="0.5", last_reported=self.ago(days=30))


def test_changes_ignore_outages_and_other_days():
    h = [{"ts": ts(PREV, 5), "state": "OFF"}, {"ts": ts(PREV, 9), "state": "AUTO"},
         {"ts": ts(DAY, 3), "state": "unavailable"}, {"ts": ts(DAY, 4), "state": "AUTO"},
         {"ts": ts(DAY, 8), "state": "OFF"}]
    [c] = w.find_changes(h, "energy_manager", DAY)
    assert (c.old, c.new, c.ts) == ("AUTO", "OFF", ts(DAY, 8))


def test_changes_compare_numbers():
    h = [{"ts": ts(PREV), "state": "1.0"}, {"ts": ts(DAY, 1), "state": "1"},
         {"ts": ts(DAY, 2), "state": "1.5"}]
    assert [c.new for c in w.find_changes(h, "offset", DAY)] == ["1.5"]


def test_parse_rooms():
    rooms, bad = w.parse_rooms("Hall:sensor.hall:20.5, Attic:sensor.attic, x, B:light.b:20, C:sensor.c:abc")
    assert rooms == [Room("Hall", "sensor.hall", 20.5), Room("Attic", "sensor.attic")]
    assert len(bad) == 3
    assert w.parse_rooms("") == ([], [])


def test_merge_hours():
    ms = ts(DAY, 3).timestamp() * 1000
    out = w.merge_hours({"sensor.a": [{"start": ms, "mean": 4, "min": None}],
                         "sensor.b": [{"start": ms, "change": 0.5}]},
                        {"ambient": "sensor.a", "power": "sensor.b", "pv": "sensor.none"})
    assert out == {ts(DAY, 3): {"ambient": {"mean": 4.0}, "power": {"change": 0.5}}}


class TestPeriod:
    def hours(self, days=7, cop=4.0, temp=lambda i: 1.0):
        out = {}
        for i in range(days):
            d = DAY + timedelta(days=i)
            for h in range(24):
                hw = h == 12
                out[ts(d, h)] = {
                    "ambient": flat(temp(i)), "flow_setpoint": flat(35.0),
                    "thermal": {"change": cop}, "power": {"change": 1.0},
                    "hw_thermal": {"change": 3.0 if hw else 0.0},
                    "hw_power": {"change": 1.0 if hw else 0.0},
                    "heating_runtime": {"change": 0.0 if hw else 1.0},
                    "hw_runtime": {"change": 1.0 if hw else 0.0},
                    "defrost_runtime": {"change": 0.1 if h == 3 else 0.0},
                    "defrosts": {"change": 1.0 if h == 3 else 0.0},
                    "starts": {"change": 1.0 if h == 13 else 0.0},
                }
        return out

    def test_totals_and_classes(self):
        r = w.evaluate_period(self.hours(), DAY, DAY + timedelta(days=6), L)
        assert (r["days"], r["cop"], r["hw_cop"], r["starts"], r["defrosts"]) == (7, 4.0, 3.0, 7, 7)
        # 24 h less one hour of hot water and one with a defrost
        assert r["classes"] == [{"from_c": 0, "to_c": 3, "hours": 7 * 22, "cop": 4.0}]
        assert r["daily"][0]["heating_kwh"] == 23.0 and r["daily"][0]["pv_kwh"] is None

    def test_negative_temperatures_round_down(self):
        r = w.evaluate_period(self.hours(temp=lambda i: -0.5), DAY, DAY + timedelta(days=6), L)
        assert r["classes"][0]["from_c"] == -3

    def test_incomplete_day_is_left_out(self):
        hours = self.hours()
        del hours[ts(DAY, 5)]
        assert w.evaluate_period(hours, DAY, DAY + timedelta(days=6), L)["days"] == 6

    def test_class_needs_five_hours(self):
        hours = {t: r for t, r in self.hours(days=1).items() if t.hour < 5}   # 4 pure hours
        assert w.efficiency_by_temp(hours) == []

    def test_comparison_at_the_same_temperature(self):
        last = DAY + timedelta(days=6)
        ref = w.evaluate_period(self.hours(cop=4.0, temp=float), DAY, last, L)
        week = w.evaluate_period(self.hours(cop=4.4), DAY, last, L)
        c = w.compare(week, ref)
        assert c["delta_pct"] == 10.0
        assert c["expected_kwh"] == c["actual_kwh"] == 161.0

    def test_no_common_temperature(self):
        last = DAY + timedelta(days=6)
        ref = w.evaluate_period(self.hours(temp=lambda i: 12.0), DAY, last, L)
        c = w.compare(w.evaluate_period(self.hours(), DAY, last, L), ref)
        assert c["delta_pct"] is None and c["expected_kwh"] is None
