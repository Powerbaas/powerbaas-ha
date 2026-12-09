"""A P1 sensor whose key is missing from the API response has no value.

`PowerBaasSensor.native_value` used to return `{}` for a missing key (e.g.
no `dynamicPrices` without a dynamic tariff, or right after a restart).
Home Assistant then refuses to add a sensor with a unit: "it has the
non-numeric value: '{}'", and the entity stays unavailable.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.powerbaas.devices.p1_meter.const import (
    DIAGNOSTIC_SENSORS,
    MAIN_SENSORS,
    SOLAR_SENSORS,
)
from custom_components.powerbaas.devices.p1_meter.sensor import PowerBaasSensor


def _sensor(name: str, data) -> PowerBaasSensor:
    """A PowerBaasSensor for one const tuple, reading `data` as coordinator.data."""
    definition = next(d for d in MAIN_SENSORS + SOLAR_SENSORS + DIAGNOSTIC_SENSORS if d[0] == name)
    _, path, unit, device_class, state_class, multiplier, *_ = definition
    sensor = object.__new__(PowerBaasSensor)
    sensor.coordinator = SimpleNamespace(data=data)
    sensor._path = path
    sensor._attr_native_unit_of_measurement = unit
    sensor._attr_device_class = device_class
    sensor._attr_state_class = state_class
    sensor._multiplier = multiplier
    sensor._last_value = None
    return sensor


@pytest.mark.parametrize(
    "data",
    [
        {"meterReading": {"powerUsage": 100}},
        {"dynamicPrices": {}},
        {"dynamicPrices": None},
    ],
    ids=["no dynamicPrices", "empty dynamicPrices", "null dynamicPrices"],
)
@pytest.mark.parametrize("name", ["Dynamic Tariff - Usage", "Dynamic Tariff - Return"])
def test_missing_dynamic_tariff_is_none(name: str, data) -> None:
    assert _sensor(name, data).native_value is None


def test_dynamic_tariff_with_a_price() -> None:
    data = {"dynamicPrices": {"usage": 23.5, "return": 19.5}}
    assert _sensor("Dynamic Tariff - Usage", data).native_value == 23.5
    assert _sensor("Dynamic Tariff - Return", data).native_value == 19.5


def test_missing_solar_reading_is_none() -> None:
    data = {"meterReading": {"powerUsage": 100}}
    assert _sensor("Solar Current Power", data).native_value is None
    assert _sensor("Solar Total Production", data).native_value is None


def test_a_text_value_without_a_unit_is_kept() -> None:
    data = {"system": {"firmwareVersion": "2.4.1"}}
    assert _sensor("Powerbaas Firmware Version", data).native_value == "2.4.1"


def test_missing_firmware_version_is_none() -> None:
    assert _sensor("Powerbaas Firmware Version", {"system": {}}).native_value is None


def test_a_text_value_for_a_sensor_with_a_unit_is_none() -> None:
    data = {"dynamicPrices": {"usage": "n/a"}}
    assert _sensor("Dynamic Tariff - Usage", data).native_value is None


def test_total_increasing_keeps_the_last_value_on_zero() -> None:
    sensor = _sensor("Solar Total Production", {"solarReading": {"total": 4321500}})
    assert sensor.native_value == 4321.5
    sensor.coordinator.data = {"solarReading": {"total": 0}}
    assert sensor.native_value == 4321.5
