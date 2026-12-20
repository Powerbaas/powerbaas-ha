# Powerbaas Modbus

Reads a Powerbaas Modbus stick from Home Assistant. The stick connects over RS485 Modbus to an (older) solar inverter or a home battery and exposes its readings over WiFi.

## How it works

The stick has a role, set in its own web UI: **solar** (reads an inverter) or **battery** (reads a battery). Home Assistant reads the role from `/api/device` and creates the matching sensors.

- `/api/solar` or `/api/battery` (depending on the role) is polled on the update interval (3-60 seconds, default 10).
- `/api/solar/details` (role solar) is polled on its own details interval (10-300 seconds, default 30), and only while at least one of its sensors is enabled. See [Inverter details](#inverter-details).
- `/api/device` and `/api/system` are refreshed once a minute, `/api/firmware/check` every 6 hours. These are best-effort: when one fails, its last values are kept.

Changing the role on the stick reloads the integration within a minute, so the sensors match the new role. Selecting another inverter profile reloads it too, so the details sensors match the new inverter.

The integration only reads. Profiles, the battery setpoint and firmware updates are managed in the stick's own web UI.

## Configuration

1. Go to Settings → Devices & Services → Add Integration
2. Search for "Powerbaas" and choose **Powerbaas Modbus** in the device type menu
3. Sticks on the local network are auto-discovered (hostnames starting with `pb-modbus-`) via zeroconf; you can also enter the URL manually (e.g. `http://pb-modbus-xxxx.local`). The URL must point to a Powerbaas Modbus (`/api/system` reports `product: powerbaas-modbus`).
4. Set the **update interval**, the **details update interval** and whether **the stick is powered by the inverter** (see below)

You can change the URL, update intervals and power source later from the integration's options.

## Inverter off at night

What happens when the inverter switches off depends on how the stick gets its power:

- **Powered by the inverter**: the stick goes down too, and all its sensors go `unavailable` until the morning. Turn on **The stick is powered by the inverter**, so this doesn't raise a repair issue every night.
- **Powered separately**: the stick stays online and reports the inverter as offline. **Power** then shows 0 W, and **Energy Today** / **Energy Total** keep showing the last values the stick read from the inverter. Energy Today shows the last day's production until the inverter starts again the next morning.

  Before the stick has read the inverter at all since it booted (e.g. it restarted at night), it reports 0 kWh for both. Home Assistant would read a drop to 0 as a meter reset: the Energy dashboard would book the whole lifetime total again once the inverter is back. So that 0 is ignored, and the sensors keep their last value, also restored after a Home Assistant restart. An **Energy Total** of 0 is never used.

## Offline detection

If 5 consecutive polls fail, the stick is considered offline: its sensors go `unavailable` instead of silently showing stale data. A repair issue appears under Settings → System → Repairs and clears itself automatically once the stick responds again, unless **The stick is powered by the inverter** is on. Polling keeps retrying in the background the whole time.

If the stick is unreachable when Home Assistant sets up (or reloads) the integration, setup fails with "Failed setup, will retry" on the Integrations page, and Home Assistant retries automatically with backoff until it responds.

## Entities created

Role **solar**:

- `Power` (W) - current inverter power; 0 W while the inverter is offline
- `Energy Today` (kWh) - today's production; disabled by default
- `Energy Total` (kWh) - lifetime production; disabled by default. Enable it on the device page to use it in the Energy dashboard
- `Inverter Status` - status text reported by the stick (e.g. `Offline`)

Role **battery** (missing measurements show as `unavailable`):

- `Power` (W) - positive while discharging, negative while charging (the sign the Energy dashboard expects)
- `State of Charge` (%), `State of Health` (%)
- `Voltage` (V), `Current` (A, same sign as Power), `Temperature` (°C)
- `Battery Status`, `Control` (`remote` / `auto`), `Setpoint` (W, while under remote control)

Both roles (diagnostic):

- `Status` - Online / Offline, always available
- `Firmware Version`, `Latest Firmware Version`, `WiFi Strength`, `Up Since`, `IP Address`, `Device Role`

Role **solar**, inverter details: see below.

The device's model is the inverter profile (solar) or battery device (battery) the stick reports.

## Inverter details

Many inverters report more than power and energy: PV strings, AC voltage and frequency, temperature, fault values. The stick serves those on `/api/solar/details`, and what's in there differs per inverter profile. So the integration doesn't use a fixed list: every number or text in the response becomes a sensor, named after its place in the response, with a unit taken from the name of its last key.

For a Solax X1 that gives, among others:

| Response | Sensor | Unit |
|---|---|---|
| `pv[0].voltage` | PV 1 Voltage | V |
| `pv[1].power` | PV 2 Power | W |
| `ac.frequency` | AC Frequency | Hz |
| `temperature` | Temperature | °C |
| `runtimeHours` | Runtime | h |
| `faultValues.gfcMa` | Fault GFC (diagnostic) | mA |
| `info.serial` | Inverter Serial (diagnostic) | |
| `errors` | Errors (diagnostic): the number of errors, with the list as the `items` attribute | |

Units come from the last word of the key: `voltage` V, `current` A, `power` W, `frequency` Hz, `temperature` °C, `...Ma` mA, `...Hours` h, `today` / `total` / `...Kwh` kWh. A key with another name becomes a sensor without a unit.

- **All details sensors start disabled.** Enable the ones you want on the device page. While none is enabled, the details aren't read at all.
- `today`, `total` and `ac.power` are left out: `Energy Today`, `Energy Total` and `Power` already have them. So are the response's own fields (`inverter`, `supported`, `online`, `valid`, `reportBytes`) and empty values.
- A profile without details (`"supported": false`, e.g. SAJ Zonneplan) gets no details sensors.
- A field that shows up later gets its sensor without a restart. A field that is no longer reported shows as `unavailable`.
- While the inverter is off (`/api/solar` reports it offline, or the details aren't `valid`), W and A values show 0; other values show what the stick reports.
