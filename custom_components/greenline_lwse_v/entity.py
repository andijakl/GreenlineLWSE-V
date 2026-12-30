"""Base entity for the Greenline LWSE-V integration."""

import math
from typing import override

from yarl import URL

from homeassistant.const import CONF_HOST
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import GreenlineLWSEConnectionError
from .const import DEVICE_NAME, DOMAIN, MANUFACTURER, MODEL, Circuit
from .coordinator import GreenlineLWSEConfigEntry, GreenlineLWSECoordinator


def parse_number(value: str | None) -> float | None:
    """Convert a raw device value to a finite number; whole numbers stay integers."""
    if value is None or value == "---":
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def warm_water_key(circuit: Circuit, name: str) -> str:
    """Return the entity key of a warm-water value; circuit 1 keeps its original key."""
    if circuit.number == 1:
        return f"warm_water_{name}"
    return f"warm_water_{circuit.number}_{name}"


def _mac_connections(entry: GreenlineLWSEConfigEntry) -> set[tuple[str, str]]:
    """Return the MAC addresses under which DHCP discovery found the controller.

    The controller does not report its MAC address. Home Assistant adds it to the
    entry when a discovery flow ends with the entry's serial, also for entries that
    were added manually. With it, DHCP discovery recognizes the controller at a new
    address even if the source of the DHCP data does not know the hostname.
    """
    return {
        (CONNECTION_NETWORK_MAC, format_mac(discovery_key.key))
        for discovery_key in entry.discovery_keys.get("dhcp", ())
        if isinstance(discovery_key.key, str)
    }


class GreenlineLWSEEntity(CoordinatorEntity[GreenlineLWSECoordinator]):
    """Base entity for the Greenline device tracked by an entry."""

    _attr_has_entity_name = True
    # Data points shown by the entity; subscribed only while the entity is enabled.
    _daps: tuple[str, ...] = ()

    def __init__(
        self,
        coordinator: GreenlineLWSECoordinator,
        unique_id: str,
        circuit: Circuit | None = None,
    ) -> None:
        """Initialize the entity; disabled by default if its circuit is not in use."""
        super().__init__(coordinator)
        self._attr_unique_id = unique_id
        if circuit is not None and circuit not in coordinator.circuits:
            self._attr_entity_registry_enabled_default = False
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            connections=_mac_connections(coordinator.config_entry),
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=DEVICE_NAME,
            serial_number=coordinator.device_id,
            configuration_url=str(
                URL.build(scheme="http", host=coordinator.config_entry.data[CONF_HOST])
            ),
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to the entity's data points once it is enabled and added."""
        await super().async_added_to_hass()
        await self.coordinator.async_subscribe(self._daps)

    async def _async_set_value(self, dap: str, value: float | str) -> None:
        """Set a value on the device."""
        try:
            await self.coordinator.client.async_set_value(dap, value)
        except GreenlineLWSEConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="set_value_failed",
            ) from err
