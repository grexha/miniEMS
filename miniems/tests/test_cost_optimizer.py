"""CostOptimizer: tick accounting, lifetime-counter anchoring, discharge tariff."""
from datetime import date, datetime, timedelta, timezone

import pytest

from cost_optimizer import CostOptimizer


class FakeStore:
    def __init__(self) -> None:
        self.days: dict[str, dict] = {}
        self.recent_days: list[dict] = []
        self.month: dict = {}
        self.year: dict = {}

    async def load_day(self, day):
        return self.days.get(str(day), {})

    async def upsert_day(self, day, fields):
        self.days.setdefault(str(day), {}).update(fields)

    async def query_recent_days(self, n):
        return self.recent_days

    async def query_range(self, since, until):
        rows = [r for r in self.recent_days if str(since) <= str(r["date"]) < str(until)]
        return {k: sum(r.get(k) or 0.0 for r in rows) for k in ("grid_cost_eur", "pv_savings_eur")}

    async def query_month(self, year_month):
        return self.month

    async def query_year(self, year):
        return self.year


@pytest.fixture
def opt(make_config):
    cfg = make_config(
        pv_power_entity="sensor.pv", grid_power_entity="sensor.grid",
        load_power_entity="sensor.load", battery_power_entity="sensor.bat",
        cheap_rate_threshold_eur=0.10, medium_rate_threshold_eur=0.20,
        feed_in_tariff_eur_kwh=0.08,
    )
    return CostOptimizer(cfg, FakeStore())


class TestRecordTickBasics:
    def test_grid_import_accumulates_kwh_and_cost(self, opt):
        opt.record_tick(
            grid_power_w=1000.0, pv_power_w=0.0, load_power_w=1000.0, battery_power_w=0.0,
            price_eur_kwh=0.30, interval_sec=3600,
        )
        assert opt.today_grid_import_kwh() == pytest.approx(1.0)
        assert opt.today_grid_cost_eur() == pytest.approx(0.30)

    def test_pv_used_kwh_is_min_of_pv_and_load(self, opt):
        opt.record_tick(
            grid_power_w=0.0, pv_power_w=2000.0, load_power_w=500.0, battery_power_w=0.0,
            price_eur_kwh=0.30, interval_sec=3600,
        )
        assert opt.today_pv_used_kwh() == pytest.approx(0.5)
        assert opt.today_pv_saved_eur() == pytest.approx(0.15)

    def test_load_cost_uses_current_price_every_tick(self, opt):
        opt.record_tick(
            grid_power_w=0.0, pv_power_w=0.0, load_power_w=1000.0, battery_power_w=0.0,
            price_eur_kwh=0.20, interval_sec=3600,
        )
        assert opt.today_load_cost_eur() == pytest.approx(0.20)
        assert opt.today_load_total_kwh() == pytest.approx(1.0)

    def test_peak_pv_tracks_maximum_not_sum(self, opt):
        # Steps of exactly 500 W stay under SensorValidator's spike threshold
        # (delta > 500 W AND ratio > 50%), so none of these get rejected.
        for pv in (500, 1000, 1500, 2000, 2500, 3000):
            opt.record_tick(grid_power_w=0, pv_power_w=pv, load_power_w=0, battery_power_w=0,
                             price_eur_kwh=0.1, interval_sec=30)
        # A drop back down IS a spike and is rejected (validated value -> 0.0),
        # so it must not pull the tracked peak back down.
        opt.record_tick(grid_power_w=0, pv_power_w=200, load_power_w=0, battery_power_w=0,
                         price_eur_kwh=0.1, interval_sec=30)
        assert opt._peak_pv_w[date.today()] == 3000

    def test_price_tier_accumulation_low_medium_high(self, opt):
        # load_power_w held constant across ticks so SensorValidator never
        # rejects a reading here – only price varies between ticks.
        opt.record_tick(grid_power_w=0, pv_power_w=0, load_power_w=1000, battery_power_w=0,
                         price_eur_kwh=0.05, interval_sec=3600)   # low
        opt.record_tick(grid_power_w=0, pv_power_w=0, load_power_w=1000, battery_power_w=0,
                         price_eur_kwh=0.15, interval_sec=3600)   # medium
        opt.record_tick(grid_power_w=0, pv_power_w=0, load_power_w=1000, battery_power_w=0,
                         price_eur_kwh=0.25, interval_sec=3600)   # high
        today = date.today()
        assert opt._kwh_low_rate[today] == pytest.approx(1.0)
        assert opt._kwh_medium_rate[today] == pytest.approx(1.0)
        assert opt._kwh_high_rate[today] == pytest.approx(1.0)

    def test_feed_in_from_negative_grid_power(self, opt):
        opt.record_tick(grid_power_w=-1000.0, pv_power_w=2000.0, load_power_w=0.0, battery_power_w=0.0,
                         price_eur_kwh=0.30, interval_sec=3600)
        assert opt.today_feed_in_kwh() == pytest.approx(1.0)
        assert opt.today_feed_in_revenue_eur() == pytest.approx(0.08)

    def test_feed_in_prefers_ha_sensor_over_accumulation(self, opt):
        opt.record_tick(grid_power_w=-1000.0, pv_power_w=2000.0, load_power_w=0.0, battery_power_w=0.0,
                         price_eur_kwh=0.30, interval_sec=3600, feed_in_kwh_ha=42.0)
        assert opt.today_feed_in_kwh() == 42.0

    def test_grid_charge_derived_from_battery_and_pv_surplus(self, opt):
        # PV surplus 500 W, battery charging at 800 W (bat_w negative = charging)
        # -> 300 W must come from the grid
        opt.record_tick(grid_power_w=300.0, pv_power_w=1500.0, load_power_w=1000.0, battery_power_w=-800.0,
                         price_eur_kwh=0.30, interval_sec=3600)
        assert opt.today_grid_charge_kwh() == pytest.approx(0.3)

    def test_no_grid_charge_when_pv_surplus_covers_battery(self, opt):
        opt.record_tick(grid_power_w=0.0, pv_power_w=2000.0, load_power_w=500.0, battery_power_w=-800.0,
                         price_eur_kwh=0.30, interval_sec=3600)
        assert opt.today_grid_charge_kwh() == 0.0

    def test_discharge_weighted_accumulation_only_while_discharging(self, opt):
        opt.record_tick(grid_power_w=0, pv_power_w=0, load_power_w=1000, battery_power_w=1000.0,
                         price_eur_kwh=0.40, interval_sec=3600)   # discharging
        # 1 kW PV: 0.5 kW into the battery, 0.5 kW exported – a balanced tick
        opt.record_tick(grid_power_w=-500, pv_power_w=1000, load_power_w=0, battery_power_w=-500.0,
                         price_eur_kwh=0.10, interval_sec=3600)   # charging, must not count
        assert opt._discharge_kwh_ticks[date.today()] == pytest.approx(1.0)
        assert opt._discharge_value_eur[date.today()] == pytest.approx(0.40)

    def test_switching_load_is_not_a_spike(self, opt):
        """20.11.2026: a hob, 3.1 kW / 1.0 kW in turn every 30 s, battery-fed.
        Before v4.2.4 every low reading was rejected and counted as 0 W."""
        for _ in range(5):
            opt.record_tick(grid_power_w=13, pv_power_w=0, load_power_w=3133,
                            battery_power_w=3302, price_eur_kwh=0.34, interval_sec=30)
            opt.record_tick(grid_power_w=9, pv_power_w=0, load_power_w=971,
                            battery_power_w=1083, price_eur_kwh=0.34, interval_sec=30)
        hours = 30 / 3600
        assert opt._bat_out[date.today()] == pytest.approx(5 * (3302 + 1083) / 1000 * hours)
        assert opt._load_total_kwh[date.today()] == pytest.approx(5 * (3133 + 971) / 1000 * hours)

    def test_unbalanced_spike_keeps_the_last_value(self, opt):
        """A single bad battery reading breaks the balance – it is replaced by
        the last accepted value, not by 0 W."""
        opt.record_tick(grid_power_w=10, pv_power_w=0, load_power_w=900,
                        battery_power_w=1000, price_eur_kwh=0.34, interval_sec=3600)
        opt.record_tick(grid_power_w=10, pv_power_w=0, load_power_w=900,
                        battery_power_w=30000, price_eur_kwh=0.34, interval_sec=3600)
        assert opt._bat_out[date.today()] == pytest.approx(2.0)   # 1 kWh + 1 kWh held

    def test_spike_is_not_accumulated(self, opt):
        opt.record_tick(grid_power_w=0, pv_power_w=1000, load_power_w=0, battery_power_w=0,
                         price_eur_kwh=0.1, interval_sec=30)
        # A 50x spike on pv must be rejected by SensorValidator and treated as 0
        opt.record_tick(grid_power_w=0, pv_power_w=50000, load_power_w=0, battery_power_w=0,
                         price_eur_kwh=0.1, interval_sec=30)
        assert opt._peak_pv_w[date.today()] == 1000

    def test_efficiency_from_production_and_losses(self, opt):
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, today_production_kwh_ha=10.0, today_losses_kwh_ha=1.0,
        )
        assert opt.today_efficiency() == pytest.approx(0.9)

    def test_efficiency_none_when_production_zero(self, opt):
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, today_production_kwh_ha=0.0, today_losses_kwh_ha=0.0,
        )
        assert opt.today_efficiency() is None

    def test_bilanz_computed_when_ha_sensors_available(self, opt):
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=1000, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=3600, load_total_kwh_ha=5.0, grid_import_kwh_ha=8.0, bat_discharge_kwh_ha=2.0,
        )
        # bilanz = grid_import - load + bat_discharge = 8 - 5 + 2 = 5
        assert opt.today_grid_charge_kwh_bilanz() == pytest.approx(5.0)


class TestLifetimeCounterAnchoring:
    def test_cold_start_anchors_from_daily_sensor(self, opt):
        today = date.today()
        # lifetime=100, daily-so-far=10 -> anchor=90 -> delta=10
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=100.0, grid_import_kwh_ha=10.0,
        )
        assert opt.today_grid_import_kwh() == pytest.approx(10.0)

    def test_delta_increases_as_total_rises(self, opt):
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=100.0, grid_import_kwh_ha=10.0,
        )
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=102.5, grid_import_kwh_ha=12.5,
        )
        assert opt.today_grid_import_kwh() == pytest.approx(12.5)

    def test_single_tick_backwards_glitch_is_ignored(self, opt):
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=100.0, grid_import_kwh_ha=10.0,
        )
        # A single bad read below the anchor must not re-anchor or move the delta
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=5.0, grid_import_kwh_ha=10.0,
        )
        assert opt.today_grid_import_kwh() == pytest.approx(10.0)   # unchanged from tick 1

    def test_persistent_drop_is_treated_as_a_real_reset(self, opt):
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=100.0, grid_import_kwh_ha=10.0,
        )
        # Two consecutive readings below the anchor -> genuine reset, re-anchor
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=1.0, grid_import_kwh_ha=0.5,
        )
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=2.0, grid_import_kwh_ha=1.5,
        )
        # After re-anchoring at (1.0 - 0.5)=0.5, a total of 2.0 gives delta 1.5
        assert opt.today_grid_import_kwh() == pytest.approx(1.5)

    def test_no_lifetime_counter_falls_back_to_ha_daily_sensor(self, opt):
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_kwh_ha=7.0,   # no *_total_kwh_ha
        )
        assert opt.today_grid_import_kwh() == pytest.approx(7.0)

    def test_day_rollover_anchors_fresh_without_daily_sensor_bootstrap(self, opt):
        today = date.today()
        opt._total_anchor["grid_import"] = (today - timedelta(days=1), 50.0)
        opt.record_tick(
            grid_power_w=0, pv_power_w=0, load_power_w=0, battery_power_w=0, price_eur_kwh=0.1,
            interval_sec=30, grid_import_total_kwh_ha=120.0, grid_import_kwh_ha=999.0,
        )
        # New day: anchor = current total (120), NOT total - daily_sensor,
        # so delta is 0 right at rollover, not "999" from yesterday's daily sensor.
        assert opt.today_grid_import_kwh() == pytest.approx(0.0)


class TestDischargeTariff:
    @pytest.mark.asyncio
    async def test_configured_value_wins(self, opt):
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.35
        assert await opt.avg_discharge_tariff_eur_kwh() == 0.35

    @pytest.mark.asyncio
    async def test_derived_from_history_when_not_configured(self, opt):
        opt._store.recent_days = [
            {"discharge_value_eur": 3.0, "discharge_kwh_ticks": 10.0},
            {"discharge_value_eur": 2.0, "discharge_kwh_ticks": 5.0},
        ]
        value = await opt.avg_discharge_tariff_eur_kwh()
        assert value == pytest.approx(5.0 / 15.0)

    @pytest.mark.asyncio
    async def test_none_without_any_discharge_history(self, opt):
        opt._store.recent_days = []
        assert await opt.avg_discharge_tariff_eur_kwh() is None

    @pytest.mark.asyncio
    async def test_below_cheap_threshold_is_rejected_as_implausible(self, opt):
        opt._cfg.cheap_rate_threshold_eur = 0.10
        opt._store.recent_days = [
            {"discharge_value_eur": 0.5, "discharge_kwh_ticks": 10.0},   # 0.05 €/kWh
        ]
        assert await opt.avg_discharge_tariff_eur_kwh() is None

    @pytest.mark.asyncio
    async def test_result_is_cached_per_day(self, opt):
        opt._store.recent_days = [{"discharge_value_eur": 3.0, "discharge_kwh_ticks": 10.0}]
        first = await opt.avg_discharge_tariff_eur_kwh()
        opt._store.recent_days = []   # change underlying data
        second = await opt.avg_discharge_tariff_eur_kwh()
        assert first == second   # cache hit, not recomputed


class TestRoi:
    def test_roi_positive_when_savings_exceed_cost(self, opt):
        opt._grid_charge_kwh_bilanz[date.today()] = 5.0
        opt._efficiency[date.today()] = 0.9
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.35
        opt._grid_charge_cost_eur[date.today()] = 1.0
        opt._grid_charge_kwh[date.today()] = 5.0
        roi = opt.today_grid_charge_roi_eur()
        # usable = 5*0.9=4.5, saving=4.5*0.35=1.575, roi=1.575-1.0=0.575
        assert roi == pytest.approx(0.575)

    def test_roi_none_without_bilanz(self, opt):
        assert opt.today_grid_charge_roi_eur() is None

    def test_roi_uses_the_battery_round_trip(self, opt):
        """v4.2.8: not the inverter's (production − losses) ÷ production."""
        opt._grid_charge_kwh_bilanz[date.today()] = 5.0
        opt._efficiency[date.today()] = 0.15          # cloudy day loss ratio – ignored
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.35
        opt._grid_charge_cost_eur[date.today()] = 1.0
        opt._grid_charge_kwh[date.today()] = 5.0
        assert opt.today_grid_charge_roi_eur() == pytest.approx(5 * 0.9 * 0.35 - 1.0)  # default
        opt.set_round_trip(0.8)
        assert opt.today_grid_charge_roi_eur() == pytest.approx(5 * 0.8 * 0.35 - 1.0)

    def test_roi_none_without_configured_discharge_tariff(self, opt):
        opt._grid_charge_kwh_bilanz[date.today()] = 5.0
        opt._efficiency[date.today()] = 0.9
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.0
        assert opt.today_grid_charge_roi_eur() is None


class TestRateHelpers:
    def test_is_cheap_rate(self, opt):
        assert opt.is_cheap_rate(0.05) is True
        assert opt.is_cheap_rate(0.15) is False
        assert opt.is_cheap_rate(None) is False

    def test_price_tier(self, opt):
        assert opt.price_tier(0.05) == "low"
        assert opt.price_tier(0.15) == "medium"
        assert opt.price_tier(0.30) == "high"
        assert opt.price_tier(None) is None


class TestSummary:
    def test_summary_basic_fields(self, opt):
        opt.record_tick(grid_power_w=1000, pv_power_w=0, load_power_w=1000, battery_power_w=0,
                         price_eur_kwh=0.30, interval_sec=3600)
        s = opt.summary()
        assert s["today_grid_cost_eur"] == pytest.approx(0.30)
        assert "today_grid_charge_roi_eur" not in s   # no bilanz/efficiency yet

    def test_summary_includes_bilanz_and_roi_when_available(self, opt):
        opt._grid_charge_kwh_bilanz[date.today()] = 5.0
        opt._grid_charge_kwh[date.today()] = 5.0
        opt._efficiency[date.today()] = 0.9
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.35
        s = opt.summary()
        assert "today_grid_charge_kwh_bilanz" in s
        assert "today_efficiency_pct" in s
        assert "today_grid_charge_roi_eur" in s

    @pytest.mark.asyncio
    async def test_summary_with_db_adds_month_and_year(self, opt):
        opt._store.month = {"grid_cost_eur": 12.0}
        opt._store.year = {"grid_cost_eur": 100.0}
        s = await opt.summary_with_db()
        assert s["month_grid_cost_eur"] == 12.0
        assert s["year_grid_cost_eur"] == 100.0


class TestRestoreToday:
    @pytest.mark.asyncio
    async def test_restore_repopulates_accumulators(self, opt):
        today = date.today()
        opt._store.days[str(today)] = {
            "grid_import_kwh": 3.0, "grid_cost_eur": 0.9, "peak_pv_w": 2500.0,
        }
        await opt.restore_today()
        assert opt.today_grid_import_kwh() == 3.0
        assert opt._peak_pv_w[today] == 2500.0

    @pytest.mark.asyncio
    async def test_restore_noop_when_no_row_exists(self, opt):
        await opt.restore_today()   # must not raise
        assert opt.today_grid_import_kwh() == 0.0

    @pytest.mark.asyncio
    async def test_restore_detects_downtime_gap(self, opt):
        today = date.today()
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        opt._store.days[str(today)] = {"last_flush_ts": old_ts}
        opt._cfg.update_interval_sec = 30
        await opt.restore_today()
        assert any("Data gap" in w for w in opt.get_startup_warnings())

    @pytest.mark.asyncio
    async def test_restore_no_gap_warning_for_recent_flush(self, opt):
        today = date.today()
        recent_ts = datetime.now(timezone.utc).isoformat()
        opt._store.days[str(today)] = {"last_flush_ts": recent_ts}
        opt._cfg.update_interval_sec = 30
        await opt.restore_today()
        assert opt.get_startup_warnings() == []

    @pytest.mark.asyncio
    async def test_gap_warning_cleared_once_accounting_runs(self, opt):
        today = date.today()
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        opt._store.days[str(today)] = {"last_flush_ts": old_ts}
        opt._cfg.update_interval_sec = 30
        await opt.restore_today()
        assert "no accounting since" in opt.get_startup_warnings()[0]
        opt.clear_startup_warnings()
        assert opt.get_startup_warnings() == []


class TestFixesV429:
    @pytest.mark.asyncio
    async def test_week_comes_from_the_database_after_a_restart(self, opt):
        """01.12.2026: 22.83 € shown, about 60 € real – memory held only today."""
        today = date.today()
        opt._store.recent_days = [
            {"date": (today - timedelta(days=d)).isoformat(), "grid_cost_eur": 8.0, "pv_savings_eur": 1.0}
            for d in range(0, 8)                       # today and 7 days back
        ]
        opt._grid_cost_eur[today] = 3.0               # today live (newer than the DB row)
        opt._pv_saved_eur[today] = 0.5
        s = await opt.summary_with_db()
        assert s["week_grid_cost_eur"] == pytest.approx(6 * 8.0 + 3.0)   # 6 past days + today
        assert s["week_pv_savings_eur"] == pytest.approx(6 * 1.0 + 0.5)

    def test_roi_uses_the_derived_discharge_tariff(self, opt):
        today = date.today()
        opt._grid_charge_kwh_bilanz[today] = 5.0
        opt._grid_charge_cost_eur[today] = 1.0
        opt._grid_charge_kwh[today] = 5.0
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.0
        assert opt.today_grid_charge_roi_eur() is None              # nothing derived yet
        opt._discharge_tariff_cache = (today, 0.36)
        assert opt.today_grid_charge_roi_eur() == pytest.approx(5 * 0.9 * 0.36 - 1.0)
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.40                 # configured wins
        assert opt.today_grid_charge_roi_eur() == pytest.approx(5 * 0.9 * 0.40 - 1.0)

    def test_avg_paid_price(self, opt):
        opt.record_tick(grid_power_w=2000, pv_power_w=0, load_power_w=2000, battery_power_w=0,
                        price_eur_kwh=0.2744, interval_sec=3600)
        assert opt.summary()["today_avg_paid_price_eur_kwh"] == pytest.approx(0.2744)

    def test_no_avg_price_without_import(self, opt):
        assert opt.summary()["today_avg_paid_price_eur_kwh"] is None


class TestReviewFixes:
    """v4.3.0: consistent average price, fresh ROI tariff, one round trip, week cache."""

    def test_avg_paid_price_ignores_the_inverter_daily_total(self, opt):
        # the inverter counted 10 kWh today (part of it while the add-on was down),
        # but the cost only knows the 2 kWh seen in ticks
        opt.record_tick(grid_power_w=2000, pv_power_w=0, load_power_w=2000, battery_power_w=0,
                        price_eur_kwh=0.30, interval_sec=3600, grid_import_kwh_ha=10.0)
        assert opt.today_grid_import_kwh() == pytest.approx(10.0)
        assert opt.summary()["today_avg_paid_price_eur_kwh"] == pytest.approx(0.30)

    @pytest.mark.asyncio
    async def test_avg_paid_price_survives_a_restart(self, opt):
        opt._store.days[str(date.today())] = {"grid_cost_eur": 0.60, "grid_import_kwh_ticks": 2.0}
        await opt.restore_today()
        assert opt.today_avg_paid_price_eur_kwh() == pytest.approx(0.30)

    @pytest.mark.asyncio
    async def test_no_avg_paid_price_on_the_upgrade_day(self, opt):
        opt._store.days[str(date.today())] = {"grid_cost_eur": 0.60, "grid_import_kwh": 2.0}
        await opt.restore_today()
        opt.record_tick(grid_power_w=2000, pv_power_w=0, load_power_w=2000, battery_power_w=0,
                        price_eur_kwh=0.30, interval_sec=3600)
        assert opt.today_avg_paid_price_eur_kwh() is None

    def test_roi_ignores_yesterdays_derived_tariff(self, opt):
        today = date.today()
        opt._grid_charge_kwh_bilanz[today] = 5.0
        opt._grid_charge_cost_eur[today] = 1.0
        opt._grid_charge_kwh[today] = 5.0
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.0
        opt._discharge_tariff_cache = (today - timedelta(days=1), 0.36)
        assert opt.today_grid_charge_roi_eur() is None

    def test_roi_uses_the_round_trip_in_use(self, opt):
        today = date.today()
        opt._grid_charge_kwh_bilanz[today] = 5.0
        opt._grid_charge_cost_eur[today] = 1.0
        opt._grid_charge_kwh[today] = 5.0
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.40
        opt.set_round_trip(0.8)
        assert opt.today_grid_charge_roi_eur() == pytest.approx(5 * 0.8 * 0.40 - 1.0)

    @pytest.mark.asyncio
    async def test_week_sums_the_six_days_before_today_in_sql(self, opt):
        today = date.today()
        seen = []

        async def query_range(since, until):
            seen.append((since, until))
            return {"grid_cost_eur": 8.0, "pv_savings_eur": None}
        opt._store.query_range = query_range
        opt._grid_cost_eur[today] = 1.0
        s = await opt.summary_with_db()
        assert seen == [(today - timedelta(days=6), today)]
        assert s["week_grid_cost_eur"] == pytest.approx(9.0)
        assert s["week_pv_savings_eur"] == pytest.approx(0.0)


class TestIncompleteGridChargeCost:
    """Energy comes from the inverter's daily counters, cost only from the ticks."""

    @staticmethod
    def _charge_tick(opt, import_ha, load_ha):
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.40
        opt.record_tick(grid_power_w=5000, pv_power_w=0, load_power_w=1000, battery_power_w=-4000,
                        price_eur_kwh=0.25, interval_sec=3600, grid_import_kwh_ha=import_ha,
                        load_total_kwh_ha=load_ha, bat_discharge_kwh_ha=0.0)

    def test_roi_and_cost_hidden_when_charging_was_missed(self, opt):
        self._charge_tick(opt, import_ha=22.0, load_ha=6.0)      # 16 kWh charged, 4 seen
        s = opt.summary()
        assert s["today_grid_charge_kwh_bilanz"] == pytest.approx(16.0)
        assert "today_grid_charge_cost_bilanz_eur" not in s
        assert "today_grid_charge_roi_eur" not in s

    def test_small_gap_is_priced_with_the_average(self, opt):
        self._charge_tick(opt, import_ha=5.5, load_ha=1.0)       # 4.5 kWh charged, 4 seen
        s = opt.summary()
        assert s["today_grid_charge_cost_bilanz_eur"] == pytest.approx(4.5 * 0.25)
        assert s["today_grid_charge_roi_eur"] == pytest.approx(4.5 * (0.9 * 0.40 - 0.25))

    @pytest.mark.asyncio
    async def test_hidden_when_the_priced_import_is_unknown(self, opt):
        opt._store.days[str(date.today())] = {"grid_cost_eur": 0.60, "grid_charge_kwh": 4.0,
                                             "grid_charge_kwh_bilanz": 4.0}
        await opt.restore_today()
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.40
        assert opt.today_grid_charge_cost_bilanz_eur() is None
        assert opt.today_grid_charge_roi_eur() is None

    def test_no_roi_without_grid_charging(self, opt):
        opt._cfg.avg_discharge_tariff_eur_kwh = 0.40
        opt._grid_charge_kwh_bilanz[date.today()] = 0.3          # inverter losses only
        assert opt.today_grid_charge_roi_eur() is None
