import logging

from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers import device_registry as dr

from .const import (
    DOMAIN,
    CONF_DEVICE_TYPE,
    CONFIG_ENTRY_VERSION,
    DEVICE_TYPE_P1_METER,
    DEVICE_TYPE_BOILER_CONTROLLER,
    DEVICE_TYPE_AIRCO_BRIDGE,
    DEVICE_TYPE_RGB,
    DEVICE_TYPE_MODBUS,
    DEVICE_TYPE_POWER_TEMP,
)
from .devices import p1_meter, boiler_controller, airco_bridge, rgb, modbus, power_temp

_LOGGER = logging.getLogger(__name__)

PLATFORMS_BY_DEVICE_TYPE = {
    DEVICE_TYPE_P1_METER: ["sensor"],
    DEVICE_TYPE_BOILER_CONTROLLER: ["sensor", "select", "number", "switch"],
    DEVICE_TYPE_AIRCO_BRIDGE: ["climate", "sensor", "select"],
    DEVICE_TYPE_RGB: ["light", "sensor", "select", "switch"],
    DEVICE_TYPE_MODBUS: ["sensor"],
    DEVICE_TYPE_POWER_TEMP: ["sensor", "number", "select", "switch"],
}

_SETUP_ENTRY = {
    DEVICE_TYPE_P1_METER: p1_meter.async_setup_entry,
    DEVICE_TYPE_BOILER_CONTROLLER: boiler_controller.async_setup_entry,
    DEVICE_TYPE_AIRCO_BRIDGE: airco_bridge.async_setup_entry,
    DEVICE_TYPE_RGB: rgb.async_setup_entry,
    DEVICE_TYPE_MODBUS: modbus.async_setup_entry,
    DEVICE_TYPE_POWER_TEMP: power_temp.async_setup_entry,
}
_UNLOAD_ENTRY = {
    DEVICE_TYPE_P1_METER: p1_meter.async_unload_entry,
    DEVICE_TYPE_BOILER_CONTROLLER: boiler_controller.async_unload_entry,
    DEVICE_TYPE_AIRCO_BRIDGE: airco_bridge.async_unload_entry,
    DEVICE_TYPE_RGB: rgb.async_unload_entry,
    DEVICE_TYPE_MODBUS: modbus.async_unload_entry,
    DEVICE_TYPE_POWER_TEMP: power_temp.async_unload_entry,
}


def _device_type(entry: ConfigEntry) -> str:
    # Entries created before the Boiler Controller was added have no
    # device_type stored yet - they are always P1 meters.
    return entry.data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_P1_METER)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate an old config entry to the current version."""
    if _device_type(entry) == DEVICE_TYPE_P1_METER and entry.version == 1:
        p1_meter.migrate_legacy_entities(hass, entry)
        hass.config_entries.async_update_entry(entry, version=CONFIG_ENTRY_VERSION)
        _LOGGER.info(
            "Powerbaas entry %s migrated to version %s",
            entry.entry_id,
            CONFIG_ENTRY_VERSION,
        )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    device_type = _device_type(entry)
    setup_entry = _SETUP_ENTRY.get(device_type)
    if setup_entry is None:
        _LOGGER.error("Unknown Powerbaas device type: %s", device_type)
        return False

    device_data = await setup_entry(hass, entry)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "device_type": device_type,
        **device_data,
    }

    await hass.config_entries.async_forward_entry_setups(
        entry, PLATFORMS_BY_DEVICE_TYPE[device_type]
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    device_type = _device_type(entry)
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry, PLATFORMS_BY_DEVICE_TYPE[device_type]
    )

    if unload_ok:
        unload_entry = _UNLOAD_ENTRY.get(device_type)
        if unload_entry is not None:
            await unload_entry(hass, entry)
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)

    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow deleting a device from the UI - only PowerTemp port sub-devices support it."""
    if _device_type(entry) != DEVICE_TYPE_POWER_TEMP:
        return False
    return await power_temp.async_remove_config_entry_device(hass, entry, device_entry)
