"""Sensor entities for the Powerbaas Modbus."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import RestoreSensor, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from ...const import DOMAIN
from .const import (
    BATTERY_SENSORS,
    DEFAULT_NAME,
    DIAGNOSTIC_SENSORS,
    DISABLED_BY_DEFAULT,
    ROLE_BATTERY,
    SOLAR_SENSORS,
)

_LOGGER = logging.getLogger(__name__)


def _device_info(coordinator, entry: ConfigEntry) -> DeviceInfo:
    data = coordinator.data or {}
    system = data.get("system") or {}
    reading = data.get("reading") or {}
    # /api/solar names the inverter profile, /api/battery the battery device.
    model = reading.get("device") if coordinator.role == ROLE_BATTERY else reading.get("inverter")
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=coordinator.device_name,
        manufacturer="Powerbaas",
        model=model or DEFAULT_NAME,
        sw_version=str(system.get("firmwareVersion", "Unknown")),
        configuration_url=coordinator.device_url,
    )


def _read_path(data: Any, path: list[str]):
    for key in path:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def _parse_local_timestamp(value) -> datetime | None:
    """Parse the stick's local "YYYY-MM-DD HH:MM:SS" into an aware datetime."""
    if not value:
        return None
    try:
        parsed = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        _LOGGER.debug("Unparseable Powerbaas Modbus timestamp: %r", value)
        return None
    return dt_util.as_local(parsed)


def solar_value(field: str, reading: dict) -> Any:
    """Fresh value of a /api/solar field, or None when the reading has none.

    While the inverter is offline (e.g. at night, with the stick powered
    separately) power is 0 W. The firmware keeps reporting the last
    today/total it read, so those stay valid - except before it has read the
    inverter at all since it booted: then it reports total 0 (and today 0).
    A total_increasing energy sensor dropping to 0 reads as a meter reset to
    Home Assistant, and once the inverter is back the Energy dashboard would
    book the whole lifetime total as today's production. So with a total of
    0 neither today nor total has a fresh value (ModbusEnergySensor keeps or
    restores its last one). Both are rounded to Wh: the firmware's float32
    values carry noise like 24223.30078125.
    """
    value = reading.get(field)
    if field == "current":
        return value if reading.get("online") is not False else 0
    if field in ("today", "total"):
        total = reading.get("total")
        if not isinstance(value, (int, float)) or not isinstance(total, (int, float)) or total <= 0:
            return None
        return round(value, 3)
    return value


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    role_sensors = BATTERY_SENSORS if coordinator.role == ROLE_BATTERY else SOLAR_SENSORS
    entities: list[SensorEntity] = [ModbusStatusSensor(coordinator, entry)]
    for name, path, unit, device_class, state_class, multiplier, entity_category, icon, unique_suffix in (
        role_sensors + DIAGNOSTIC_SENSORS
    ):
        sensor_class = ModbusEnergySensor if device_class == "energy" else ModbusFieldSensor
        entities.append(
            sensor_class(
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
        )
    async_add_entities(entities)


class ModbusStatusSensor(CoordinatorEntity, SensorEntity):
    """High-level online/offline status of the stick, based on consecutive fetch failures."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = "Status"
    _attr_icon = "mdi:list-status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_status"
        self._attr_device_info = _device_info(coordinator, entry)

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self):
        return "Online" if self.coordinator.device_online else "Offline"


class ModbusFieldSensor(CoordinatorEntity, SensorEntity):
    """Generic sensor for a single field from coordinator data."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator,
        entry: ConfigEntry,
        *,
        name: str,
        path: list[str],
        unit: str | None,
        device_class: str | None,
        state_class: str | None,
        multiplier: float,
        entity_category: EntityCategory | None,
        icon: str | None,
        unique_suffix: str,
    ) -> None:
        super().__init__(coordinator)
        self._path = path
        self._multiplier = multiplier
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_{unique_suffix}"
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_entity_category = entity_category
        self._attr_icon = icon
        self._attr_entity_registry_enabled_default = unique_suffix not in DISABLED_BY_DEFAULT
        self._attr_device_info = _device_info(coordinator, entry)

    def _value(self):
        data = self.coordinator.data or {}
        if self._path[0] == "reading" and self.coordinator.role != ROLE_BATTERY:
            value = solar_value(self._path[1], data.get("reading") or {})
        else:
            value = _read_path(data, self._path)
        if self._attr_device_class == "timestamp":
            return _parse_local_timestamp(value)
        if isinstance(value, (int, float)) and self._multiplier not in (None, 1):
            return value / self._multiplier
        return value

    @property
    def available(self) -> bool:
        if not self.coordinator.device_online:
            return False
        return self._value() is not None

    @property
    def native_value(self):
        return self._value()


class ModbusEnergySensor(ModbusFieldSensor, RestoreSensor):
    """Energy Today / Energy Total: keeps its last value while the inverter is offline.

    At night (stick powered separately) the inverter reports no production
    totals, but the day's and lifetime production haven't gone anywhere, so
    the sensor keeps showing the last valid value rather than going
    unavailable. The value is also restored after a Home Assistant restart,
    so a restart at night doesn't leave it unavailable until sunrise. Only
    the stick itself being unreachable (device_online) makes it unavailable.
    """

    _last_valid: float | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._last_valid is not None:
            return
        last = await self.async_get_last_sensor_data()
        if last is None or last.native_value is None:
            return
        try:
            self._last_valid = float(last.native_value)
        except (TypeError, ValueError):
            return

    def _value(self):
        value = super()._value()
        if value is not None:
            self._last_valid = value
            return value
        return self._last_valid
