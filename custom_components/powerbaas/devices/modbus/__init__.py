"""Powerbaas Modbus device support for the Powerbaas integration.

The stick reads an (older) inverter or a battery over RS485 Modbus. Its
role (solar or battery) decides which endpoint holds the reading.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any, Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from ...const import DOMAIN, OFFLINE_AFTER_CONSECUTIVE_FAILURES
from .client import ModbusClient
from .const import (
    CONF_DETAILS_INTERVAL,
    CONF_DEVICE_URL,
    CONF_POWERED_BY_INVERTER,
    CONF_SCAN_INTERVAL,
    DEFAULT_DETAILS_INTERVAL,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL,
    FIRMWARE_CHECK_INTERVAL,
    INFO_REFRESH_INTERVAL,
    ROLE_SOLAR,
    ROLES,
    request_timeout,
)
from .details import DetailField, discover

_LOGGER = logging.getLogger(__name__)


def _role_from(device: dict | None) -> str | None:
    role = (device or {}).get("role")
    return role if role in ROLES else None


class ModbusCoordinator(DataUpdateCoordinator):
    """Poll the role's reading every scan_interval, with the shared offline grace period.

    /api/device and /api/system are refreshed every INFO_REFRESH_INTERVAL and
    /api/firmware/check every FIRMWARE_CHECK_INTERVAL, inside the same poll:
    best-effort, their last values are carried forward when they fail, and
    only the reading counts toward the offline counter.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: ModbusClient,
        device_name: str,
        role: str,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_modbus",
            update_interval=timedelta(
                seconds=entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self.config_entry = entry
        self.device_name = device_name
        self.device_url = client.base_url
        # Entities are built for this role; a change on the stick reloads the entry.
        self.role = role
        self.powered_by_inverter = bool(entry.data.get(CONF_POWERED_BY_INVERTER, False))
        self.device_online = True
        self._consecutive_failures = 0
        self._offline_issue_id = f"modbus_offline_{entry.entry_id}"
        self._info_fetched_at: float | None = None
        self._firmware_fetched_at: float | None = None
        self._reload_scheduled = False
        # The inverter profile the details sensors were built for.
        self._inverter: str | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        reading = await self.client.async_get_reading(self.role)
        if reading is None:
            self._register_failure()
            raise UpdateFailed(f"Powerbaas Modbus request failed for {self.device_name}")

        self._register_success()
        if self.role == ROLE_SOLAR:
            self._check_inverter_profile(reading.get("inverter"))
        previous = self.data or {}
        data = {
            "role": self.role,
            "reading": reading,
            "system": previous.get("system") or {},
            "firmware": previous.get("firmware") or {},
        }

        now = time.monotonic()
        if self._info_fetched_at is None or now - self._info_fetched_at >= INFO_REFRESH_INTERVAL:
            self._info_fetched_at = now
            device = await self.client.async_get_device()
            role = _role_from(device)
            if role is not None and role != self.role:
                self._schedule_reload(f"changed role from {self.role} to {role}")
            system = await self.client.async_get_system()
            if system is not None:
                data["system"] = system.get("system") or {}

        if (
            self._firmware_fetched_at is None
            or now - self._firmware_fetched_at >= FIRMWARE_CHECK_INTERVAL
        ):
            self._firmware_fetched_at = now
            firmware = await self.client.async_get_firmware_check()
            if firmware is not None:
                data["firmware"] = firmware

        return data

    def _check_inverter_profile(self, inverter: Any) -> None:
        """Reload when the stick switches inverter profile: other details fields."""
        if not inverter:
            return
        if self._inverter is None:
            self._inverter = inverter
        elif inverter != self._inverter:
            self._schedule_reload(f"switched inverter profile from {self._inverter} to {inverter}")

    def _schedule_reload(self, reason: str) -> None:
        if self._reload_scheduled:
            return
        self._reload_scheduled = True
        _LOGGER.info("Powerbaas Modbus %s %s, reloading", self.device_name, reason)
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    def _register_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures == OFFLINE_AFTER_CONSECUTIVE_FAILURES:
            self.device_online = False
            if self.powered_by_inverter:
                # Expected every night: the stick goes down with the inverter.
                _LOGGER.info(
                    "Powerbaas Modbus %s offline after %s consecutive failed fetches "
                    "(powered by the inverter, no repair issue)",
                    self.device_name,
                    self._consecutive_failures,
                )
            else:
                _LOGGER.warning(
                    "Powerbaas Modbus offline for %s after %s consecutive failed fetches",
                    self.device_name,
                    self._consecutive_failures,
                )
                issue_registry.async_create_issue(
                    self.hass,
                    DOMAIN,
                    self._offline_issue_id,
                    is_fixable=False,
                    severity=issue_registry.IssueSeverity.WARNING,
                    translation_key="modbus_offline",
                    translation_placeholders={"name": self.device_name},
                )
            # DataUpdateCoordinator only calls async_update_listeners() for
            # the *first* failed refresh after a success (see its
            # last_update_success/previous_update_success check) - every
            # failure after that is silently skipped. Without this, entities
            # never learn device_online flipped to False and stay "available".
            self.async_update_listeners()

    def _register_success(self) -> None:
        if self._consecutive_failures >= OFFLINE_AFTER_CONSECUTIVE_FAILURES:
            self.device_online = True
            issue_registry.async_delete_issue(self.hass, DOMAIN, self._offline_issue_id)
            self.async_update_listeners()
        self._consecutive_failures = 0


class ModbusDetailsCoordinator(DataUpdateCoordinator):
    """Poll /api/solar/details every details_interval (solar role only).

    Its sensors all start disabled, and a DataUpdateCoordinator only polls
    while it has listeners, so the stick isn't asked for details until at
    least one of them is enabled. The fields differ per inverter profile:
    a field that wasn't in the response before is handed to
    on_new_fields, which adds its sensor. Failures don't count toward the
    offline counter, that's up to the main coordinator's reading.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: ModbusClient,
        device_name: str,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_modbus_details",
            update_interval=timedelta(
                seconds=entry.data.get(CONF_DETAILS_INTERVAL, DEFAULT_DETAILS_INTERVAL)
            ),
        )
        self.client = client
        self.config_entry = entry
        self.device_name = device_name
        self.on_new_fields: Callable[[list[DetailField]], None] | None = None
        self.known_keys: set[str] = set()

    async def _async_update_data(self) -> dict[str, Any]:
        details = await self.client.async_get_solar_details()
        if details is None:
            raise UpdateFailed(f"Powerbaas Modbus details request failed for {self.device_name}")
        if self.on_new_fields is not None:
            new = [field for field in discover(details) if field.key not in self.known_keys]
            if new:
                self.known_keys.update(field.key for field in new)
                self.on_new_fields(new)
        return details


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    """Set up a Powerbaas Modbus device and return its runtime data."""
    device_url = entry.data.get(CONF_DEVICE_URL)
    if not device_url:
        raise ConfigEntryNotReady("No device URL configured for Powerbaas Modbus.")

    device_name = entry.title or DEFAULT_NAME
    scan_interval = entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    client = ModbusClient(hass, device_url, request_timeout(scan_interval))

    # Gate setup on the device being reachable right now, so an offline
    # device shows up as "Failed setup, will retry" on the Integrations page
    # (HA automatically retries with backoff) instead of silently succeeding.
    # /api/device doubles as the connection test and tells which entities to build.
    device = await client.async_get_device()
    if device is None:
        raise ConfigEntryNotReady(f"Device communication error occurred for {device_name}")

    coordinator = ModbusCoordinator(
        hass, entry, client, device_name, _role_from(device) or ROLE_SOLAR
    )
    await coordinator.async_config_entry_first_refresh()

    details_coordinator = None
    if coordinator.role == ROLE_SOLAR:
        # One read to learn which details fields this inverter profile has,
        # best-effort: when it fails the sensor platform retries it.
        details_coordinator = ModbusDetailsCoordinator(hass, entry, client, device_name)
        await details_coordinator.async_refresh()

    return {
        "coordinator": coordinator,
        "details_coordinator": details_coordinator,
        "name": device_name,
        "device_url": client.base_url,
    }


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear any open offline repair issue; platform unload is handled by the caller."""
    issue_registry.async_delete_issue(hass, DOMAIN, f"modbus_offline_{entry.entry_id}")
