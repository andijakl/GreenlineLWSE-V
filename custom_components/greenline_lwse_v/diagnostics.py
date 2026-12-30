"""Diagnostics support for the Greenline LWSE-V integration."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import GreenlineLWSEConfigEntry

# The discovery keys contain the MAC address.
TO_REDACT = {
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    "discovery_keys",
    "title",
    "unique_id",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GreenlineLWSEConfigEntry
) -> dict[str, Any]:
    """Return the connection state, detected circuits, and controller values."""
    coordinator = entry.runtime_data
    subscriptions = coordinator.client.subscriptions
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "connected": coordinator.client.connected,
        "circuits": [
            {"function_group": circuit.function_group, "number": circuit.number}
            for circuit in sorted(coordinator.circuits)
        ],
        "circuit_reports": coordinator.circuit_reports,
        "values": dict(sorted(coordinator.data.items())),
        "subscriptions_without_value": sorted(subscriptions - coordinator.data.keys()),
    }
