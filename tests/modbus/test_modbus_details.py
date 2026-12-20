"""Powerbaas Modbus /api/solar/details: fields derived from the response, and their sensors."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.helpers.entity import EntityCategory

from custom_components.powerbaas.devices.modbus import details as details_mod
from custom_components.powerbaas.devices.modbus.details import discover, flatten
from custom_components.powerbaas.devices.modbus.sensor import ModbusDetailSensor, async_setup_entry

# /api/solar/details from a real Solax X1 (stick 192.168.30.50), producing.
SOLAX = {
    "inverter": "solax_x1_aa55", "supported": True, "online": True, "valid": True,
    "info": {"model": "", "manufacturer": "solax", "serial": "XBE362FB088100", "firmware": "V1.00",
             "ratedPower": "", "ratedBusVoltage": "3600", "phases": 1},
    "mode": 2, "modeText": "Normal", "temperature": 25, "today": 1.2, "total": 24224.5, "runtimeHours": 29311,
    "pv": [{"voltage": 79.9, "current": 0.3, "power": 24}, {"voltage": 80.9, "current": 0.1, "power": 8}],
    "ac": {"power": 24, "voltage": 228.1, "current": 0.6, "frequency": 50.01},
    "faultValues": {"gridVoltage": 0, "gridFrequency": 0, "dcInjectionMa": 0, "temperature": 0,
                    "pv1Voltage": 0, "pv2Voltage": 0, "gfcMa": 0},
    "errorBits": "0x00000000", "errors": [], "reportBytes": 50,
}
# A profile without details (SAJ Zonneplan): online is always false there.
SAJ = {"inverter": "saj_zonneplan", "supported": False, "online": False, "valid": False, "info": None}
SOLAR_ONLINE = {"current": 24, "today": 1.2, "total": 24224.5, "status": "Normal", "inverter": "solax_x1_aa55", "online": True}


def _fields(details=SOLAX) -> dict:
    return {field.key: field for field in discover(details)}


def test_solax_fields() -> None:
    fields = _fields()
    assert set(fields) == {
        "info_manufacturer", "info_serial", "info_firmware", "info_rated_bus_voltage", "info_phases",
        "mode", "mode_text", "temperature", "runtime_hours",
        "pv_1_voltage", "pv_1_current", "pv_1_power", "pv_2_voltage", "pv_2_current", "pv_2_power",
        "ac_voltage", "ac_current", "ac_frequency",
        "fault_values_grid_voltage", "fault_values_grid_frequency", "fault_values_dc_injection_ma",
        "fault_values_temperature", "fault_values_pv_1_voltage", "fault_values_pv_2_voltage",
        "fault_values_gfc_ma", "error_bits", "errors",
    }


def test_meta_keys_duplicates_and_empty_values_are_skipped() -> None:
    fields = _fields()
    for key in ("inverter", "supported", "online", "valid", "report_bytes", "today", "total", "ac_power",
                "info_model", "info_rated_power"):
        assert key not in fields


@pytest.mark.parametrize(
    ("key", "name", "unit", "device_class", "state_class"),
    [
        ("pv_1_voltage", "PV 1 Voltage", "V", "voltage", "measurement"),
        ("pv_2_current", "PV 2 Current", "A", "current", "measurement"),
        ("pv_1_power", "PV 1 Power", "W", "power", "measurement"),
        ("ac_frequency", "AC Frequency", "Hz", "frequency", "measurement"),
        ("temperature", "Temperature", "°C", "temperature", "measurement"),
        ("runtime_hours", "Runtime", "h", "duration", "total_increasing"),
        ("fault_values_dc_injection_ma", "Fault DC Injection", "mA", "current", None),
        ("fault_values_pv_1_voltage", "Fault PV 1 Voltage", "V", "voltage", None),
        ("info_serial", "Inverter Serial", None, None, None),
        ("mode", "Mode", None, None, None),
        ("mode_text", "Mode Text", None, None, None),
    ],
)
def test_names_and_units(key, name, unit, device_class, state_class) -> None:
    field = _fields()[key]
    assert (field.name, field.unit, field.device_class, field.state_class) == (name, unit, device_class, state_class)


def test_info_faults_and_errors_are_diagnostic() -> None:
    fields = _fields()
    for key, field in fields.items():
        diagnostic = key.startswith(("info_", "fault_values_")) or key in ("error_bits", "errors")
        assert (field.entity_category == EntityCategory.DIAGNOSTIC) is diagnostic, key


def test_profile_without_details_has_no_fields() -> None:
    assert discover(SAJ) == []
    assert discover(None) == []
    assert discover({"inverter": "x"}) == []


def test_other_inverter_layout_gets_its_own_fields() -> None:
    """Fields come from whatever the profile reports, e.g. one entry per microinverter."""
    fields = _fields({
        "inverter": "enphase", "supported": True, "valid": True,
        "microinverters": [{"serial": "1221", "power": 210, "voltage": 231.2}, {"serial": "1222", "power": 0}],
        "lifetimeKwh": 512.3,
    })
    assert fields["microinverters_1_power"].name == "Microinverters 1 Power"
    assert fields["microinverters_1_power"].unit == "W"
    assert fields["microinverters_2_serial"].kind == details_mod.KIND_TEXT
    assert fields["lifetime_kwh"].name == "Lifetime"
    assert fields["lifetime_kwh"].unit == "kWh"


def test_power_and_energy_icons_follow_the_convention() -> None:
    """mdi:flash for W, mdi:lightning-bolt for kWh (see CLAUDE.md)."""
    for unit, _device_class, _state_class, icon in details_mod._MEASUREMENTS.values():
        if unit == "W":
            assert icon == "mdi:flash"
        elif unit == "kWh":
            assert icon == "mdi:lightning-bolt"
        else:
            assert icon not in ("mdi:flash", "mdi:lightning-bolt")


def test_flatten_numbers_array_entries_from_one() -> None:
    assert ("pv", 1, "power") in flatten(SOLAX)
    assert ("pv", 2, "power") not in flatten(SOLAX)


# --- sensors -----------------------------------------------------------------


def _detail_sensor(key: str, details=SOLAX, reading=SOLAR_ONLINE, *, online=True, success=True) -> ModbusDetailSensor:
    field = _fields()[key]
    main = SimpleNamespace(
        data={"reading": reading, "system": {}}, role="solar", device_online=online,
        device_name="Powerbaas Modbus", device_url="http://192.168.30.50",
    )
    details_coordinator = SimpleNamespace(data=details, last_update_success=success)
    entry = MagicMock()
    entry.entry_id = "modbus_entry"
    return ModbusDetailSensor(details_coordinator, main, entry, field)


def test_detail_sensor_values() -> None:
    assert _detail_sensor("pv_1_voltage").native_value == 79.9
    assert _detail_sensor("pv_2_power").native_value == 8
    assert _detail_sensor("info_serial").native_value == "XBE362FB088100"
    assert _detail_sensor("info_rated_bus_voltage").native_value == "3600"
    assert _detail_sensor("pv_1_voltage").unique_id == "modbus_entry_details_pv_1_voltage"


def test_every_detail_sensor_starts_disabled_and_is_not_polled() -> None:
    for key in _fields():
        sensor = _detail_sensor(key)
        assert sensor.entity_registry_enabled_default is False, key
        assert sensor.should_poll is False, key


def test_errors_sensor_counts_items() -> None:
    sensor = _detail_sensor("errors", {**SOLAX, "errors": ["grid_lost", "pv_overvoltage"]})
    assert sensor.native_value == 2
    assert sensor.extra_state_attributes == {"items": ["grid_lost", "pv_overvoltage"]}
    assert _detail_sensor("errors").native_value == 0


@pytest.mark.parametrize(
    ("details", "reading"),
    [
        (SOLAX, {**SOLAR_ONLINE, "online": False}),
        ({**SOLAX, "valid": False}, SOLAR_ONLINE),
    ],
)
def test_power_and_current_are_zero_while_inverter_off(details, reading) -> None:
    assert _detail_sensor("pv_1_power", details, reading).native_value == 0
    assert _detail_sensor("ac_current", details, reading).native_value == 0
    # Not a W/A measurement: shows what the stick reports.
    assert _detail_sensor("pv_1_voltage", details, reading).native_value == 79.9


def test_details_online_flag_is_ignored() -> None:
    """Some profiles always report online false; /api/solar decides."""
    assert _detail_sensor("pv_1_power", {**SOLAX, "online": False}).native_value == 24


def test_detail_sensor_unavailable_when_stick_offline_or_read_failed() -> None:
    assert _detail_sensor("pv_1_voltage", online=False).available is False
    assert _detail_sensor("pv_1_voltage", success=False).available is False
    assert _detail_sensor("pv_1_voltage").available is True


def test_detail_sensor_unavailable_when_field_disappears() -> None:
    details = copy.deepcopy(SOLAX)
    details["pv"].pop()
    assert _detail_sensor("pv_2_voltage", details).available is False
    assert _detail_sensor("mode", {**SOLAX, "mode": None}).available is False


# --- platform setup ----------------------------------------------------------


class _Details:
    """Just enough of ModbusDetailsCoordinator for the sensor platform."""

    def __init__(self, data) -> None:
        self.data = data
        self.last_update_success = data is not None
        self.known_keys: set[str] = set()
        self.on_new_fields = None
        self.listeners: list = []

    def async_add_listener(self, listener):
        self.listeners.append(listener)

        def remove() -> None:
            self.listeners.remove(listener)  # raises when removed twice, like Home Assistant

        return remove


async def _setup_platform(details):
    main = SimpleNamespace(
        data={"reading": SOLAR_ONLINE, "system": {}}, role="solar", device_online=True,
        device_name="Powerbaas Modbus", device_url="http://192.168.30.50",
    )
    entry = MagicMock()
    entry.entry_id = "modbus_entry"
    unloads: list = []
    entry.async_on_unload = unloads.append
    hass = SimpleNamespace(
        data={"powerbaas": {"modbus_entry": {"coordinator": main, "details_coordinator": details}}}
    )
    added: list = []
    await async_setup_entry(hass, entry, lambda entities: added.extend(entities))
    return added, unloads


def _detail_ids(added) -> set[str]:
    return {e.unique_id for e in added if isinstance(e, ModbusDetailSensor)}


async def test_platform_adds_a_sensor_per_details_field() -> None:
    details = _Details(SOLAX)
    added, _ = await _setup_platform(details)

    assert _detail_ids(added) == {f"modbus_entry_details_{key}" for key in _fields()}
    assert details.listeners == []  # all disabled: nothing makes it poll


async def test_platform_adds_no_details_for_unsupported_profile_or_battery() -> None:
    added, _ = await _setup_platform(_Details(SAJ))
    assert _detail_ids(added) == set()
    added, _ = await _setup_platform(None)
    assert _detail_ids(added) == set()


async def test_new_field_later_gets_its_sensor() -> None:
    details = _Details(SOLAX)
    added, _ = await _setup_platform(details)
    third = copy.deepcopy(SOLAX)
    third["pv"].append({"voltage": 81.0, "current": 0.2, "power": 16})

    new = [field for field in discover(third) if field.key not in details.known_keys]
    details.on_new_fields(new)

    assert {"modbus_entry_details_pv_3_power", "modbus_entry_details_pv_3_voltage"} <= _detail_ids(added)


async def test_failed_setup_read_keeps_polling_until_first_read() -> None:
    details = _Details(None)
    added, unloads = await _setup_platform(details)
    assert _detail_ids(added) == set()
    assert len(details.listeners) == 1

    details.data = SOLAX
    details.on_new_fields(discover(SOLAX))
    details.listeners[0]()

    assert details.listeners == []
    assert f"modbus_entry_details_pv_1_power" in _detail_ids(added)
    for unload in unloads:
        unload()  # already removed: must not raise
