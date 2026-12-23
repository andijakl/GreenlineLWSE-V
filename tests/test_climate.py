"""Test the Greenline LWSE-V climate entity."""

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.greenline_lwse_v.const import DOMAIN
from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import (
    DAP_HK_COOLING_ACTIVE,
    DAP_HK_COOLING_ENABLED,
    DAP_HK_CURRENT_TEMPERATURE,
    DAP_HK_HEATING_ACTIVE,
    DAP_HK_HEATING_ENABLED,
    DAP_HK_TARGET_TEMPERATURE,
    TEST_DEVICE_ID,
)
from .fake_controller import FakeController, wait_for

ENTITY_ID = "climate.greenline_heating_circuit_1"


async def test_state_and_identifiers(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Test the climate state and serial-based identifiers."""
    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == HVACMode.HEAT
    assert state.attributes[ATTR_HVAC_ACTION] == HVACAction.HEATING
    assert state.attributes[ATTR_TEMPERATURE] == 21.0
    assert state.attributes[ATTR_CURRENT_TEMPERATURE] == 20.5

    entity_entry = er.async_get(hass).async_get(ENTITY_ID)
    assert entity_entry is not None
    assert entity_entry.unique_id == f"{TEST_DEVICE_ID}_hk1"
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, TEST_DEVICE_ID), loaded_entry.entry_id
    )
    assert device is not None
    assert entity_entry.device_id == device.id


@pytest.mark.usefixtures("loaded_entry")
async def test_missing_room_sensor(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test the controller's placeholder for a circuit without a room sensor."""
    await fake_controller.push({DAP_HK_CURRENT_TEMPERATURE: "---"})

    await wait_for(
        lambda: hass.states.get(ENTITY_ID).attributes[ATTR_CURRENT_TEMPERATURE] is None
    )
    assert hass.states.get(ENTITY_ID).attributes[ATTR_TEMPERATURE] == 21.0


@pytest.mark.usefixtures("loaded_entry")
async def test_set_temperature(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test a new target temperature is written and confirmed by the controller."""
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: ENTITY_ID, ATTR_TEMPERATURE: 22.5},
        blocking=True,
    )

    await wait_for(
        lambda: hass.states.get(ENTITY_ID).attributes[ATTR_TEMPERATURE] == 22.5
    )
    assert fake_controller.commands("setVMValue") == [
        {"dap": DAP_HK_TARGET_TEMPERATURE, "value": "22.5"}
    ]


@pytest.mark.usefixtures("loaded_entry")
async def test_set_temperature_with_hvac_mode(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test the optional HVAC mode of the set temperature action is applied."""
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {
            ATTR_ENTITY_ID: ENTITY_ID,
            ATTR_TEMPERATURE: 22.5,
            ATTR_HVAC_MODE: HVACMode.COOL,
        },
        blocking=True,
    )

    await wait_for(lambda: len(fake_controller.commands("setVMValue")) == 3)
    assert fake_controller.commands("setVMValue") == [
        {"dap": DAP_HK_HEATING_ENABLED, "value": "0"},
        {"dap": DAP_HK_COOLING_ENABLED, "value": "1"},
        {"dap": DAP_HK_TARGET_TEMPERATURE, "value": "22.5"},
    ]


@pytest.mark.usefixtures("loaded_entry")
async def test_set_temperature_with_unsupported_hvac_mode(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test an unsupported HVAC mode is rejected before anything is written."""
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {
                ATTR_ENTITY_ID: ENTITY_ID,
                ATTR_TEMPERATURE: 22.5,
                ATTR_HVAC_MODE: HVACMode.DRY,
            },
            blocking=True,
        )

    assert not fake_controller.commands("setVMValue")


@pytest.mark.parametrize(
    ("hvac_mode", "heating", "cooling"),
    [
        (HVACMode.HEAT_COOL, "1", "1"),
        (HVACMode.COOL, "0", "1"),
        (HVACMode.OFF, "0", "0"),
    ],
)
@pytest.mark.usefixtures("loaded_entry")
async def test_set_hvac_mode(
    hass: HomeAssistant,
    fake_controller: FakeController,
    hvac_mode: HVACMode,
    heating: str,
    cooling: str,
) -> None:
    """Test HVAC modes map to the heating and cooling enable flags."""
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: ENTITY_ID, ATTR_HVAC_MODE: hvac_mode},
        blocking=True,
    )

    await wait_for(lambda: len(fake_controller.commands("setVMValue")) == 2)
    await wait_for(lambda: hass.states.get(ENTITY_ID).state == hvac_mode)
    assert fake_controller.commands("setVMValue") == [
        {"dap": DAP_HK_HEATING_ENABLED, "value": heating},
        {"dap": DAP_HK_COOLING_ENABLED, "value": cooling},
    ]


@pytest.mark.parametrize(
    ("values", "action"),
    [
        (
            {DAP_HK_COOLING_ENABLED: "1", DAP_HK_HEATING_ACTIVE: "0"},
            HVACAction.IDLE,
        ),
        (
            {
                DAP_HK_COOLING_ENABLED: "1",
                DAP_HK_HEATING_ACTIVE: "0",
                DAP_HK_COOLING_ACTIVE: "1",
            },
            HVACAction.COOLING,
        ),
        ({DAP_HK_HEATING_ENABLED: "0"}, HVACAction.OFF),
    ],
)
@pytest.mark.usefixtures("loaded_entry")
async def test_hvac_action_follows_controller(
    hass: HomeAssistant,
    fake_controller: FakeController,
    values: dict[str, str],
    action: HVACAction,
) -> None:
    """Test the HVAC action reflects the circuit state pushed by the controller."""
    await fake_controller.push(values)

    await wait_for(
        lambda: hass.states.get(ENTITY_ID).attributes[ATTR_HVAC_ACTION] == action
    )


@pytest.mark.usefixtures("controller_session")
async def test_mode_unknown_until_controller_reports_it(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test a circuit without reported enable flags is not shown as switched off."""
    fake_controller.withheld = {DAP_HK_HEATING_ENABLED}
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    await wait_for(
        lambda: hass.states.get(ENTITY_ID).attributes.get(ATTR_TEMPERATURE) == 21.0
    )

    state = hass.states.get(ENTITY_ID)
    assert state.state == STATE_UNKNOWN
    assert state.attributes.get(ATTR_HVAC_ACTION) is None

    fake_controller.withheld.clear()

    await wait_for(lambda: hass.states.get(ENTITY_ID).state == HVACMode.HEAT)


@pytest.mark.usefixtures("loaded_entry")
async def test_failed_write_raises_translated_error(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test a write on a connection that just failed reports a clear error."""
    client = mock_config_entry.runtime_data.client
    with (
        patch.object(
            client._ws, "send_str", side_effect=ConnectionResetError("closed")
        ),
        pytest.raises(HomeAssistantError) as err,
    ):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: ENTITY_ID, ATTR_TEMPERATURE: 22.0},
            blocking=True,
        )

    assert err.value.translation_key == "set_value_failed"
