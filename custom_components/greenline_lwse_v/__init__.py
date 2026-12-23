"""The Greenline LWSE-V integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from .const import DOMAIN
from .coordinator import (
    GreenlineLWSEConfigEntry,
    GreenlineLWSECoordinator,
    wrong_device_issue_id,
)

_PLATFORMS: list[Platform] = [Platform.CLIMATE, Platform.NUMBER, Platform.SENSOR]
# Entities replaced by another platform; removed so they do not linger as unavailable.
_REPLACED_ENTITY_UNIQUE_ID_SUFFIXES: tuple[tuple[Platform, str], ...] = (
    (Platform.SENSOR, "_warm_water_target_temperature"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: GreenlineLWSEConfigEntry
) -> bool:
    """Set up Greenline LWSE-V from a config entry."""
    coordinator = GreenlineLWSECoordinator(hass, entry)
    # Runs on unload and also when setup fails after the connection was opened.
    entry.async_on_unload(coordinator.client.async_disconnect)
    await coordinator.async_config_entry_first_refresh()

    _remove_replaced_entities(hass, coordinator.device_id)
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)

    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: GreenlineLWSEConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, _PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: GreenlineLWSEConfigEntry
) -> None:
    """Remove the repair issue of a deleted entry."""
    ir.async_delete_issue(hass, DOMAIN, wrong_device_issue_id(entry.entry_id))


def _remove_replaced_entities(hass: HomeAssistant, device_id: str) -> None:
    """Remove registry entries of entities that moved to another platform."""
    entity_registry = er.async_get(hass)
    for platform, suffix in _REPLACED_ENTITY_UNIQUE_ID_SUFFIXES:
        entity_id = entity_registry.async_get_entity_id(
            platform, DOMAIN, f"{device_id}{suffix}"
        )
        if entity_id is not None:
            entity_registry.async_remove(entity_id)
