"""Client for the Powerbaas Modbus firmware HTTP API (GET endpoints only).

/api/reboot, /api/factoryreset and /api/firmware/update are GET requests
too, but they are actions - never call them from here.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import MAX_TIMEOUT, ROLE_BATTERY

_LOGGER = logging.getLogger(__name__)

API_SOLAR = "/api/solar"
API_SOLAR_DETAILS = "/api/solar/details"
API_BATTERY = "/api/battery"
API_DEVICE = "/api/device"
API_SYSTEM = "/api/system"
API_FIRMWARE_CHECK = "/api/firmware/check"


class ModbusClient:
    """Helper class to read the Powerbaas Modbus HTTP API."""

    def __init__(self, hass: HomeAssistant, base_url: str, timeout: float = MAX_TIMEOUT) -> None:
        self.hass = hass
        self.base_url = base_url.rstrip("/")
        self._session = async_get_clientsession(hass)
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        # The firmware check makes the stick query the release server, and
        # the details are polled on their own (slower) interval, so both get
        # the longest timeout regardless of scan_interval.
        self._slow_timeout = aiohttp.ClientTimeout(total=MAX_TIMEOUT)

    async def _async_get(self, path: str, timeout: aiohttp.ClientTimeout) -> Optional[Dict[str, Any]]:
        url = f"{self.base_url}{path}"
        try:
            async with self._session.get(url, timeout=timeout) as response:
                if response.status == 200:
                    data = await response.json(content_type=None)
                    _LOGGER.debug("Powerbaas Modbus %s: %s", path, data)
                    if isinstance(data, dict):
                        return data
                    _LOGGER.warning("Powerbaas Modbus %s returned unexpected data: %r", path, data)
                    return None
                _LOGGER.warning("Powerbaas Modbus %s request failed with %s", path, response.status)
        except aiohttp.ClientError as err:
            _LOGGER.warning("Powerbaas Modbus %s request error: %s", path, err)
        except TimeoutError:
            _LOGGER.warning("Powerbaas Modbus %s request timed out", path)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Unexpected Powerbaas Modbus %s error: %s", path, err)
        return None

    async def async_get_reading(self, role: str) -> Optional[Dict[str, Any]]:
        """Fetch the latest reading for the role: /api/solar or /api/battery."""
        path = API_BATTERY if role == ROLE_BATTERY else API_SOLAR
        return await self._async_get(path, self._timeout)

    async def async_get_solar_details(self) -> Optional[Dict[str, Any]]:
        """Fetch the inverter profile's extra data from /api/solar/details."""
        return await self._async_get(API_SOLAR_DETAILS, self._slow_timeout)

    async def async_get_device(self) -> Optional[Dict[str, Any]]:
        """Fetch the active device role from /api/device."""
        return await self._async_get(API_DEVICE, self._timeout)

    async def async_get_system(self) -> Optional[Dict[str, Any]]:
        """Fetch system information from /api/system."""
        return await self._async_get(API_SYSTEM, self._timeout)

    async def async_get_firmware_check(self) -> Optional[Dict[str, Any]]:
        """Fetch the latest firmware release info from /api/firmware/check."""
        return await self._async_get(API_FIRMWARE_CHECK, self._slow_timeout)

    async def async_test_connection(self) -> bool:
        """Check whether the Powerbaas Modbus is reachable."""
        return await self.async_get_device() is not None
