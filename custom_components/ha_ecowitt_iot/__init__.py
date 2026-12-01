"""The Ecowitt Official Integration."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
try:
    from homeassistant.exceptions import ServiceValidationError
except ImportError:  # HA < 2023.12
    from homeassistant.exceptions import HomeAssistantError

    ServiceValidationError = HomeAssistantError  # type: ignore[assignment,misc]

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service

from .const import CONF_SENSOR_ID_MAP, DOMAIN
from .coordinator import EcowittDataUpdateCoordinator
from .devices import gateway_device_info
from .recovery import DATA_RECOVERY, async_get_recovery

_LOGGER = logging.getLogger(__name__)


PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.UPDATE,
    Platform.BUTTON,
]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register recovery independently of successful config entry setup."""

    async def restart_gateway(call: ServiceCall) -> None:
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.disabled_by is not None:
            raise ServiceValidationError(
                "Select an enabled Ecowitt integration instance"
            )
        await async_get_recovery(hass, entry).async_restart()

    async_register_admin_service(
        hass,
        DOMAIN,
        "restart_gateway",
        restart_gateway,
        schema=vol.Schema({vol.Required("config_entry_id"): str}),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Ecowitt Official Integration from a config entry."""

    coordinator = EcowittDataUpdateCoordinator(
        hass,
        entry,
    )

    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    # Fork: register the gateway device before any entity, so sensor devices
    # can link to it by its registry id (via_device_id).
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        **gateway_device_info(coordinator, f"{entry.unique_id}"),
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # 注册重新加载函数
    # Fork: reload only when a setting changes. The coordinator saves its
    # learned sensor-ID map into entry.data while polling (e.g. when a weak
    # sensor is first heard); reloading for that is not needed and raced the
    # dynamic entity adding (duplicate unique IDs, a frozen entity).
    settings = _reload_settings(entry)

    async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
        if _reload_settings(entry) != settings:
            await async_reload_entry(hass, entry)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


def _reload_settings(entry: ConfigEntry) -> tuple[dict, dict]:
    """Entry data and options, minus the coordinator's own bookkeeping."""
    data = {k: v for k, v in entry.data.items() if k != CONF_SENSOR_ID_MAP}
    return data, dict(entry.options)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""

    # Fork: stop adding new entities first. Older HA (before 2025.3) keeps the
    # entry LOADED while platforms unload, so the platforms' state check
    # alone cannot catch a poll that lands mid-unload.
    if (coordinator := hass.data.get(DOMAIN, {}).get(entry.entry_id)) is not None:
        coordinator.async_remove_dynamic_listeners()

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when configuration changes."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove persistent recovery data when an integration instance is deleted."""
    recovery = async_get_recovery(hass, entry)
    await recovery.async_remove()
    hass.data.get(DATA_RECOVERY, {}).pop(entry.entry_id, None)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Fork: allow deleting a sensor's device in the UI, but never the gateway."""
    return (DOMAIN, f"{entry.unique_id}") not in device_entry.identifiers
