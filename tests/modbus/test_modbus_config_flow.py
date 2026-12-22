"""Tests for the Powerbaas Modbus config/options flow validation logic."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.powerbaas.const import CONF_DEVICE_TYPE, DEVICE_TYPE_MODBUS
from custom_components.powerbaas.devices.modbus import config_flow as modbus_flow
from custom_components.powerbaas.devices.modbus.config_flow import (
    CHECK_NOT_MODBUS,
    CHECK_OK,
    CHECK_UNREACHABLE,
    ModbusFlowMixin,
    ModbusOptionsFlow,
    modbus_device_id,
)
from custom_components.powerbaas.devices.modbus.const import (
    CONF_DETAILS_INTERVAL,
    CONF_DEVICE_URL,
    CONF_POWERED_BY_INVERTER,
    CONF_SCAN_INTERVAL,
)

USER_INPUT = {
    CONF_DEVICE_URL: "http://192.168.30.50/",
    CONF_SCAN_INTERVAL: 3,
    CONF_DETAILS_INTERVAL: 45,
    CONF_POWERED_BY_INVERTER: True,
}


class _FakeFlow(ModbusFlowMixin):
    """Minimal harness exposing only what the Modbus config steps touch."""

    def __init__(self, entries=()) -> None:
        self.data: dict = {}
        self.unique_id = None
        self.context: dict = {}
        self.created: dict | None = None
        self.shown: dict | None = None
        self.aborted: str | None = None
        self.hass = SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda _domain: list(entries)))

    async def async_set_unique_id(self, unique_id):
        self.unique_id = unique_id

    def async_create_entry(self, *, title: str, data: dict):
        self.created = {"title": title, "data": data}
        return self.created

    def async_show_form(self, *, step_id: str, data_schema, errors: dict, description_placeholders=None):
        self.shown = {"step_id": step_id, "errors": errors}
        return self.shown

    def async_abort(self, *, reason: str):
        self.aborted = reason
        return {"reason": reason}

    def _abort_if_unique_id_configured(self, updates=None, **_kwargs):
        return None


def _patch_check(monkeypatch, result: str) -> None:
    monkeypatch.setattr(modbus_flow, "_async_check_modbus", AsyncMock(return_value=result))


async def test_name_step_continues_to_device_config() -> None:
    flow = _FakeFlow()

    await flow.async_step_modbus({"name": "Omvormer"})

    assert flow.data[CONF_DEVICE_TYPE] == DEVICE_TYPE_MODBUS
    assert flow.shown["step_id"] == "modbus_device_config"


async def test_device_config_creates_entry_with_options(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_check(monkeypatch, CHECK_OK)
    flow = _FakeFlow()
    flow.data = {"name": "Omvormer"}

    await flow.async_step_modbus_device_config(dict(USER_INPUT))

    data = flow.created["data"]
    assert flow.created["title"] == "Omvormer"
    assert data[CONF_DEVICE_URL] == "http://192.168.30.50"
    assert data[CONF_SCAN_INTERVAL] == 3
    assert data[CONF_DETAILS_INTERVAL] == 45
    assert data[CONF_POWERED_BY_INVERTER] is True
    assert data["device_id"] == "192.168.30.50"
    assert flow.unique_id == "modbus:192.168.30.50"


@pytest.mark.parametrize("check", [CHECK_UNREACHABLE, CHECK_NOT_MODBUS])
async def test_device_config_shows_check_error(monkeypatch: pytest.MonkeyPatch, check: str) -> None:
    _patch_check(monkeypatch, check)
    flow = _FakeFlow()

    await flow.async_step_modbus_device_config(dict(USER_INPUT))

    assert flow.created is None
    assert flow.shown["errors"] == {CONF_DEVICE_URL: check}


async def test_device_config_rejects_non_http_url() -> None:
    flow = _FakeFlow()

    await flow.async_step_modbus_device_config({**USER_INPUT, CONF_DEVICE_URL: "192.168.30.50"})

    assert flow.shown["errors"] == {CONF_DEVICE_URL: "invalid_url"}


async def test_device_config_aborts_when_already_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_check(monkeypatch, CHECK_OK)
    existing = SimpleNamespace(
        entry_id="other", unique_id="modbus:192.168.30.50",
        data={CONF_DEVICE_TYPE: DEVICE_TYPE_MODBUS, "device_id": "192.168.30.50"},
    )
    flow = _FakeFlow(entries=[existing])

    await flow.async_step_modbus_device_config(dict(USER_INPUT))

    assert flow.aborted == "already_configured"


async def test_zeroconf_uses_hostname_as_device_id() -> None:
    flow = _FakeFlow()
    info = SimpleNamespace(hostname="pb-modbus-ab12.local.", name="pb-modbus-ab12", host="192.168.30.50")

    await flow._async_zeroconf_modbus(info)

    assert flow.data[CONF_DEVICE_URL] == "http://192.168.30.50"
    assert flow.data["device_id"] == "pb-modbus-ab12"
    assert flow.unique_id == "modbus:pb-modbus-ab12"


def test_device_id_keeps_non_default_port() -> None:
    assert modbus_device_id("http://host.docker.internal:18084") == "host.docker.internal:18084"
    assert modbus_device_id("http://192.168.30.50", "pb-modbus-ab12") == "pb-modbus-ab12"


async def test_check_rejects_other_powerbaas_device(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Resp:
        status = 200

        async def json(self, content_type=None):  # noqa: ANN001
            return {"system": {"firmwareVersion": 1, "mode": "Standalone"}}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    session = SimpleNamespace(get=lambda url, timeout=None: _Resp())
    monkeypatch.setattr(modbus_flow, "async_get_clientsession", lambda _hass: session)

    assert await modbus_flow._async_check_modbus(None, "http://pb-rgb-1.local") == CHECK_NOT_MODBUS


async def test_options_flow_updates_entry_and_reloads(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_check(monkeypatch, CHECK_OK)
    entry = SimpleNamespace(
        entry_id="modbus_entry",
        unique_id="modbus:192.168.30.50",
        data={
            CONF_DEVICE_TYPE: DEVICE_TYPE_MODBUS,
            CONF_DEVICE_URL: "http://192.168.30.50",
            "device_id": "192.168.30.50",
            CONF_SCAN_INTERVAL: 10,
            CONF_POWERED_BY_INVERTER: False,
        },
    )
    flow = ModbusOptionsFlow(entry)
    update_entry = MagicMock()
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda _domain: [entry],
            async_update_entry=update_entry,
            async_reload=AsyncMock(),
        )
    )
    flow.async_create_entry = lambda *, title, data: {"type": "create_entry"}

    result = await flow.async_step_init(dict(USER_INPUT))

    assert result == {"type": "create_entry"}
    new_data = update_entry.call_args.kwargs["data"]
    assert new_data[CONF_SCAN_INTERVAL] == 3
    assert new_data[CONF_DETAILS_INTERVAL] == 45
    assert new_data[CONF_POWERED_BY_INVERTER] is True
    flow.hass.config_entries.async_reload.assert_awaited_once_with("modbus_entry")


@pytest.mark.parametrize(("value", "valid"), [(9, False), (10, True), (30, True), (300, True), (301, False)])
def test_details_interval_range(value: int, valid: bool) -> None:
    schema = modbus_flow._device_config_schema({})
    data = {**USER_INPUT, CONF_DETAILS_INTERVAL: value}
    if valid:
        assert schema(data)[CONF_DETAILS_INTERVAL] == value
    else:
        with pytest.raises(Exception):
            schema(data)


def test_details_interval_defaults_to_30_seconds() -> None:
    data = {k: v for k, v in USER_INPUT.items() if k != CONF_DETAILS_INTERVAL}
    assert modbus_flow._device_config_schema({})(data)[CONF_DETAILS_INTERVAL] == 30
