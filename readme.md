# Powerbaas Home Assistant Integration

This Home Assistant integration connects your Powerbaas devices to Home Assistant. It currently supports five device types, added side by side through the same integration:

- **P1 Meter** - monitor your energy meter, solar and dynamic tariff data
- **Boiler Controller** - use your extra solar power to heat your boiler instead of sending it back to the grid
- **Airco Bridge** - control an air conditioner over IR, with optional room-temperature sensing
- **Powerbaas RGB** - LED ring that follows grid power usage, or a manual color in Standalone mode
- **Powerbaas Modbus** - reads an older solar inverter or a home battery over Modbus

## Installation

A step-by-step installation manual with screenshots, from installing to adding every device type: [English (PDF)](docs/manual/Powerbaas-Home-Assistant-manual-en.pdf) · [Nederlands (PDF)](docs/manual/Powerbaas-Home-Assistant-manual-nl.pdf).

### Via HACS (Recommended)
1. Navigate to HACS → Integrations → "+ Explore & Download Repos"
2. Search for "Powerbaas"
3. Click on the result and select "Download this Repository with HACS"
4. Refresh your browser (due to a known HA bug that may not update the integration list immediately)
5. Go to "Settings" in the Home Assistant sidebar, then select "Devices & Services"
6. Click the blue "+ Add Integration" button at the bottom right, search for "Powerbaas", and install it

   [![Set up a new integration in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=powerbaas)

### Manual Installation
1. Copy the `custom_components/powerbaas` folder to your Home Assistant `custom_components` directory
2. Restart Home Assistant
3. Go to Settings → Devices & Services → Add Integration
4. Search for "Powerbaas" and add it

### Upgrading from the old manual setup

If you previously set up Powerbaas in Home Assistant following the [Powerbaas FAQ](https://www.powerbaas.nl/faq/2070705_hoe-koppel-ik-powerbaas-aan-home-assistant) using either the manual YAML `sensor`/`template` configuration, or the old `XiloXL/powerbaas-home-assistant-hacs` custom repository, remove that setup before installing this integration:

- **Manual YAML**: remove the `sensor`/`template` includes and files you added to `configuration.yaml`
- **Old HACS repository**: remove the `XiloXL/powerbaas-home-assistant-hacs` custom repository and integration

This integration replaces both — keeping the old setup alongside it will create duplicate sensors for the same device.

#### "The powerbaas directory belongs to XiloXL/powerbaas-home-assistant-hacs"

Both repositories install into the same `custom_components/powerbaas` folder. If the old repository is still registered as downloaded in HACS, HACS considers that folder owned by it and refuses to install or update this integration with the error above. To fix it:

1. In HACS → ⋮ → **Custom repositories**, remove `XiloXL/powerbaas-home-assistant-hacs`. This only makes HACS forget the old repository; it doesn't delete any files.
2. Open **Powerbaas** (`Powerbaas/powerbaas-ha`) in HACS and update it.
3. Restart Home Assistant.

Don't use **Remove** on the old integration itself: that deletes the `custom_components/powerbaas` folder, which this integration uses too. Your devices, entities, settings and history are not affected either way.

### Adding a device

Go to Settings → Devices & Services → Add Integration → search for "Powerbaas". You'll be asked which type of device to add - repeat this for each additional device, of either type, that you want to configure.

## Devices

- **[P1 Meter](docs/p1-meter.md)** - reads your smart meter (P1 port) and exposes power, energy and dynamic tariff sensors in Home Assistant
- **[Boiler Controller](docs/boiler-controller.md)** - controls a Powerbaas Boiler Controller module, using your extra solar power to heat your boiler instead of sending it back to the grid
- **[Airco Bridge](docs/airco-bridge.md)** - controls a Powerbaas Airco Bridge, sending IR commands to an air conditioner and optionally reading room temperature
- **[Powerbaas RGB](docs/rgb.md)** - controls a Powerbaas RGB: follow meter power usage, or set color and effect in Standalone mode
- **[Powerbaas Modbus](docs/modbus.md)** - reads a Powerbaas Modbus stick: solar power and production of an older inverter, or a home battery's power and charge level

### Boiler Controller with a home battery

If you have a home battery, set up **battery priority** in the Boiler Controller's options so the battery charges first and the boiler only gets what's left. Two settings are easy to get wrong:

- **Battery counts as full from** must match the maximum charge level set in your battery itself (e.g. 100%, or 80% if you limit it). Set it higher than the battery actually charges to, and the boiler keeps waiting for a level the battery never reaches - your surplus goes to the grid instead.
- **Slow charging from** + **Charge power while slow charging** (optional) - many batteries charge slowly near the top (topping off, calibrating). Without these, the battery's full max charge power stays reserved until it's full, so e.g. at 98% a battery taking 300 W can leave 1+ kW going to the grid. Set e.g. 95% / 500 W and from 95% only 500 W is held back for the battery; the boiler gets the rest. Leave both empty if your battery stops at a lower limit (e.g. 80%).

See [Battery priority](docs/boiler-controller.md#battery-priority) for the full explanation.

## Blueprints

Ready-made automation blueprints (e.g. a daily full-power boiler heat-up, or
EMS setpoint integration) are available in
[`blueprints/automation/powerbaas/`](blueprints/automation/powerbaas/) - see
[docs/blueprints.md](docs/blueprints.md) for the full list and how to import
them.

## Development & Testing

See [docs/testing.md](docs/testing.md) for how to run the test suite and the
reproduce-first workflow this repo follows for bugfixes.

## Support

For issues related to this Home Assistant integration, please use the GitHub Issues page of this repository.

For questions about the Powerbaas device itself, visit [powerbaas.nl](https://www.powerbaas.nl).
