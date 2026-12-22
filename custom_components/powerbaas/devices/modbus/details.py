"""Sensor fields for /api/solar/details, derived from the response itself.

Every inverter profile reports its own extra data (a Solax has PV strings,
AC values and fault values, another brand something else), so there is no
fixed sensor table: each number or text in the response becomes a field,
named after its path and given a unit from the name of its last key.
Arrays of objects (e.g. one per PV string) are numbered from 1; an array of
plain values (e.g. "errors") becomes one field with the number of items.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from homeassistant.helpers.entity import EntityCategory

# Top-level keys that describe the response, not the inverter. "online" isn't
# reliable here (some profiles always report false); /api/solar decides
# whether the inverter is running.
META_KEYS = {"inverter", "supported", "online", "valid", "reportBytes"}
# Already a sensor from /api/solar.
DUPLICATE_PATHS = {("today",), ("total",), ("ac", "power")}
# Top-level keys whose fields are diagnostic.
DIAGNOSTIC_KEYS = {"info", "faultValues", "errorBits", "errors"}
# Name prefix per top-level key, instead of its own words.
NAME_PREFIX = {"info": "Inverter", "faultValues": "Fault"}
# A key's last word that is only its unit ("gfcMa", "runtimeHours"): left
# out of the name, Home Assistant shows the unit already.
UNIT_WORDS = {"ma", "hours", "kwh"}
# Words written in a fixed way in names.
WORDS = {"pv": "PV", "ac": "AC", "dc": "DC", "gfc": "GFC", "ma": "mA", "soc": "SoC", "soh": "SoH"}

KIND_NUMBER = "number"
KIND_TEXT = "text"
KIND_LIST = "list"

# Measurements that are 0 while the inverter isn't running.
ZERO_WHEN_OFF_UNITS = {"W", "A", "mA"}

# Last word of a key -> (unit, device_class, state_class, icon)
_MEASUREMENTS = {
    "ma": ("mA", "current", "measurement", None),
    "voltage": ("V", "voltage", "measurement", None),
    "current": ("A", "current", "measurement", None),
    "power": ("W", "power", "measurement", "mdi:flash"),
    "frequency": ("Hz", "frequency", "measurement", None),
    "temperature": ("°C", "temperature", "measurement", None),
    "hours": ("h", "duration", "total_increasing", None),
    "today": ("kWh", "energy", "total_increasing", "mdi:lightning-bolt"),
    "total": ("kWh", "energy", "total_increasing", "mdi:lightning-bolt"),
    "energy": ("kWh", "energy", "total_increasing", "mdi:lightning-bolt"),
    "kwh": ("kWh", "energy", "total_increasing", "mdi:lightning-bolt"),
}

_TOKEN = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


@dataclass(frozen=True)
class DetailField:
    """One sensor's worth of /api/solar/details."""

    key: str
    path: tuple[str | int, ...]
    name: str
    kind: str
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    icon: str | None = None
    entity_category: EntityCategory | None = None


def _tokens(part: str | int) -> list[str]:
    if isinstance(part, int):
        return [str(part + 1)]
    return _TOKEN.findall(part) or [part]


def _name(path: tuple[str | int, ...]) -> str:
    words: list[str] = []
    for index, part in enumerate(path):
        if index == 0 and part in NAME_PREFIX:
            words.append(NAME_PREFIX[part])
            continue
        words.extend(WORDS.get(token.lower(), token[:1].upper() + token[1:]) for token in _tokens(part))
    if len(words) > 1 and words[-1].lower() in UNIT_WORDS:
        words.pop()
    return " ".join(words)


def _key(path: tuple[str | int, ...]) -> str:
    return "_".join(token.lower() for part in path for token in _tokens(part))


def flatten(details: Any) -> dict[tuple[str | int, ...], Any]:
    """Every leaf of the response by its path, without meta keys and duplicates."""
    leaves: dict[tuple[str | int, ...], Any] = {}

    def walk(value: Any, path: tuple[str | int, ...]) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if not path and key in META_KEYS:
                    continue
                walk(child, path + (key,))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            for index, item in enumerate(value):
                walk(item, path + (index,))
        elif path and path not in DUPLICATE_PATHS and not isinstance(value, bool):
            leaves[path] = value

    walk(details, ())
    return leaves


def discover(details: Any) -> list[DetailField]:
    """The fields of a details response; none when the profile has no details."""
    if not isinstance(details, dict) or details.get("supported") is not True:
        return []
    fields = []
    for path, value in flatten(details).items():
        if value is None or value == "":
            continue
        diagnostic = path[0] in DIAGNOSTIC_KEYS
        category = EntityCategory.DIAGNOSTIC if diagnostic else None
        base = {"key": _key(path), "path": path, "name": _name(path), "entity_category": category}
        if isinstance(value, list):
            fields.append(DetailField(kind=KIND_LIST, icon="mdi:format-list-bulleted", **base))
        elif isinstance(value, (int, float)):
            last = path[-1] if isinstance(path[-1], str) else ""
            unit, device_class, state_class, icon = _MEASUREMENTS.get(
                _tokens(last)[-1].lower() if last else "", (None, None, None, None)
            )
            if diagnostic:
                # Fault values are a snapshot of the last fault, not a series.
                state_class = None
            fields.append(
                DetailField(
                    kind=KIND_NUMBER,
                    unit=unit,
                    device_class=device_class,
                    state_class=state_class,
                    icon=icon,
                    **base,
                )
            )
        else:
            fields.append(DetailField(kind=KIND_TEXT, **base))
    return fields


def read_path(details: Any, path: tuple[str | int, ...]) -> Any:
    value = details
    for part in path:
        if isinstance(part, int):
            value = value[part] if isinstance(value, list) and part < len(value) else None
        else:
            value = value.get(part) if isinstance(value, dict) else None
    return value
