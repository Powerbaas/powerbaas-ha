from homeassistant.helpers.entity import EntityCategory

CONF_DEVICE_URL = "device_url"
CONF_DEVICE_ID = "device_id"
CONF_SCAN_INTERVAL = "scan_interval"
# The stick takes its power from the inverter: it goes down every night
# together with the inverter, so being unreachable is expected and must not
# raise a repair issue. Entities still go unavailable as usual.
CONF_POWERED_BY_INVERTER = "powered_by_inverter"

# Powerbaas Modbus mDNS hostname prefix (pb-modbus-*)
MODBUS_HOST_PREFIX = ("pb-modbus-",)
# /api/system "product" value, used to tell a Modbus stick apart from other
# Powerbaas devices when its URL is entered manually.
MODBUS_PRODUCT = "powerbaas-modbus"

DEFAULT_NAME = "Powerbaas Modbus"

# /api/solar and /api/battery may be polled as often as every 3s.
DEFAULT_SCAN_INTERVAL = 10
MIN_SCAN_INTERVAL = 3
MAX_SCAN_INTERVAL = 60

# /api/solar/details (extra, per-inverter data) is read on its own, slower
# interval, and only while at least one of its sensors is enabled.
CONF_DETAILS_INTERVAL = "details_interval"
DEFAULT_DETAILS_INTERVAL = 30
MIN_DETAILS_INTERVAL = 10
MAX_DETAILS_INTERVAL = 300

# HTTP request timeout scales with scan_interval so a slow/hung request can't
# dominate the poll cycle - clamped to stay sane at either end of the range.
TIMEOUT_RATIO = 0.6
MIN_TIMEOUT = 3
MAX_TIMEOUT = 10

# /api/device + /api/system change rarely: refreshed on this interval inside
# the fast poll, so a 3s scan_interval doesn't triple the load on the ESP.
INFO_REFRESH_INTERVAL = 60
# /api/firmware/check makes the stick look up the latest release online.
FIRMWARE_CHECK_INTERVAL = 6 * 60 * 60

# /api/device "role"
ROLE_SOLAR = "solar"
ROLE_BATTERY = "battery"
ROLES = (ROLE_SOLAR, ROLE_BATTERY)

# Tuple: (name, path, unit, device_class, state_class, multiplier, entity_category, icon, unique_suffix)
# Paths are read from the coordinator data: "reading" holds /api/solar or
# /api/battery (depending on the role), "system" /api/system, "firmware"
# /api/firmware/check.
SOLAR_SENSORS = [
    ("Power", ["reading", "current"], "W", "power", "measurement", 1, None, "mdi:flash", "solar_power"),
    (
        "Energy Today",
        ["reading", "today"],
        "kWh",
        "energy",
        "total_increasing",
        1,
        None,
        "mdi:lightning-bolt",
        "solar_energy_today",
    ),
    (
        "Energy Total",
        ["reading", "total"],
        "kWh",
        "energy",
        "total_increasing",
        1,
        None,
        "mdi:lightning-bolt",
        "solar_energy_total",
    ),
    ("Inverter Status", ["reading", "status"], None, None, None, 1, None, "mdi:solar-power", "solar_status"),
]

# unique_suffix of sensors that start disabled in the entity registry; users
# can enable them from the device page. Energy Total starts enabled: it's the
# one the Energy dashboard needs.
DISABLED_BY_DEFAULT = {"solar_energy_today"}

# Battery power and current are positive while discharging and negative while
# charging - the same sign Home Assistant's Energy dashboard expects.
BATTERY_SENSORS = [
    ("Power", ["reading", "power"], "W", "power", "measurement", 1, None, "mdi:flash", "battery_power"),
    ("State of Charge", ["reading", "soc"], "%", "battery", "measurement", 1, None, None, "battery_soc"),
    (
        "State of Health",
        ["reading", "soh"],
        "%",
        None,
        "measurement",
        1,
        None,
        "mdi:battery-heart-variant",
        "battery_soh",
    ),
    ("Voltage", ["reading", "voltage"], "V", "voltage", "measurement", 1, None, None, "battery_voltage"),
    ("Current", ["reading", "current"], "A", "current", "measurement", 1, None, None, "battery_current"),
    (
        "Temperature",
        ["reading", "temperature"],
        "°C",
        "temperature",
        "measurement",
        1,
        None,
        None,
        "battery_temperature",
    ),
    ("Battery Status", ["reading", "status"], None, None, None, 1, None, "mdi:home-battery", "battery_status"),
    ("Control", ["reading", "control"], None, None, None, 1, None, "mdi:tune", "battery_control"),
    (
        "Setpoint",
        ["reading", "setpointWatts"],
        "W",
        "power",
        "measurement",
        1,
        None,
        "mdi:flash",
        "battery_setpoint",
    ),
]

# upSince is a local "YYYY-MM-DD HH:MM:SS" datetime, exposed as a timestamp.
DIAGNOSTIC_SENSORS = [
    (
        "Firmware Version",
        ["system", "firmwareVersion"],
        None,
        None,
        None,
        1,
        EntityCategory.DIAGNOSTIC,
        "mdi:chip",
        "device_firmware_version",
    ),
    (
        "Latest Firmware Version",
        ["firmware", "latestVersion"],
        None,
        None,
        None,
        1,
        EntityCategory.DIAGNOSTIC,
        "mdi:update",
        "device_latest_firmware_version",
    ),
    (
        "WiFi Strength",
        ["system", "wifiStrength"],
        "dBm",
        "signal_strength",
        "measurement",
        1,
        EntityCategory.DIAGNOSTIC,
        "mdi:wifi-strength-2",
        "device_wifi_strength",
    ),
    (
        "Up Since",
        ["system", "upSince"],
        None,
        "timestamp",
        None,
        1,
        EntityCategory.DIAGNOSTIC,
        "mdi:calendar-clock",
        "device_up_since",
    ),
    (
        "IP Address",
        ["system", "ip"],
        None,
        None,
        None,
        1,
        EntityCategory.DIAGNOSTIC,
        "mdi:ip-network",
        "device_ip",
    ),
    (
        "Device Role",
        ["role"],
        None,
        None,
        None,
        1,
        EntityCategory.DIAGNOSTIC,
        "mdi:swap-horizontal",
        "device_role",
    ),
]


def request_timeout(scan_interval: int) -> float:
    """HTTP timeout for the polled endpoints at this scan_interval."""
    return max(MIN_TIMEOUT, min(MAX_TIMEOUT, scan_interval * TIMEOUT_RATIO))
