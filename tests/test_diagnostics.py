"""Test Greenline LWSE-V diagnostics."""

import json

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .conftest import (
    DAP_WW_CURRENT_TEMPERATURE,
    TEST_DEVICE_ID,
    TEST_HOST,
    TEST_MAC,
    TEST_PASSWORD,
    TEST_USERNAME,
    discover,
)


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    loaded_entry: MockConfigEntry,
) -> None:
    """Test diagnostics explain detection and values without leaking secrets."""
    await async_setup_component(hass, "diagnostics", {})

    await discover(hass)
    assert loaded_entry.discovery_keys["dhcp"][0].key == TEST_MAC

    result = await get_diagnostics_for_config_entry(hass, hass_client, loaded_entry)

    assert result["connected"] is True
    assert result["circuits"] == [
        {"function_group": 100, "number": 1},
        {"function_group": 101, "number": 1},
    ]
    assert result["circuit_reports"] == {
        "heating": "reported circuits: [(100, 1)]",
        "warm-water": "reported circuits: [(101, 1)]",
    }
    assert result["values"][DAP_WW_CURRENT_TEMPERATURE] == "47.2"
    assert result["subscriptions_without_value"] == []
    serialized = json.dumps(result)
    for secret in (TEST_HOST, TEST_USERNAME, TEST_PASSWORD, TEST_DEVICE_ID, TEST_MAC):
        assert secret not in serialized
