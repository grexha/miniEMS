"""heat_pump_watcher.py: daily run, once-only reporting, ntfy, API. Invented data."""
import json
from datetime import datetime, timedelta

import pytest
from aioresponses import aioresponses
from fastapi.testclient import TestClient

import store as store_module
from config_loader import Config
from event_log import EventLog
from ha_ws_api import HAWebSocketError
from heat_pump_watcher import ROLE_FIELDS, HeatPumpWatcher
from store import EnergyStore
from web_server import SECRET_MASK, create_app

NOW = datetime(2025, 2, 13, 6, 31).astimezone()   # a Thursday
NTFY = "https://ntfy.example"
E = {"ambient": "sensor.out", "flow_setpoint": "sensor.flow", "offset": "sensor.offset"}


class FakeApi:
    """Statistics as HA returns them, built from a function per entity."""

    def __init__(self):
        self.off = set()          # datetimes with a paused flow setpoint
        self.room_c = 21.0
        self.history = {}
        self.queries = []
        self.fail = False

    def _row(self, entity, t):
        if entity == "sensor.flow":
            v = 0.0 if t in self.off else 35.0
        elif entity == "sensor.room":
            v = self.room_c
        elif entity.startswith("sensor.c_"):
            return {"change": 1.0}
        else:
            v = {"sensor.out": 3.0}.get(entity, 0.0)
        return {"mean": v, "min": v, "max": v}

    async def get_hourly_statistics(self, ids, start, end, token=""):
        if self.fail:
            raise HAWebSocketError("down")
        self.queries.append((ids, start, end))
        out, t = {i: [] for i in ids}, start
        while t < end:
            for i in ids:
                out[i].append({"start": t.timestamp() * 1000, **self._row(i, t)})
            t += timedelta(hours=1)
        return out

    async def get_state_history(self, ids, start, end, token=""):
        return self.history

    async def get_language(self, token=""):
        return "de"


@pytest.fixture
async def make(tmp_path, monkeypatch, make_config):
    monkeypatch.setattr(store_module, "DB_FILE", str(tmp_path / "t.db"))
    db = EnergyStore()
    await db.open()
    api = FakeApi()

    async def states():
        return [{"entity_id": e, "state": "1", "last_reported": datetime.now().astimezone().isoformat()}
                for e in ("sensor.out", "sensor.flow", "sensor.offset", "sensor.room", "sensor.power")]

    def _make(**cfg):
        # No default entities: each test names the ones it needs.
        base = {f: "" for f in vars(Config()) if f.startswith("hp_watch_") and f.endswith("_entity")}
        base |= {"hp_watch_enabled": True, "hp_watch_ambient_entity": "sensor.out",
                 "hp_watch_flow_setpoint_entity": "sensor.flow",
                 "hp_watch_offset_entity": "sensor.offset",
                 "hp_watch_ntfy_server": NTFY}
        watcher = HeatPumpWatcher(make_config(**{**base, **cfg}), db, EventLog(store=db), states, api)
        watcher.api, watcher.db = api, db
        return watcher

    yield _make
    await db.close()


def pause(api, day, *hours):
    api.off |= {datetime(day.year, day.month, day.day, h).astimezone() for h in hours}


def log_types(watcher):
    return [e["entry_type"] for e in watcher._log.to_list()]


async def test_runs_once_a_day_after_the_set_time(make):
    watcher = make()
    await watcher.tick(NOW.replace(hour=6, minute=29))
    assert not watcher.api.queries
    await watcher.tick(NOW)
    n = len(watcher.api.queries)
    assert n and watcher.status()["day"] == "2025-02-12" and watcher.status()["count"] == 0
    await watcher.tick(NOW + timedelta(hours=1))
    assert len(watcher.api.queries) == n


async def test_result_survives_a_restart(make):
    watcher = make()
    await watcher.tick(NOW)
    again = make()
    await again.restore()
    n = len(watcher.api.queries)
    await again.tick(NOW + timedelta(minutes=5))
    assert len(watcher.api.queries) == n and again.status()["count"] == 0


async def test_failure_waits_before_the_next_try(make):
    watcher = make()
    watcher.api.fail = True
    with pytest.raises(HAWebSocketError):
        await watcher.tick(NOW)
    watcher._fail(NOW, HAWebSocketError("down"))
    assert watcher.status()["error"] == "down"
    watcher.api.fail = False
    await watcher.tick(NOW + timedelta(minutes=5))
    assert not watcher.api.queries
    await watcher.tick(NOW + timedelta(minutes=16))
    assert watcher.status()["error"] is None and watcher.status()["count"] == 0


async def test_pause_over_midnight_is_reported_once(make):
    watcher = make()
    day = NOW.date() - timedelta(days=1)
    pause(watcher.api, day, 20, 21, 22, 23)
    pause(watcher.api, NOW.date(), 0, 1, 2)
    await watcher.run(NOW)
    assert "von 7 h" in watcher.status()["findings"][0]["text"]["de"]
    await watcher.run(NOW + timedelta(days=1))
    assert watcher.status()["count"] == 1                 # still shown …
    assert log_types(watcher).count("hp_watch") == 1      # … but reported once
    assert len(watcher.details()["history"]) == 1


async def test_cold_room_is_reported_again_after_it_was_warm(make):
    watcher = make(hp_watch_rooms="Example:sensor.room:21")
    counts = []
    for i, temp in enumerate((19.0, 19.0, 21.0, 19.0)):
        watcher.api.room_c = temp
        await watcher.run(NOW + timedelta(days=i))
        counts.append(log_types(watcher).count("hp_watch"))
    assert counts == [1, 1, 1, 2]


async def test_changed_setting_is_logged_not_reported(make):
    watcher = make()
    t = datetime(2025, 2, 12, 9, 15).astimezone().timestamp()
    watcher.api.history = {"sensor.offset": [{"s": "0.0", "lu": t - 40000}, {"s": "1.0", "lu": t}]}
    await watcher.run(NOW)
    await watcher.run(NOW)   # "check now" must not double it
    assert watcher.status()["count"] == 0
    assert log_types(watcher) == ["hp_watch_change"]
    [c] = watcher.details()["changes"]
    assert (c["what"], c["old"], c["new"]) == ("offset", "0.0", "1.0")


class TestNtfy:
    async def test_urgent_finding_is_sent_once(self, make):
        watcher = make(hp_watch_ntfy_topic="secret-topic")
        pause(watcher.api, NOW.date() - timedelta(days=1), 8, 9, 10, 11, 12)
        with aioresponses() as m:
            m.post(NTFY, status=200, repeat=True)
            await watcher.run(NOW)
            await watcher.run(NOW)
            [call] = [c for calls in m.requests.values() for c in calls]
        body = call.kwargs["json"]
        assert body["topic"] == "secret-topic" and "Heizpause" in body["message"]

    async def test_failed_push_is_repeated(self, make):
        watcher = make(hp_watch_ntfy_topic="secret-topic")
        pause(watcher.api, NOW.date() - timedelta(days=1), 8, 9, 10, 11, 12)
        with aioresponses() as m:
            m.post(NTFY, status=500)
            await watcher.run(NOW)
        assert watcher.details()["notify"]["waiting"] == 1
        with aioresponses() as m:
            m.post(NTFY, status=200)
            await watcher.tick(NOW + timedelta(minutes=20))
        assert watcher.details()["notify"]["waiting"] == 0

    @pytest.mark.parametrize("cfg", [{}, {"hp_watch_ntfy_topic": "t", "hp_watch_notify_enabled": False}])
    async def test_off(self, make, cfg):
        watcher = make(**cfg)
        pause(watcher.api, NOW.date() - timedelta(days=1), 8, 9, 10, 11, 12)
        with aioresponses() as m:   # any request would raise
            await watcher.run(NOW)
            assert not m.requests
        assert watcher.status()["count"] == 1

    async def test_topic_is_not_in_status_or_log(self, make, caplog):
        watcher = make(hp_watch_ntfy_topic="secret-topic")
        with aioresponses() as m:
            m.post(NTFY, status=403)
            assert not await watcher.test_push()
        assert "secret-topic" not in caplog.text + str(watcher.details())


class TestWeekly:
    CFG = {"hp_watch_thermal_entity": "sensor.c_heat", "hp_watch_power_entity": "sensor.c_power",
           "hp_watch_heating_runtime_entity": "sensor.c_run"}

    async def test_last_full_week_once(self, make):
        watcher = make(**self.CFG)
        await watcher.run(NOW)
        await watcher.run(NOW + timedelta(days=1))
        [week] = watcher.details()["weeks"]
        assert (week["from"], week["to"], week["days"]) == ("2025-02-03", "2025-02-09", 7)
        assert week["comparison"] is None

    async def test_reference_is_fetched_once_and_in_parts(self, make):
        watcher = make(**self.CFG, hp_watch_ref_start="2025-01-01", hp_watch_ref_end="2025-01-20")
        await watcher.run(NOW)
        assert watcher.details()["weeks"][0]["comparison"]["delta_pct"] == 0.0
        assert max((q[2] - q[1]).days for q in watcher.api.queries) <= 14
        await watcher.run(NOW + timedelta(days=7))
        starts = [q[1].date().isoformat() for q in watcher.api.queries]
        assert starts.count("2025-01-01") == 1
        assert len(watcher.details()["weeks"]) == 2

    async def test_week_inside_the_reference_is_not_compared(self, make):
        watcher = make(**self.CFG, hp_watch_ref_start="2025-02-01", hp_watch_ref_end="2025-02-12")
        await watcher.run(NOW)
        assert watcher.details()["weeks"][0]["comparison"] is None


class TestApi:
    def client(self, watcher=None, cfg=None):
        return TestClient(create_app({"mode": "Idle"}, cfg or Config(), store=None, hp_watch=watcher))

    async def test_status_details_and_run(self, make):
        watcher = make()
        c = self.client(watcher)
        assert c.get("/api/status").json()["hp_watch"]["count"] is None
        assert c.get("/hpwatch").status_code == 200
        assert c.get("/api/hp_watch").json()["configured"] is True
        assert c.post("/api/hp_watch", json={"action": "x"}).status_code == 400
        assert c.post("/api/hp_watch", json=[]).status_code == 400
        assert c.post("/api/hp_watch", json={"action": "test_push"}).status_code == 409

    async def test_off_by_default(self, make):
        assert Config().hp_watch_enabled is False
        c = self.client(make(hp_watch_enabled=False))
        assert "hp_watch" not in c.get("/api/status").json()
        assert c.post("/api/hp_watch", json={"action": "run"}).status_code == 409

    def test_topic_is_masked(self, monkeypatch):
        monkeypatch.setattr("web_server.CONFIG_FILE", "/nonexistent/config.json")
        cfg = Config()
        cfg.hp_watch_ntfy_topic = "secret-topic"
        assert self.client(cfg=cfg).get("/api/config").json()["hp_watch_ntfy_topic"] == SECRET_MASK


def test_entity_defaults():
    """The Lambda integration's sensors; what belongs to a house stays empty."""
    cfg = Config()
    empty = {f for f in vars(cfg) if f.startswith("hp_watch_")
             and f.endswith(("_entity", "_rooms", "_topic")) and getattr(cfg, f) == ""}
    assert empty == {"hp_watch_power_entity", "hp_watch_pv_entity", "hp_watch_rooms",
                     "hp_watch_ntfy_topic"}
    assert all(getattr(cfg, f).startswith("sensor.eu08l_") for f in ROLE_FIELDS.values()
               if f not in empty)


def test_watcher_cannot_write_to_ha():
    """Read-only: no service caller, no service URL in either module."""
    import heat_pump_watch
    import heat_pump_watcher
    for mod in (heat_pump_watch, heat_pump_watcher):
        src = open(mod.__file__, encoding="utf-8").read()
        assert "HAServiceCaller" not in src and "call_service" not in src and "/services" not in src


class TestSwitch:
    """The switch in "Control Mode" works at once, in both directions."""

    async def test_loop_follows_the_switch(self, make, monkeypatch):
        watcher = make(hp_watch_enabled=False)
        ticks = []

        async def tick(now):
            ticks.append(now)

        class Stop(Exception):
            pass

        async def sleep(_):
            sleeps.append(1)
            if len(sleeps) == 2:
                watcher._cfg.hp_watch_enabled = True
            if len(sleeps) == 4:
                watcher._cfg.hp_watch_enabled = False
            if len(sleeps) == 6:
                raise Stop

        sleeps = []
        watcher.tick = tick
        monkeypatch.setattr("heat_pump_watcher.asyncio.sleep", sleep)
        with pytest.raises(Stop):
            await watcher.loop()
        assert len(ticks) == 2

    async def test_api_switches_saves_and_leaves_devices_alone(self, make, monkeypatch, tmp_path):
        file = tmp_path / "config.json"
        file.write_text('{"battery_min_soc": 20}')
        monkeypatch.setattr("web_server.CONFIG_FILE", str(file))

        class Device:
            resets = 0

            def reset_write_state(self):
                self.resets += 1

        watcher, inv = make(hp_watch_enabled=False), Device()
        c = TestClient(create_app({"mode": "Idle"}, watcher._cfg, store=None, hp_watch=watcher, inverter=inv))
        assert c.get("/api/control_mode").json()["hp_watch"] is False
        assert c.post("/api/control_mode", json={"hp_watch": True}).json()["hp_watch"] is True
        assert watcher.enabled and "hp_watch" in c.get("/api/status").json()
        assert json.loads(file.read_text()) == {"battery_min_soc": 20, "hp_watch_enabled": True}
        assert c.post("/api/control_mode", json={"hp_watch": False}).json()["hp_watch"] is False
        assert not watcher.enabled and inv.resets == 0
