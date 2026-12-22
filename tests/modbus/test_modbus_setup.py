"""Tests for the Powerbaas Modbus async_setup_entry (coordinator wiring, offline detection, role)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntryState, current_entry
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.powerbaas.const import (
    CONF_DEVICE_TYPE,
    DEVICE_TYPE_MODBUS,
    DOMAIN,
    OFFLINE_AFTER_CONSECUTIVE_FAILURES,
)
from custom_components.powerbaas.devices.modbus import async_setup_entry
from custom_components.powerbaas.devices.modbus import const as modbus_const
from custom_components.powerbaas.devices.modbus.const import (
    CONF_DETAILS_INTERVAL,
    CONF_DEVICE_URL,
    CONF_POWERED_BY_INVERTER,
    CONF_SCAN_INTERVAL,
)

SOLAR = {"current": 1234, "today": 5.6, "total": 7890.1, "status": "Normal", "inverter": "solax_x1_aa55", "online": True}
BATTERY = {
    "power": -800, "soc": 55, "soh": 98, "voltage": 52.1, "current": -15.3, "temperature": 21.5,
    "status": "Charging", "error": None, "device": "pylontech", "online": True, "control": "auto",
    "setpointWatts": None,
}
SYSTEM = {"system": {"firmwareVersion": 7, "ip": "192.168.30.50", "upSince": "2026-12-19 09:19:13",
                     "wifiStrength": -60, "product": "powerbaas-modbus"}}
DETAILS = {"inverter": "solax_x1_aa55", "supported": True, "online": True, "valid": True,
           "mode": 2, "pv": [{"voltage": 79.9, "current": 0.3, "power": 24}]}
FIRMWARE = {"currentVersion": 7, "latestVersion": 7, "updateAvailable": False, "status": "up_to_date"}


class _FakeResponse:
    def __init__(self, json_data: Any, status: int = 200) -> None:
        self.status = status
        self._json_data = json_data

    async def json(self, content_type=None):  # noqa: ANN001
        return self._json_data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc_info):
        return False


class _FakeSession:
    """Answers each `.get()` from a per-path response, or raises when the path is down."""

    def __init__(self, role: str = "solar") -> None:
        self.calls: list[str] = []
        self.down = False
        self.responses: dict[str, Any] = {
            "/api/device": {"role": role},
            "/api/solar": SOLAR,
            "/api/solar/details": DETAILS,
            "/api/battery": BATTERY,
            "/api/system": SYSTEM,
            "/api/firmware/check": FIRMWARE,
        }

    def get(self, url: str, timeout=None):  # noqa: ANN001
        path = url.split("192.168.30.50", 1)[1]
        self.calls.append(path)
        if self.down:
            raise aiohttp.ClientError("boom")
        return _FakeResponse(self.responses[path])


def _make_entry(hass, **data):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_DEVICE_TYPE: DEVICE_TYPE_MODBUS,
            CONF_DEVICE_URL: "http://192.168.30.50",
            "device_id": "pb-modbus-test",
            CONF_SCAN_INTERVAL: 3,
            **data,
        },
        title="Powerbaas Modbus",
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.SETUP_IN_PROGRESS)
    return entry


async def _setup(hass, monkeypatch, session, **data):
    monkeypatch.setattr(
        "custom_components.powerbaas.devices.modbus.client.async_get_clientsession",
        lambda _hass: session,
    )
    entry = _make_entry(hass, **data)
    token = current_entry.set(entry)
    try:
        return entry, await async_setup_entry(hass, entry)
    finally:
        current_entry.reset(token)


async def _go_offline(coordinator, session) -> None:
    session.down = True
    for _ in range(OFFLINE_AFTER_CONSECUTIVE_FAILURES):
        await coordinator.async_refresh()


async def test_solar_setup_fills_all_data(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    _entry, result = await _setup(hass, monkeypatch, session)

    coordinator = result["coordinator"]
    assert coordinator.role == "solar"
    assert coordinator.update_interval.total_seconds() == 3
    assert coordinator.data["reading"]["current"] == 1234
    assert coordinator.data["system"]["firmwareVersion"] == 7
    assert coordinator.data["firmware"]["latestVersion"] == 7
    assert "/api/battery" not in session.calls


async def test_battery_role_polls_battery_endpoint(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession(role="battery")
    _entry, result = await _setup(hass, monkeypatch, session)

    coordinator = result["coordinator"]
    assert coordinator.role == "battery"
    assert coordinator.data["reading"]["soc"] == 55
    assert "/api/solar" not in session.calls


async def test_setup_raises_not_ready_when_unreachable(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    session.down = True

    with pytest.raises(ConfigEntryNotReady):
        await _setup(hass, monkeypatch, session)


async def test_info_is_only_refetched_after_its_interval(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 3s scan_interval must not hit /api/system and /api/device on every poll."""
    session = _FakeSession()
    _entry, result = await _setup(hass, monkeypatch, session)
    coordinator = result["coordinator"]
    session.calls.clear()

    await coordinator.async_refresh()

    assert session.calls == ["/api/solar"]
    # Carried forward from the previous cycle.
    assert coordinator.data["system"]["ip"] == "192.168.30.50"
    assert coordinator.data["firmware"]["latestVersion"] == 7


async def test_failed_info_fetch_keeps_previous_values(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    _entry, result = await _setup(hass, monkeypatch, session)
    coordinator = result["coordinator"]

    session.responses["/api/system"] = ["not", "a", "dict"]
    coordinator._info_fetched_at -= modbus_const.INFO_REFRESH_INTERVAL
    await coordinator.async_refresh()

    assert coordinator.data["system"]["ip"] == "192.168.30.50"
    assert coordinator.device_online is True


async def test_offline_raises_repair_issue_and_recovers(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    entry, result = await _setup(hass, monkeypatch, session)
    coordinator = result["coordinator"]
    registry = issue_registry.async_get(hass)
    issue_id = f"modbus_offline_{entry.entry_id}"

    await _go_offline(coordinator, session)
    assert coordinator.device_online is False
    assert registry.async_get_issue(DOMAIN, issue_id) is not None

    session.down = False
    await coordinator.async_refresh()
    assert coordinator.device_online is True
    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_powered_by_inverter_goes_offline_without_repair_issue(
    hass, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stick powered by the inverter is down every night: no repair issue for that."""
    session = _FakeSession()
    entry, result = await _setup(hass, monkeypatch, session, **{CONF_POWERED_BY_INVERTER: True})
    coordinator = result["coordinator"]

    await _go_offline(coordinator, session)

    assert coordinator.device_online is False
    assert issue_registry.async_get(hass).async_get_issue(DOMAIN, f"modbus_offline_{entry.entry_id}") is None


async def test_listeners_notified_when_device_goes_offline(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    """DataUpdateCoordinator only notifies listeners on the first failed refresh,
    so the Nth failure that flips device_online must notify them itself."""
    session = _FakeSession()
    _entry, result = await _setup(hass, monkeypatch, session)
    coordinator = result["coordinator"]

    observed: list[bool] = []
    remove_listener = coordinator.async_add_listener(lambda: observed.append(coordinator.device_online))
    try:
        await _go_offline(coordinator, session)
    finally:
        remove_listener()

    assert False in observed


async def test_role_change_schedules_one_reload(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    entry, result = await _setup(hass, monkeypatch, session)
    coordinator = result["coordinator"]
    reload = MagicMock()
    monkeypatch.setattr(hass.config_entries, "async_schedule_reload", reload)

    session.responses["/api/device"] = {"role": "battery"}
    for _ in range(2):
        coordinator._info_fetched_at -= modbus_const.INFO_REFRESH_INTERVAL
        await coordinator.async_refresh()

    reload.assert_called_once_with(entry.entry_id)
    # Keeps polling the role its entities were built for until the reload.
    assert coordinator.role == "solar"


async def test_solar_setup_reads_details_once(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    _entry, result = await _setup(hass, monkeypatch, session, **{CONF_DETAILS_INTERVAL: 45})

    details = result["details_coordinator"]
    assert details.data["pv"][0]["power"] == 24
    assert details.update_interval.total_seconds() == 45
    assert session.calls.count("/api/solar/details") == 1


async def test_details_interval_defaults_to_30_seconds(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    _entry, result = await _setup(hass, monkeypatch, _FakeSession())
    assert result["details_coordinator"].update_interval.total_seconds() == 30


async def test_battery_role_has_no_details(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession(role="battery")
    _entry, result = await _setup(hass, monkeypatch, session)

    assert result["details_coordinator"] is None
    assert "/api/solar/details" not in session.calls


async def test_failed_details_read_does_not_fail_setup_or_count_offline(
    hass, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _FakeSession()
    session.responses["/api/solar/details"] = "not json"
    _entry, result = await _setup(hass, monkeypatch, session)

    details = result["details_coordinator"]
    assert details.data is None
    for _ in range(OFFLINE_AFTER_CONSECUTIVE_FAILURES):
        await details.async_refresh()
    assert result["coordinator"].device_online is True


async def test_details_coordinator_hands_new_fields_over(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    _entry, result = await _setup(hass, monkeypatch, session)
    details = result["details_coordinator"]
    details.known_keys.update({"mode", "pv_1_voltage", "pv_1_current", "pv_1_power"})
    handed: list = []
    details.on_new_fields = handed.extend

    await details.async_refresh()
    assert handed == []

    session.responses["/api/solar/details"] = {**DETAILS, "temperature": 25}
    await details.async_refresh()
    await details.async_refresh()
    assert [field.key for field in handed] == ["temperature"]


async def test_inverter_profile_change_schedules_one_reload(hass, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another inverter profile has other details fields: rebuild the entities."""
    session = _FakeSession()
    entry, result = await _setup(hass, monkeypatch, session)
    coordinator = result["coordinator"]
    reload = MagicMock()
    monkeypatch.setattr(hass.config_entries, "async_schedule_reload", reload)

    await coordinator.async_refresh()
    reload.assert_not_called()

    session.responses["/api/solar"] = {**SOLAR, "inverter": "saj_zonneplan"}
    await coordinator.async_refresh()
    await coordinator.async_refresh()

    reload.assert_called_once_with(entry.entry_id)
