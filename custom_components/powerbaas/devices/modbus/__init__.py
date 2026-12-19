"""Powerbaas Modbus device support for the Powerbaas integration.

The stick reads an (older) inverter or a battery over RS485 Modbus. Its
role (solar or battery) decides which endpoint holds the reading.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from ...const import DOMAIN, OFFLINE_AFTER_CONSECUTIVE_FAILURES
from .client import ModbusClient
from .const import (
    CONF_DEVICE_URL,
    CONF_POWERED_BY_INVERTER,
    CONF_SCAN_INTERVAL,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL,
    FIRMWARE_CHECK_INTERVAL,
    INFO_REFRESH_INTERVAL,
    ROLE_SOLAR,
    ROLES,
    request_timeout,
)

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

    async def _async_update_data(self) -> dict[str, Any]:
        reading = await self.client.async_get_reading(self.role)
        if reading is None:
            self._register_failure()
            raise UpdateFailed(f"Powerbaas Modbus request failed for {self.device_name}")

        self._register_success()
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
                self._schedule_reload(role)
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

    def _schedule_reload(self, role: str) -> None:
        if self._reload_scheduled:
            return
        self._reload_scheduled = True
        _LOGGER.info(
            "Powerbaas Modbus %s changed role from %s to %s, reloading",
            self.device_name,
            self.role,
            role,
        )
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

    return {
        "coordinator": coordinator,
        "name": device_name,
        "device_url": client.base_url,
    }


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear any open offline repair issue; platform unload is handled by the caller."""
    issue_registry.async_delete_issue(hass, DOMAIN, f"modbus_offline_{entry.entry_id}")
