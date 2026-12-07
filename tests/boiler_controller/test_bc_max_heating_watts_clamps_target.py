"""Lowering Max Heating Power must lower a Target Power above it too.

A customer set Max Heating Power to 1500 W while Manual mode had a 2000 W
target. The device clamps its own target, but Home Assistant kept showing
Target Power at 2000 W, above the new max (and above the number entity's own
max), and kept that as the Manual setpoint.
"""

from __future__ import annotations

from custom_components.powerbaas.devices.boiler_controller.const import BOILER_MODE_MANUAL

from tests.boiler_controller.test_bc_coordinator import _make_coordinator


def test_lower_max_from_status_clamps_target_watts() -> None:
    coordinator = _make_coordinator(
        control_mode=BOILER_MODE_MANUAL, max_heating_watts=2000, target_watts=2000
    )
    data = dict(coordinator.data)

    coordinator._apply_max_heating_watts_from_status(data, {"maxHeatingWatts": 1500})

    assert data["max_heating_watts"] == 1500
    assert data["target_watts"] == 1500


def test_target_below_new_max_is_left_alone() -> None:
    coordinator = _make_coordinator(
        control_mode=BOILER_MODE_MANUAL, max_heating_watts=2000, target_watts=1000
    )
    data = dict(coordinator.data)

    coordinator._apply_max_heating_watts_from_status(data, {"maxHeatingWatts": 1500})

    assert data["target_watts"] == 1000
