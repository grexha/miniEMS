"""Smoke test: setup, hot-water service, unload with HA's shared session."""
from datetime import datetime, timezone

from pytest_homeassistant_custom_component.common import MockConfigEntry

URL = "http://addon:8080"


def _status():
    return {"last_updated": datetime.now(timezone.utc).isoformat(), "mode": "Idle"}


async def test_setup_service_unload(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/api/status", json=_status())
    aioclient_mock.post(f"{URL}/api/hot_water/adhoc", json={"ok": True, "adhoc": True})
    entry = MockConfigEntry(domain="miniems", data={"base_url": URL}, unique_id="miniems")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data is not None
    assert hass.services.has_service("miniems", "hot_water_adhoc")

    resp = await hass.services.async_call("miniems", "hot_water_adhoc", {"action": "start"},
                                          blocking=True, return_response=True)
    assert resp == {"ok": True, "adhoc": True}
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert posts and posts[0][2] == {"action": "start"}

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_adhoc_error_is_reported(hass, aioclient_mock):
    import pytest
    from homeassistant.exceptions import HomeAssistantError
    aioclient_mock.get(f"{URL}/api/status", json=_status())
    aioclient_mock.post(f"{URL}/api/hot_water/adhoc", status=409, json={"error": "hot water off"})
    entry = MockConfigEntry(domain="miniems", data={"base_url": URL}, unique_id="miniems")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="hot water off"):
        await hass.services.async_call("miniems", "hot_water_adhoc", {"action": "start"},
                                       blocking=True, return_response=True)


async def test_config_flow_checks_connection(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/api/status", json=_status())
    result = await hass.config_entries.flow.async_init("miniems", context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"base_url": URL})
    assert result["type"] == "create_entry"
