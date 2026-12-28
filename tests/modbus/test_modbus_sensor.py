"""Sensor values for the Powerbaas Modbus: inverter offline, null battery fields, timestamps."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.powerbaas.devices.modbus.const import (
    BATTERY_SENSORS,
    DIAGNOSTIC_SENSORS,
    SOLAR_SENSORS,
)
from custom_components.powerbaas.devices.modbus.sensor import (
    ModbusEnergySensor,
    ModbusFieldSensor,
    async_setup_entry,
    solar_value,
)

# /api/solar while the inverter is off and the stick hasn't read it since it booted.
INVERTER_OFFLINE = {"current": 0, "today": 0, "total": 0, "status": "Offline", "inverter": "solax_x1_aa55", "online": False}
# /api/solar from a real stick in the evening: the inverter ran today and is off
# now, and the firmware keeps reporting the last today/total it read.
INVERTER_OFF_AFTER_RUNNING = {
    "current": 0, "today": 0.20000000298023224, "total": 24223.30078125,
    "status": "Offline", "inverter": "solax_x1_aa55", "online": False,
}


def _sensor(
    table, suffix: str, data: dict, *, role: str = "solar", online: bool = True, cls=ModbusFieldSensor
) -> ModbusFieldSensor:
    coordinator = SimpleNamespace(
        data=data,
        role=role,
        device_online=online,
        device_name="Powerbaas Modbus",
        device_url="http://192.168.30.50",
    )
    field = next(f for f in table if f[-1] == suffix)
    name, path, unit, device_class, state_class, multiplier, entity_category, icon, unique_suffix = field
    entry = MagicMock()
    entry.entry_id = "modbus_entry"
    return cls(
        coordinator,
        entry,
        name=name,
        path=path,
        unit=unit,
        device_class=device_class,
        state_class=state_class,
        multiplier=multiplier,
        entity_category=entity_category,
        icon=icon,
        unique_suffix=unique_suffix,
    )


@pytest.mark.parametrize(("field", "expected"), [("today", 0.2), ("total", 24223.301)])
def test_inverter_off_after_running_keeps_firmware_totals(field: str, expected: float) -> None:
    """Regression: today/total went unavailable in the evening although the stick
    still reported them - they were dropped whenever online was false."""
    assert solar_value(field, INVERTER_OFF_AFTER_RUNNING) == expected


def test_energy_sensor_shows_firmware_totals_with_inverter_off_on_first_poll() -> None:
    """Right after installing or restarting at night, with no remembered value."""
    sensor = _sensor(SOLAR_SENSORS, "solar_energy_total", {"reading": INVERTER_OFF_AFTER_RUNNING}, cls=ModbusEnergySensor)
    assert sensor.available is True
    assert sensor.native_value == 24223.301


def test_inverter_offline_reports_zero_watts() -> None:
    assert solar_value("current", INVERTER_OFFLINE) == 0


@pytest.mark.parametrize("field", ["today", "total"])
def test_not_read_since_boot_energy_has_no_value_not_zero(field: str) -> None:
    """total_increasing dropping to 0 is a meter reset to HA: it would book the
    whole lifetime total again once the inverter comes back."""
    assert solar_value(field, INVERTER_OFFLINE) is None


def test_zero_total_is_never_valid_even_when_online() -> None:
    assert solar_value("total", {"total": 0, "online": True}) is None


def test_zero_today_is_valid_with_a_real_total() -> None:
    assert solar_value("today", {"today": 0, "total": 7890.1, "online": True}) == 0


def test_online_solar_values_pass_through() -> None:
    reading = {"current": 1234, "today": 5.6, "total": 7890.1, "status": "Normal", "online": True}
    assert solar_value("current", reading) == 1234
    assert solar_value("today", reading) == 5.6
    assert solar_value("total", reading) == 7890.1
    assert solar_value("status", reading) == "Normal"


ONLINE = {"current": 1234, "today": 5.6, "total": 7890.1, "status": "Normal", "online": True}


@pytest.mark.parametrize(("suffix", "expected"), [("solar_energy_today", 5.6), ("solar_energy_total", 7890.1)])
def test_energy_keeps_last_value_while_inverter_offline(suffix: str, expected: float) -> None:
    """At night the day's and lifetime production are still known: keep showing them."""
    sensor = _sensor(SOLAR_SENSORS, suffix, {"reading": ONLINE}, cls=ModbusEnergySensor)
    assert sensor.native_value == expected

    sensor.coordinator.data = {"reading": INVERTER_OFFLINE}

    assert sensor.available is True
    assert sensor.native_value == expected


def test_energy_without_any_value_yet_is_unavailable() -> None:
    sensor = _sensor(SOLAR_SENSORS, "solar_energy_total", {"reading": INVERTER_OFFLINE}, cls=ModbusEnergySensor)
    assert sensor.available is False


def test_energy_unavailable_while_stick_offline() -> None:
    sensor = _sensor(SOLAR_SENSORS, "solar_energy_total", {"reading": ONLINE}, cls=ModbusEnergySensor)
    assert sensor.native_value == 7890.1

    sensor.coordinator.device_online = False

    assert sensor.available is False


async def test_energy_restores_last_value_after_restart() -> None:
    """A Home Assistant restart at night must not leave the totals unavailable until sunrise."""
    sensor = _sensor(SOLAR_SENSORS, "solar_energy_total", {"reading": INVERTER_OFFLINE}, cls=ModbusEnergySensor)
    sensor.async_get_last_sensor_data = AsyncMock(return_value=SimpleNamespace(native_value=7890.1))
    with patch(
        "homeassistant.helpers.update_coordinator.CoordinatorEntity.async_added_to_hass", AsyncMock()
    ):
        await sensor.async_added_to_hass()

    assert sensor.available is True
    assert sensor.native_value == 7890.1


def test_solar_power_sensor_shows_zero_while_inverter_offline() -> None:
    sensor = _sensor(SOLAR_SENSORS, "solar_power", {"reading": INVERTER_OFFLINE})
    assert sensor.available is True
    assert sensor.native_value == 0


def test_battery_null_field_is_unavailable() -> None:
    sensor = _sensor(BATTERY_SENSORS, "battery_soc", {"reading": {"soc": None}}, role="battery")
    assert sensor.available is False


def test_battery_power_keeps_api_sign() -> None:
    """Positive = discharging, as the API reports and HA's Energy dashboard expects."""
    sensor = _sensor(BATTERY_SENSORS, "battery_power", {"reading": {"power": -800}}, role="battery")
    assert sensor.native_value == -800


def test_every_field_unavailable_while_stick_offline() -> None:
    sensor = _sensor(DIAGNOSTIC_SENSORS, "device_ip", {"system": {"ip": "192.168.30.50"}}, online=False)
    assert sensor.available is False


def test_up_since_is_parsed_as_local_timestamp() -> None:
    sensor = _sensor(DIAGNOSTIC_SENSORS, "device_up_since", {"system": {"upSince": "2026-12-19 09:19:13"}})
    value = sensor.native_value
    assert isinstance(value, datetime)
    assert value.tzinfo is not None
    assert (value.year, value.hour, value.minute, value.second) == (2026, 9, 19, 13)


def test_role_comes_from_coordinator_data() -> None:
    sensor = _sensor(DIAGNOSTIC_SENSORS, "device_role", {"role": "solar"})
    assert sensor.native_value == "solar"


def test_only_energy_today_starts_disabled() -> None:
    data = {"reading": {"today": 1.0, "total": 100.0, "current": 500, "online": True}}
    assert _sensor(SOLAR_SENSORS, "solar_energy_today", data).entity_registry_enabled_default is False
    assert _sensor(SOLAR_SENSORS, "solar_energy_total", data).entity_registry_enabled_default is True
    assert _sensor(SOLAR_SENSORS, "solar_power", data).entity_registry_enabled_default is True


@pytest.mark.parametrize(
    ("role", "expected", "absent"),
    [("solar", "solar_energy_total", "battery_soc"), ("battery", "battery_soc", "solar_energy_total")],
)
async def test_entities_follow_role(role: str, expected: str, absent: str) -> None:
    coordinator = SimpleNamespace(
        data={"reading": {}, "system": {}}, role=role, device_online=True,
        device_name="Powerbaas Modbus", device_url="http://192.168.30.50",
    )
    entry = MagicMock()
    entry.entry_id = "modbus_entry"
    hass = SimpleNamespace(data={"powerbaas": {"modbus_entry": {"coordinator": coordinator}}})
    added: list = []

    await async_setup_entry(hass, entry, added.extend)

    unique_ids = {entity.unique_id for entity in added}
    assert f"modbus_entry_{expected}" in unique_ids
    assert f"modbus_entry_{absent}" not in unique_ids
    energy = [entity for entity in added if entity.device_class == "energy"]
    assert all(isinstance(entity, ModbusEnergySensor) for entity in energy)
    assert "modbus_entry_status" in unique_ids
    assert all(entity.should_poll is False for entity in added)
