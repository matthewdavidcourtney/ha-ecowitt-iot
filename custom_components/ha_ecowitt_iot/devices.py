"""One Home Assistant device per physical Ecowitt sensor (fork change).

Upstream puts every entity on the gateway device. This fork gives each sensor
(soil channel, weather station array, T&H channel, ...) its own device, linked
to the gateway with via_device. Entity unique IDs are unchanged, so entity IDs
and history are kept; entities just move to the new devices.
"""

from __future__ import annotations

import re
from typing import Any

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

# Readings the gateway reports as "main" data that really come from an outdoor
# sensor. For each group: the sensor types that can provide it, in order of
# preference. The first one the gateway has paired gets the readings. If none
# is paired, the readings stay on the gateway device.
_OUTDOOR_TH = ("Outdoor T&RH Sensor", "Sensor Array", "Haptic Array", "Sonic Array")
_MAIN_KEY_SOURCES: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(
        ("tempf", "humidity", "feellike", "apparent", "dewpoint", "vpd"), _OUTDOOR_TH
    ),
    **dict.fromkeys(
        ("winddir", "winddir10", "windspeedmph", "windgustmph", "daywindmax"),
        ("Wind Sensor", "Sensor Array", "Sonic Array", "Haptic Array", "Haptic 3-in-1"),
    ),
    **dict.fromkeys(
        ("uv", "solarradiation"), ("Sensor Array", "Sonic Array", "Haptic Array")
    ),
    **dict.fromkeys(
        (
            "rainratein", "eventrainin", "dailyrainin", "weeklyrainin",
            "monthlyrainin", "yearlyrainin", "totalrainin", "24hrainin",
        ),
        ("Rainfall Sensor", "Rain Gauge Mini", "Sensor Array"),
    ),
    **dict.fromkeys(
        (
            "rrain_piezo", "erain_piezo", "drain_piezo", "wrain_piezo",
            "mrain_piezo", "yrain_piezo", "train_piezo", "24hrain_piezo",
            "srain_piezo", "piezora_batt",
        ),
        ("Haptic Array", "Haptic 3-in-1"),
    ),
    **dict.fromkeys(
        ("lightning", "lightning_time", "lightning_num"), ("Lightning Sensor",)
    ),
    **dict.fromkeys(("bgt", "wbgt"), ("BGT Sensor",)),
}


def device_label(sensor_type: str) -> str:
    """Device name from the library's type: 'CH1 Soil' -> 'Soil CH1'."""
    m = re.match(r"^CH(\d+)\s+(.+)$", sensor_type)
    return f"{m.group(2)} CH{m.group(1)}" if m else sensor_type


def sub_device_info(
    coordinator: Any, device_name: str, sensor_type: str | None
) -> DeviceInfo:
    """Device for one physical sensor, linked to the gateway.

    Falls back to the gateway device if the sensor type is unknown.
    """
    if not sensor_type:
        return gateway_device_info(coordinator, device_name)
    return DeviceInfo(
        identifiers={(DOMAIN, f"{device_name}_{sensor_type}")},
        manufacturer="Ecowitt",
        name=device_label(sensor_type),
        model=sensor_type,
        via_device=(DOMAIN, f"{device_name}"),
    )


def gateway_device_info(coordinator: Any, device_name: str) -> DeviceInfo:
    """The gateway device, exactly as upstream defines it."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{device_name}")},
        manufacturer="Ecowitt",
        name=f"{device_name}",
        model=coordinator.data.get("ver", ""),
        configuration_url=f"http://{coordinator.config_entry.data[CONF_HOST]}",
    )


def paired_sensor_types(coordinator: Any) -> set[str]:
    """Sensor types the gateway is reporting data for right now."""
    info = coordinator.api.sensor_info
    return {
        info[key].get("dev_type")
        for key in coordinator.data
        if key in info and info[key].get("dev_type")
    }


def main_key_sensor_type(coordinator: Any, key: str) -> str | None:
    """Which paired sensor a 'main' reading comes from, or None for the gateway."""
    sources = _MAIN_KEY_SOURCES.get(key)
    if not sources:
        return None
    paired = paired_sensor_types(coordinator)
    return next((t for t in sources if t in paired), None)
