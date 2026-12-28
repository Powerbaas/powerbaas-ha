"""Runs the Load Balancing blueprint as a real automation."""
import asyncio
import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

BLUEPRINT = (
    Path(__file__).parents[2]
    / "blueprints/automation/powerbaas/boiler_load_balancing.yaml"
)
MODE = "select.bc_mode"
TARGET = "number.bc_target"
BOILER = "sensor.bc_power"
PHASE = "sensor.phase"
GRID = "sensor.grid"


@pytest.fixture
async def start(hass, tmp_path):
    """Return a function that starts the automation with fake entities."""
    hass.config.config_dir = str(tmp_path)
    folder = tmp_path / "blueprints/automation/powerbaas"
    folder.mkdir(parents=True)
    shutil.copy(BLUEPRINT, folder)

    async def set_mode(call):
        hass.states.async_set(MODE, call.data["option"])

    async def set_target(call):
        # The real entity refuses this outside Manual mode.
        assert hass.states.get(MODE).state == "manual"
        hass.states.async_set(TARGET, str(call.data["value"]))

    hass.services.async_register("select", "select_option", set_mode)
    hass.services.async_register("number", "set_value", set_target)

    async def _start(mode="auto", target=2000, boiler=2000, phase=1000, **inputs):
        hass.states.async_set(MODE, mode)
        hass.states.async_set(TARGET, str(target))
        hass.states.async_set(BOILER, str(boiler))
        hass.states.async_set(PHASE, str(phase), {"unit_of_measurement": "W"})
        assert await async_setup_component(hass, "automation", {
            "automation": {
                "use_blueprint": {
                    "path": "powerbaas/boiler_load_balancing.yaml",
                    "input": {
                        "control_mode": MODE,
                        "target_power": TARGET,
                        "boiler_power": BOILER,
                        "phase_power": PHASE,
                        "max_phase_power": 5000,
                        **inputs,
                    },
                }
            }
        })
        await _settle(hass)
        assert len(hass.states.async_all("automation")) == 1
        assert hass.states.async_all("automation")[0].state == "on"

    yield _start
    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": "all"}, blocking=True
    )
    await hass.async_block_till_done()


async def _phase(hass, value, unit="W"):
    hass.states.async_set(PHASE, str(value), {"unit_of_measurement": unit})
    await _settle(hass)


async def _settle(hass):
    # Not async_block_till_done(): that waits in real time for a run that is
    # in its delay or wait_template.
    for _ in range(100):
        await asyncio.sleep(0)


async def _forward(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await _settle(hass)


def _state(hass):
    return hass.states.get(MODE).state, float(hass.states.get(TARGET).state)


@pytest.mark.parametrize("mode", ["auto", "on"])
async def test_over_limit_lowers_boiler_by_the_excess(hass, start, mode):
    await start(mode=mode)
    await _phase(hass, 5600)
    assert _state(hass) == ("manual", 1400)


async def test_kilowatt_sensor(hass, start):
    await start()
    await _phase(hass, 5.6, "kW")
    assert _state(hass) == ("manual", 1400)


async def test_excess_larger_than_boiler_stops_it(hass, start):
    await start()
    await _phase(hass, 9000)
    assert _state(hass) == ("manual", 0)


@pytest.mark.parametrize("mode", ["off", "calibrating", "unavailable"])
async def test_other_modes_are_left_alone(hass, start, mode):
    await start(mode=mode)
    await _phase(hass, 9000)
    assert _state(hass) == (mode, 2000)


async def test_below_limit_does_nothing(hass, start):
    await start()
    await _phase(hass, 5000)
    assert _state(hass) == ("auto", 2000)


async def test_stale_boiler_reading_is_not_subtracted_twice(hass, start, freezer):
    await start()
    await _phase(hass, 5600)
    await _phase(hass, 5500)
    assert _state(hass) == ("manual", 1400)

    hass.states.async_set(BOILER, "1400")
    await _forward(hass, freezer, 16)
    await _phase(hass, 5300)
    assert _state(hass) == ("manual", 1100)


async def test_returns_to_auto_after_lasting_room(hass, start, freezer):
    await start(mode="manual", target=1000, boiler=1000, phase=4800)
    await _phase(hass, 4000)
    await _forward(hass, freezer, 60)
    assert _state(hass) == ("manual", 1000)
    await _forward(hass, freezer, 61)
    assert _state(hass) == ("auto", 1000)


async def test_short_room_does_not_return_to_auto(hass, start, freezer):
    await start(mode="manual", target=1000, boiler=1000, phase=4800)
    await _phase(hass, 4000)
    await _forward(hass, freezer, 60)
    await _phase(hass, 4800)
    await _forward(hass, freezer, 61)
    assert _state(hass) == ("manual", 1000)


async def test_recovers_limited_boiler_after_restart(hass, start, freezer):
    """No state change needed: the time trigger picks it up."""
    await start(mode="manual", target=0, boiler=0, phase=1000)
    for _ in range(15):
        await _forward(hass, freezer, 10)
    assert _state(hass)[0] == "auto"


async def test_phase_sensor_unavailable_while_limited(hass, start):
    await start(mode="manual", phase=4800, fallback_power=500)
    await _phase(hass, "unavailable")
    assert _state(hass) == ("manual", 500)


async def test_net_import_lowers_a_limited_boiler(hass, start):
    hass.states.async_set(GRID, "300", {"unit_of_measurement": "W"})
    await start(mode="manual", phase=4700, grid_power=GRID)
    await _phase(hass, 4800)
    assert _state(hass) == ("manual", 1700)


async def test_net_import_alone_does_not_limit_auto(hass, start):
    hass.states.async_set(GRID, "300", {"unit_of_measurement": "W"})
    await start(grid_power=GRID)
    await _phase(hass, 4800)
    assert _state(hass) == ("auto", 2000)
