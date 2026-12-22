"""Config flow steps for the Powerbaas Modbus device type.

Helpers live at module level (not as mixin methods) so nothing here can be
shadowed by, or shadow, another device type's method on the shared
ConfigFlow MRO.
"""
import logging
from urllib.parse import urlparse

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import NumberSelector, NumberSelectorConfig, NumberSelectorMode
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from ...const import (
    DOMAIN,
    CONF_DEVICE_TYPE,
    DEVICE_TYPE_MODBUS,
    config_entry_unique_id,
)
from .const import (
    CONF_DETAILS_INTERVAL,
    CONF_DEVICE_ID,
    CONF_DEVICE_URL,
    CONF_POWERED_BY_INVERTER,
    CONF_SCAN_INTERVAL,
    DEFAULT_DETAILS_INTERVAL,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL,
    MAX_DETAILS_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_DETAILS_INTERVAL,
    MIN_SCAN_INTERVAL,
    MODBUS_HOST_PREFIX,
    MODBUS_PRODUCT,
)

_LOGGER = logging.getLogger(__name__)



def _seconds_slider(minimum: int, maximum: int, step: int) -> vol.All:
    """A slider in seconds, showing its value.

    A plain vol.Range only renders as a slider when it spans fewer than 256
    steps (and then without its value), so both intervals use a selector.
    The selector returns a float: vol.Coerce(int) keeps the stored value an int.
    """
    return vol.All(
        NumberSelector(
            NumberSelectorConfig(
                min=minimum,
                max=maximum,
                step=step,
                mode=NumberSelectorMode.SLIDER,
                unit_of_measurement="s",
            )
        ),
        vol.Coerce(int),
    )


SCAN_INTERVAL_SCHEMA = _seconds_slider(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL, 1)
DETAILS_INTERVAL_SCHEMA = _seconds_slider(MIN_DETAILS_INTERVAL, MAX_DETAILS_INTERVAL, 5)

# Results of _async_check_modbus()
CHECK_OK = "ok"
CHECK_UNREACHABLE = "cannot_connect_modbus"
CHECK_NOT_MODBUS = "not_modbus"


def _normalize_url(url: str) -> str:
    return url.strip().rstrip("/") if url else url


def _short_hostname(hostname: str) -> str:
    return hostname.rstrip(".").split(".")[0].lower()


def _is_modbus_hostname(hostname: str | None) -> bool:
    return bool(hostname) and any(
        _short_hostname(hostname).startswith(prefix) for prefix in MODBUS_HOST_PREFIX
    )


def _device_id_from_url(url: str) -> str | None:
    """Stable id from a URL; include non-default ports so two proxies on the same host differ."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    if parsed.port and parsed.port not in (80, 443):
        return f"{host}:{parsed.port}"
    return host


def modbus_device_id(url: str, hostname: str | None = None) -> str | None:
    """Prefer a pb-modbus-* hostname (zeroconf); otherwise host[:port] from the URL."""
    if _is_modbus_hostname(hostname):
        return _short_hostname(hostname)
    return _device_id_from_url(url) if url else None


def _find_config_entry_for_device(hass, device_id: str | None, *, exclude_entry_id: str | None = None):
    """Return an existing entry that already manages this Powerbaas Modbus."""
    if not device_id:
        return None

    normalized = device_id.lower()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if exclude_entry_id and entry.entry_id == exclude_entry_id:
            continue
        if entry.data.get(CONF_DEVICE_TYPE) != DEVICE_TYPE_MODBUS:
            continue
        entry_device_id = entry.data.get(CONF_DEVICE_ID)
        if entry_device_id and entry_device_id.lower() == normalized:
            return entry
        unique_id = (entry.unique_id or "").lower()
        if unique_id in (normalized, config_entry_unique_id(DEVICE_TYPE_MODBUS, normalized)):
            return entry

    return None


async def _async_check_modbus(hass, url: str) -> str:
    """Check the URL answers /api/system as a Powerbaas Modbus stick.

    The product check keeps a P1, RGB or other Powerbaas device from being
    added as a Modbus by mistake.
    """
    try:
        session = async_get_clientsession(hass)
        async with session.get(
            f"{url}/api/system", timeout=aiohttp.ClientTimeout(total=5)
        ) as resp:
            if resp.status != 200:
                return CHECK_UNREACHABLE
            data = await resp.json(content_type=None)
    except aiohttp.ClientError as err:
        _LOGGER.warning("Powerbaas Modbus connection error: %s", err)
        return CHECK_UNREACHABLE
    except TimeoutError:
        _LOGGER.warning("Powerbaas Modbus connection timed out")
        return CHECK_UNREACHABLE
    except Exception as err:  # pragma: no cover
        _LOGGER.error("Unexpected Powerbaas Modbus test error: %s", err)
        return CHECK_UNREACHABLE

    system = data.get("system") if isinstance(data, dict) else None
    product = (system or {}).get("product") if isinstance(system, dict) else None
    if product != MODBUS_PRODUCT:
        return CHECK_NOT_MODBUS
    return CHECK_OK


def _device_config_schema(defaults: dict) -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_DEVICE_URL, default=defaults.get(CONF_DEVICE_URL, "")): str,
        vol.Required(
            CONF_SCAN_INTERVAL,
            default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        ): SCAN_INTERVAL_SCHEMA,
        vol.Required(
            CONF_DETAILS_INTERVAL,
            default=defaults.get(CONF_DETAILS_INTERVAL, DEFAULT_DETAILS_INTERVAL),
        ): DETAILS_INTERVAL_SCHEMA,
        vol.Required(
            CONF_POWERED_BY_INVERTER,
            default=defaults.get(CONF_POWERED_BY_INVERTER, False),
        ): bool,
    })


class ModbusFlowMixin:
    """Config flow steps for adding a Powerbaas Modbus."""

    async def _async_zeroconf_modbus(self, discovery_info: ZeroconfServiceInfo):
        """Handle Zeroconf discovery for pb-modbus-* sticks.

        Called by ``PowerbaasConfigFlow.async_step_zeroconf`` after it
        determines the discovered hostname belongs to a Powerbaas Modbus;
        not a direct HA entry point itself since only one class in the
        flow's MRO can own ``async_step_zeroconf``.
        """
        self.data = getattr(self, "data", {})
        hostname = discovery_info.hostname or discovery_info.name
        if not _is_modbus_hostname(hostname):
            return self.async_abort(reason="unsupported_device")

        short_hostname = _short_hostname(hostname)
        ip_address = str(discovery_info.host) if discovery_info.host else None
        device_url = f"http://{ip_address}" if ip_address else f"http://{hostname.rstrip('.')}"

        if _find_config_entry_for_device(self.hass, short_hostname):
            return self.async_abort(reason="already_configured")

        await self.async_set_unique_id(config_entry_unique_id(DEVICE_TYPE_MODBUS, short_hostname))
        self._abort_if_unique_id_configured(updates={CONF_DEVICE_URL: device_url})

        self.data[CONF_DEVICE_URL] = device_url
        self.data[CONF_DEVICE_ID] = short_hostname
        self.context["title_placeholders"] = {"name": f"Powerbaas Modbus ({short_hostname})"}

        return await self.async_step_modbus()

    async def async_step_modbus(self, user_input=None):
        """Handle the initial step for adding a Powerbaas Modbus."""
        self.data = getattr(self, "data", {})
        self.data[CONF_DEVICE_TYPE] = DEVICE_TYPE_MODBUS

        if user_input is not None:
            self.data.update(user_input)
            return await self.async_step_modbus_device_config()

        schema = vol.Schema({
            vol.Required("name", default=self.data.get("name", DEFAULT_NAME)): str,
        })
        return self.async_show_form(step_id="modbus", data_schema=schema, errors={})

    async def async_step_modbus_device_config(self, user_input=None):
        """Handle Powerbaas Modbus connection configuration."""
        errors = {}
        defaults = {
            CONF_DEVICE_URL: _normalize_url(self.data.get(CONF_DEVICE_URL, "")),
            CONF_SCAN_INTERVAL: self.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            CONF_DETAILS_INTERVAL: self.data.get(CONF_DETAILS_INTERVAL, DEFAULT_DETAILS_INTERVAL),
            CONF_POWERED_BY_INVERTER: self.data.get(CONF_POWERED_BY_INVERTER, False),
        }

        if user_input is not None:
            device_url = _normalize_url(user_input.get(CONF_DEVICE_URL, ""))
            defaults = {**user_input, CONF_DEVICE_URL: device_url}

            if not device_url.startswith(("http://", "https://")):
                errors[CONF_DEVICE_URL] = "invalid_url"
            elif (check := await _async_check_modbus(self.hass, device_url)) != CHECK_OK:
                errors[CONF_DEVICE_URL] = check
            else:
                device_id = modbus_device_id(device_url, self.data.get(CONF_DEVICE_ID))
                if not device_id:
                    errors[CONF_DEVICE_URL] = "cannot_identify"
                else:
                    if _find_config_entry_for_device(self.hass, device_id):
                        return self.async_abort(reason="already_configured")

                    if self.unique_id is None:
                        await self.async_set_unique_id(
                            config_entry_unique_id(DEVICE_TYPE_MODBUS, device_id)
                        )
                    self._abort_if_unique_id_configured()

                    self.data.update({
                        CONF_DEVICE_URL: device_url,
                        CONF_DEVICE_ID: device_id,
                        CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                        CONF_DETAILS_INTERVAL: user_input[CONF_DETAILS_INTERVAL],
                        CONF_POWERED_BY_INVERTER: user_input[CONF_POWERED_BY_INVERTER],
                    })
                    return self.async_create_entry(
                        title=self.data.get("name", DEFAULT_NAME),
                        data=self.data,
                    )

        return self.async_show_form(
            step_id="modbus_device_config",
            data_schema=_device_config_schema(defaults),
            errors=errors,
            description_placeholders={"example_url": "http://pb-modbus-xxxx.local"},
        )


class ModbusOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for Powerbaas Modbus.

    The entry-point method must be named ``async_step_init`` (Home Assistant
    calls it by that fixed name), but the step_id used for the form is
    namespaced as "modbus_device_config" so it doesn't collide with other
    Powerbaas device types sharing this domain's options flow.
    """

    def __init__(self, config_entry):
        super().__init__()
        self._config_entry = config_entry

    async def async_step_modbus_init(self, user_input=None):
        """Mandatory HA entry point; has no form of its own."""
        return await self.async_step_modbus_device_config(user_input)

    async_step_init = async_step_modbus_init

    async def async_step_modbus_device_config(self, user_input=None):
        """Update the Powerbaas Modbus URL, poll intervals and power source."""
        errors = {}
        data = self._config_entry.data
        defaults = {
            CONF_DEVICE_URL: _normalize_url(data.get(CONF_DEVICE_URL, "")),
            CONF_SCAN_INTERVAL: data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            CONF_DETAILS_INTERVAL: data.get(CONF_DETAILS_INTERVAL, DEFAULT_DETAILS_INTERVAL),
            CONF_POWERED_BY_INVERTER: data.get(CONF_POWERED_BY_INVERTER, False),
        }

        if user_input is not None:
            device_url = _normalize_url(user_input.get(CONF_DEVICE_URL, ""))
            defaults = {**user_input, CONF_DEVICE_URL: device_url}

            if not device_url.startswith(("http://", "https://")):
                errors[CONF_DEVICE_URL] = "invalid_url"
            elif (check := await _async_check_modbus(self.hass, device_url)) != CHECK_OK:
                errors[CONF_DEVICE_URL] = check
            else:
                device_id = modbus_device_id(device_url, data.get(CONF_DEVICE_ID))
                if _find_config_entry_for_device(
                    self.hass, device_id, exclude_entry_id=self._config_entry.entry_id
                ):
                    errors[CONF_DEVICE_URL] = "device_in_use"
                else:
                    new_data = dict(data)
                    new_data.update({
                        CONF_DEVICE_URL: device_url,
                        CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                        CONF_DETAILS_INTERVAL: user_input[CONF_DETAILS_INTERVAL],
                        CONF_POWERED_BY_INVERTER: user_input[CONF_POWERED_BY_INVERTER],
                    })
                    if device_id:
                        new_data[CONF_DEVICE_ID] = device_id
                    self.hass.config_entries.async_update_entry(
                        self._config_entry,
                        data=new_data,
                        unique_id=(
                            config_entry_unique_id(DEVICE_TYPE_MODBUS, device_id)
                            if device_id
                            else self._config_entry.unique_id
                        ),
                    )
                    await self.hass.config_entries.async_reload(self._config_entry.entry_id)
                    return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="modbus_device_config",
            data_schema=_device_config_schema(defaults),
            errors=errors,
            description_placeholders={"example_url": "http://pb-modbus-xxxx.local"},
        )
