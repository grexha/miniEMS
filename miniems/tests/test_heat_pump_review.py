"""heat_pump_review.py: checking a past period. Invented data."""
import asyncio
import time
from datetime import date, datetime, timedelta

import httpx
import pytest
from aioresponses import aioresponses

import heat_pump_review
from config_loader import Config
from heat_pump_review import MAX_DAYS, ReviewError
from test_heat_pump_watcher import NOW, TestWeekly, log_types, make, pause  # noqa: F401
from web_server import create_app

YESTERDAY = date(2025, 2, 12)
ROOM = {"hp_watch_rooms": "Room:sensor.room:21"}


async def review(watcher, first, last=YESTERDAY, now=NOW):
    watcher.review.start(first, last, now)
    await asyncio.wait({watcher.review._task})
    await asyncio.sleep(0)
    return watcher.review.status()


def by_rule(result):
    return {r["rule"]: r for r in result["rules"]}


async def test_findings_of_several_weeks(make):
    watcher = make()
    pause(watcher.api, date(2025, 1, 15), 10, 11, 12, 13)
    pause(watcher.api, date(2025, 2, 5), 0, 1, 2, 3, 4)
    status = await review(watcher, date(2025, 1, 10))
    r = status["result"]
    assert status["state"] == "done" and status["progress"] == 100
    assert r["days"] == 34 and r["incomplete"] == []
    assert [f["day"] for f in r["findings"]] == ["2025-02-05", "2025-01-15"]
    assert by_rule(r)["R1"] == {"rule": "R1", "days": 34, "count": 2}
    assert max((q[2] - q[1]).days for q in watcher.api.queries) <= 14


async def test_pause_over_midnight_and_chunk_border_counts_once(make):
    watcher = make()
    # 14 days per query: the border is between 23 and 24 January.
    pause(watcher.api, date(2025, 1, 23), 21, 22, 23)
    pause(watcher.api, date(2025, 1, 24), 0, 1, 2)
    [f] = (await review(watcher, date(2025, 1, 10)))["result"]["findings"]
    assert f["day"] == "2025-01-23" and f["data"]["hours"] == 6


async def test_pauses_at_both_ends_have_their_real_length(make):
    watcher = make()
    pause(watcher.api, date(2025, 1, 9), 20, 21, 22, 23)
    pause(watcher.api, date(2025, 1, 10), 0, 1)
    pause(watcher.api, date(2025, 1, 20), 22, 23)
    pause(watcher.api, date(2025, 1, 21), 0, 1, 2)
    r = (await review(watcher, date(2025, 1, 10), date(2025, 1, 20)))["result"]
    assert [(f["day"], f["data"]["hours"]) for f in r["findings"]] == [
        ("2025-01-20", 5), ("2025-01-10", 6)]


async def test_cold_room_is_one_entry_with_its_duration(make):
    watcher = make(**ROOM)
    watcher.api.room_c = 18.0
    [f] = (r := (await review(watcher, date(2025, 2, 1)))["result"])["findings"]
    assert (f["rule"], f["day"], f["until"]) == ("R4", "2025-02-01", "2025-02-12")
    assert by_rule(r)["R4"]["days"] == 12


async def test_rules_without_data_are_not_counted_as_checked(make):
    rules = by_rule((await review(make(), date(2025, 2, 1)))["result"])
    assert rules["R3"]["days"] == rules["R4"]["days"] == rules["R7"]["days"] == 0
    assert rules["R2"]["days"] == 12


async def test_gap_in_the_data(make):
    watcher = make()
    fetch = watcher.api.get_hourly_statistics

    async def gap(ids, start, end, token=""):
        out = await fetch(ids, start, end)
        return {i: [r for r in rows if datetime.fromtimestamp(r["start"] / 1000).date()
                    not in (date(2025, 2, 3), date(2025, 2, 4))] for i, rows in out.items()}

    watcher.api.get_hourly_statistics = gap
    pause(watcher.api, date(2025, 2, 3), 8, 9, 10, 11, 12)
    r = (await review(watcher, date(2025, 2, 1)))["result"]
    assert r["incomplete"] == ["2025-02-03", "2025-02-04"]
    assert r["days"] == 10 and r["findings"] == []


async def test_no_side_effects_on_the_watch(make):
    watcher = make(hp_watch_ntfy_topic="t")
    pause(watcher.api, YESTERDAY, 8, 9, 10, 11, 12)
    with aioresponses() as m:
        before = watcher.status()
        assert len((await review(watcher, date(2025, 2, 1)))["result"]["findings"]) == 1
        assert not m.requests
    assert watcher.status() == before and before["count"] is None
    assert log_types(watcher) == [] and not watcher.details()["history"]
    assert "reported" not in watcher._data and "unsent" not in watcher._data
    # The daily check still reports it as new.
    watcher._cfg.hp_watch_ntfy_topic = ""
    await watcher.run(NOW)
    assert log_types(watcher) == ["hp_watch"]


async def test_missing_weeks_are_added_once_and_sorted(make):
    watcher = make(**TestWeekly.CFG)
    await watcher.run(NOW)
    r = (await review(watcher, date(2025, 1, 10)))["result"]
    weeks = [w["from"] for w in watcher.details()["weeks"]]
    assert weeks == ["2025-02-03", "2025-01-27", "2025-01-20", "2025-01-13"]
    assert r["weeks_added"] == 3
    assert (await review(watcher, date(2025, 1, 10)))["result"]["weeks_added"] == 0


async def test_added_weeks_use_the_reference_fetched_once(make):
    watcher = make(**TestWeekly.CFG, hp_watch_ref_start="2025-01-01", hp_watch_ref_end="2025-01-12")
    await review(watcher, date(2025, 1, 6))
    weeks = {w["from"]: w["comparison"] for w in watcher.details()["weeks"]}
    assert weeks["2025-01-06"] is None and weeks["2025-01-13"]["delta_pct"] == 0.0
    assert [q[1].date() for q in watcher.api.queries].count(date(2025, 1, 1)) == 1


async def test_weeks_without_heat_statistics_are_skipped(make, monkeypatch):
    watcher = make(**{**TestWeekly.CFG, "hp_watch_thermal_entity": "sensor.none"})
    assert (await review(watcher, date(2025, 1, 10)))["result"]["weeks_added"] == 0
    assert watcher.details()["weeks"] == []


async def test_cancel_changes_nothing(make):
    watcher = make(**TestWeekly.CFG)
    gate = asyncio.Event()
    fetch = watcher.api.get_hourly_statistics

    async def slow(*a, **k):
        if len(watcher.api.queries) >= 3:
            gate.set()
            await asyncio.sleep(60)
        return await fetch(*a, **k)

    watcher.api.get_hourly_statistics = slow
    watcher.review.start(date(2025, 1, 1), YESTERDAY, NOW)
    await gate.wait()
    with pytest.raises(ReviewError, match="already running"):
        watcher.review.start(date(2025, 1, 1), YESTERDAY, NOW)
    # The daily check does not have to wait for the review.
    assert not watcher._lock.locked()
    await watcher.review.cancel()
    assert watcher.review.status()["state"] == "cancelled"
    assert watcher.review.status()["result"] is None and watcher.details()["weeks"] == []


async def test_failure_keeps_the_previous_result(make):
    watcher = make()
    old = (await review(watcher, date(2025, 2, 1)))["result"]
    watcher.api.fail = True
    status = await review(watcher, date(2025, 1, 1))
    assert (status["state"], status["error"], status["result"]) == ("error", "down", old)


async def test_result_survives_a_restart(make):
    watcher = make()
    old = (await review(watcher, date(2025, 2, 1)))["result"]
    again = make()
    await again.restore()
    assert again.review.status()["result"] == old and again.review.status()["state"] == "idle"


@pytest.mark.parametrize("first, last", [
    (None, YESTERDAY), (date(2025, 2, 5), date(2025, 2, 1)), (date(2025, 2, 1), NOW.date()),
    (YESTERDAY - timedelta(days=MAX_DAYS), YESTERDAY)])
async def test_period_is_validated(make, first, last):
    with pytest.raises(ReviewError):
        make().review.start(first, last, NOW)


async def test_clock_change(make, monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        watcher = make(**TestWeekly.CFG)
        now = datetime(2025, 4, 10, 7).astimezone()
        r = (await review(watcher, date(2025, 3, 24), date(2025, 4, 6), now))["result"]
        assert r["days"] == 14 and r["incomplete"] == []
        assert [w["days"] for w in watcher.details()["weeks"]] == [7, 7]
    finally:
        monkeypatch.undo()
        time.tzset()


async def test_api(make):
    watcher = make()
    app = create_app({"mode": "Idle"}, Config(), store=None, hp_watch=watcher)
    transport = httpx.ASGITransport(app=app, client=("testclient", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        bad = await c.post("/api/hp_watch", json={"action": "review", "from": "x"})
        assert bad.status_code == 400
        end = date.today() - timedelta(days=1)
        r = await c.post("/api/hp_watch", json={
            "action": "review", "from": str(end - timedelta(days=3)), "to": str(end)})
        assert r.status_code == 200 and r.json()["state"] == "running"
        await asyncio.wait({watcher.review._task})
        body = (await c.get("/api/hp_watch")).json()["review"]
        assert body["state"] == "done" and body["result"]["to"] == str(end)
        assert (await c.post("/api/hp_watch", json={"action": "review_cancel"})).status_code == 200


def test_cannot_write_to_ha():
    src = open(heat_pump_review.__file__, encoding="utf-8").read()
    assert "HAServiceCaller" not in src and "call_service" not in src and "/services" not in src
