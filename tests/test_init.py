"""Test Greenline LWSE-V setup, unload, and connection recovery."""

from collections.abc import Iterable
from datetime import timedelta
import logging
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.greenline_lwse_v.api import GreenlineLWSEConnectionError
from custom_components.greenline_lwse_v.const import (
    DAP_FLOW_RATE,
    DAP_HEAT_ENERGY_HEATING,
    DAP_HEAT_ENERGY_TOTAL,
    DAP_HEAT_OUTPUT,
    DAP_HEAT_PUMP_STATE,
    DAP_HEATING_MODE,
    DAP_OUTDOOR_TEMPERATURE,
    DOMAIN,
    HEATING_CIRCUITS,
    HK_COOLING_ACTIVE,
    HK_COOLING_ENABLED,
    HK_CURRENT_TEMPERATURE,
    HK_HEATING_ACTIVE,
    HK_HEATING_ENABLED,
    HK_TARGET_TEMPERATURE,
    HK_TARGET_TEMPERATURE_REDUCED,
    WW_CURRENT_TEMPERATURE,
    WW_TARGET_TEMPERATURE,
    WW_TARGET_TEMPERATURE_REDUCED,
)
from homeassistant.components.homeassistant import SERVICE_UPDATE_ENTITY
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.config_entries import (
    RELOAD_AFTER_UPDATE_DELAY,
    SOURCE_REAUTH,
    ConfigEntryState,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import DOMAIN as HA_DOMAIN, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from .conftest import (
    DAP_HK_COOLING_ACTIVE,
    DAP_HK_COOLING_ENABLED,
    DAP_HK_CURRENT_TEMPERATURE,
    DAP_HK_HEATING_ACTIVE,
    DAP_HK_HEATING_ENABLED,
    DAP_HK_TARGET_TEMPERATURE,
    DAP_HK_TARGET_TEMPERATURE_REDUCED,
    DAP_WW_CURRENT_TEMPERATURE,
    DAP_WW_TARGET_TEMPERATURE,
    DAP_WW_TARGET_TEMPERATURE_REDUCED,
    HK2,
    TEST_DEVICE_ID,
    TEST_HOST,
    WW1,
    WW2,
)
from .fake_controller import FakeController, wait_for

CLIMATE = "climate.greenline_heating_circuit_1"
WARM_WATER = "sensor.greenline_warm_water_1_temperature"


def _wrong_device_issue(
    hass: HomeAssistant, entry: MockConfigEntry
) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"wrong_device_{entry.entry_id}")


def _reauth_in_progress(hass: HomeAssistant) -> bool:
    return any(
        flow["context"]["source"] == SOURCE_REAUTH
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    )


async def test_setup_and_unload(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test setup registers the controller and unload closes its connection."""
    assert loaded_entry.state is ConfigEntryState.LOADED
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, TEST_DEVICE_ID), loaded_entry.entry_id
    )
    assert device is not None
    assert device.serial_number == TEST_DEVICE_ID
    assert device.configuration_url == f"http://{TEST_HOST}"
    assert (device.name, device.manufacturer, device.model) == (
        "Greenline",
        "NIBE (KNV)",
        "Greenline (MControl2 controller)",
    )
    assert fake_controller.connection_count == 1

    await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert loaded_entry.state is ConfigEntryState.NOT_LOADED
    await wait_for(lambda: fake_controller.connection_count == 0)
    assert fake_controller.login_count == 1


@pytest.mark.usefixtures("controller_session")
async def test_failed_setup_closes_the_connection(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test no connection is left open if setup fails after connecting."""
    mock_config_entry.add_to_hass(hass)
    with patch.object(
        hass.config_entries,
        "async_forward_entry_setups",
        side_effect=ConfigEntryNotReady,
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert fake_controller.login_count == 1
    await wait_for(lambda: fake_controller.connection_count == 0)


@pytest.mark.usefixtures("controller_session")
async def test_setup_retries_until_controller_is_online(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test Home Assistant starting before the heat pump controller."""
    await fake_controller.stop()
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY

    await fake_controller.start()
    await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    await wait_for(lambda: hass.states.get(WARM_WATER).state == "47.2")


@pytest.mark.usefixtures("controller_session")
async def test_setup_with_changed_password_starts_reauth(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test setup after the controller password was changed."""
    fake_controller.password = "changed-on-controller"
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    assert _reauth_in_progress(hass)


@pytest.mark.usefixtures("controller_session")
async def test_setup_rejects_a_different_controller(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test another controller at the address is recognized without logging in."""
    fake_controller.serial = "999999999999999"
    fake_controller.password = "password-of-the-other-controller"
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    assert _wrong_device_issue(hass, mock_config_entry) is not None
    assert not _reauth_in_progress(hass)
    assert fake_controller.login_count == 0
    assert not fake_controller.commands("login")
    await wait_for(lambda: fake_controller.connection_count == 0)


@pytest.mark.usefixtures("controller_session")
async def test_reconfigure_recovers_from_a_different_controller(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test Reconfigure with the right controller loads an entry that was rejected."""
    fake_controller.serial = "999999999999999"
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR

    # The user enters the address of the original controller.
    fake_controller.serial = TEST_DEVICE_ID
    result = await mock_config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(mock_config_entry.data)
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _wrong_device_issue(hass, mock_config_entry) is None
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_different_controller_at_runtime_creates_repair_issue(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test the issue exists while another controller answers at the address."""
    assert _wrong_device_issue(hass, loaded_entry) is None
    fake_controller.serial = "999999999999999"
    await fake_controller.drop_connections()

    await wait_for(lambda: _wrong_device_issue(hass, loaded_entry) is not None)
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE

    fake_controller.serial = TEST_DEVICE_ID
    await wait_for(lambda: hass.states.get(CLIMATE).state == "heat")
    assert _wrong_device_issue(hass, loaded_entry) is None


@pytest.mark.usefixtures("controller_session")
async def test_removing_the_entry_removes_the_repair_issue(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test no issue is left behind for a deleted entry."""
    fake_controller.serial = "999999999999999"
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert _wrong_device_issue(hass, mock_config_entry) is not None

    await hass.config_entries.async_remove(mock_config_entry.entry_id)

    assert _wrong_device_issue(hass, mock_config_entry) is None


@pytest.mark.usefixtures("controller_session", "entity_registry_enabled_by_default")
async def test_values_withheld_on_startup_are_filled_in(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test values the controller does not send on subscription are not lost.

    Values such as the heating mode rarely change, so without asking again they
    would stay unknown until the next change, possibly for days.
    """
    heating_mode = "sensor.greenline_heating_mode"
    warm_water_reduced = "number.greenline_warm_water_1_reduced_temperature"
    fake_controller.withheld = {DAP_HEATING_MODE, DAP_WW_TARGET_TEMPERATURE_REDUCED}
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    await wait_for(lambda: hass.states.get(WARM_WATER).state == "47.2")
    assert hass.states.get(heating_mode).state == STATE_UNKNOWN
    assert hass.states.get(warm_water_reduced).state == STATE_UNKNOWN

    fake_controller.withheld.clear()

    await wait_for(lambda: hass.states.get(heating_mode).state == "automatic")
    assert hass.states.get(warm_water_reduced).state == "35.0"


async def test_entities_unavailable_while_controller_is_off(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    fake_controller: FakeController,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a controller power cycle marks entities unavailable, then recovers."""
    coordinator = loaded_entry.runtime_data
    caplog.clear()
    fake_controller.received.clear()
    await fake_controller.stop()
    await wait_for(lambda: hass.states.get(CLIMATE).state == STATE_UNAVAILABLE)
    assert hass.states.get(WARM_WATER).state == STATE_UNAVAILABLE
    # The first reconnect attempt fails with another error than the lost connection.
    first_error = coordinator.last_exception
    await wait_for(lambda: coordinator.last_exception is not first_error)

    fake_controller.values[DAP_WW_CURRENT_TEMPERATURE] = "45.0"
    await fake_controller.start()

    await wait_for(lambda: hass.states.get(WARM_WATER).state == "45.0")
    assert hass.states.get(CLIMATE).state == "heat"
    # Slow machines may repeat subscriptions, so only compare which ones were sent.
    resubscribed = {cmd["dap"] for cmd in fake_controller.commands("addHotlink")}
    assert resubscribed == coordinator.client.subscriptions
    # The outage is logged once and the recovery once, both without alarming users.
    assert [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.name.startswith("custom_components.greenline_lwse_v")
        and record.levelno >= logging.INFO
    ] == [
        (
            "INFO",
            (
                "Connection to the Greenline controller lost: "
                "Connection to the device was closed"
            ),
        ),
        ("INFO", "Connection to the Greenline controller restored"),
    ]


async def test_entities_stay_unavailable_until_login_is_accepted(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test an open connection without a login neither restores nor accepts values."""
    coordinator = loaded_entry.runtime_data
    fake_controller.answer_login = False
    await fake_controller.drop_connections()
    await wait_for(lambda: len(fake_controller.commands("login")) == 2)

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE
    with pytest.raises(GreenlineLWSEConnectionError):
        await coordinator.client.async_set_value(DAP_WW_CURRENT_TEMPERATURE, "45.0")
    assert not fake_controller.commands("setVMValue")

    fake_controller.answer_login = True
    await wait_for(lambda: hass.states.get(CLIMATE).state == "heat")


@pytest.mark.usefixtures("loaded_entry")
async def test_password_change_at_runtime_starts_reauth(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test changed credentials during operation ask the user to reauthenticate."""
    fake_controller.password = "changed-on-controller"

    await fake_controller.drop_connections()

    await wait_for(lambda: _reauth_in_progress(hass))
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE
    assert fake_controller.login_count == 2


async def test_setup_removes_replaced_sensor(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    controller_session: aiohttp.ClientSession,
) -> None:
    """Test the former warm-water target sensor is removed from the registry."""
    mock_config_entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    old_sensor = entity_registry.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        f"{TEST_DEVICE_ID}_warm_water_target_temperature",
        config_entry=mock_config_entry,
    )

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert entity_registry.async_get(old_sensor.entity_id) is None
    assert entity_registry.async_get_entity_id(
        Platform.NUMBER, DOMAIN, f"{TEST_DEVICE_ID}_warm_water_target_temperature"
    )


@pytest.mark.usefixtures("loaded_entry")
async def test_only_enabled_entities_are_subscribed(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test the controller only receives subscriptions for enabled entities."""
    assert {cmd["dap"] for cmd in fake_controller.commands("addHotlink")} == {
        DAP_HK_HEATING_ENABLED,
        DAP_HK_HEATING_ACTIVE,
        DAP_HK_TARGET_TEMPERATURE,
        DAP_HK_CURRENT_TEMPERATURE,
        DAP_HK_COOLING_ENABLED,
        DAP_HK_COOLING_ACTIVE,
        DAP_HK_TARGET_TEMPERATURE_REDUCED,
        DAP_WW_TARGET_TEMPERATURE,
        DAP_WW_TARGET_TEMPERATURE_REDUCED,
        DAP_WW_CURRENT_TEMPERATURE,
        DAP_HEAT_PUMP_STATE,
        DAP_HEAT_OUTPUT,
    }
    registry = er.async_get(hass)
    for name in (
        "heating_mode",
        "outdoor_temperature",
        "flow_temperature",
        "return_temperature",
        "heat_energy",
        "heat_energy_heating",
        "heat_energy_warm_water_1",
        "heat_energy_warm_water_2",
        "heat_energy_cooling",
        "flow_rate",
        "compressor_starts",
        "compressor_operating_hours",
        "backup_heater_operating_hours",
    ):
        entry = registry.async_get(f"sensor.greenline_{name}")
        assert entry is not None, name
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entry.entity_id) is None


async def test_enabling_entities_subscribes_after_reload(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test enabling entities subscribes their data points on the automatic reload."""
    registry = er.async_get(hass)
    for name in ("outdoor_temperature", "heat_energy_heating"):
        registry.async_update_entity(f"sensor.greenline_{name}", disabled_by=None)
    assert DAP_OUTDOOR_TEMPERATURE not in loaded_entry.runtime_data.client.subscriptions

    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=RELOAD_AFTER_UPDATE_DELAY + 1)
    )
    await hass.async_block_till_done()

    await wait_for(
        lambda: (
            (state := hass.states.get("sensor.greenline_outdoor_temperature"))
            is not None
            and state.state == "7.3"
        )
    )
    assert hass.states.get("sensor.greenline_heat_energy_heating").state == "78065"
    subscriptions = loaded_entry.runtime_data.client.subscriptions
    assert {DAP_OUTDOOR_TEMPERATURE, *DAP_HEAT_ENERGY_HEATING} <= subscriptions
    assert not {DAP_HEAT_ENERGY_TOTAL, DAP_FLOW_RATE} & subscriptions


def _states(hass: HomeAssistant, entity_ids: Iterable[str]) -> dict[str, str | None]:
    return {
        entity_id: state.state if (state := hass.states.get(entity_id)) else None
        for entity_id in entity_ids
    }


def _disabled_by(
    hass: HomeAssistant, entity_id: str
) -> er.RegistryEntryDisabler | None:
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None, entity_id
    return entry.disabled_by


@pytest.mark.usefixtures("controller_session")
async def test_detected_circuits_are_enabled_by_default(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test a controller with heating circuit 3 and warm water 2 only.

    The entities of these circuits are enabled and controllable; those of the
    unused circuits, including circuit 1, are disabled and not subscribed.
    """
    hk3 = HEATING_CIRCUITS[2]
    fake_controller.circuits = [(100, 3), (101, 2)]
    fake_controller.values = {
        dap: value
        for dap, value in fake_controller.values.items()
        if not dap.startswith(("1.100.1.", "1.101.1."))
    } | {
        hk3.dap(HK_HEATING_ENABLED): "1",
        hk3.dap(HK_HEATING_ACTIVE): "0",
        hk3.dap(HK_TARGET_TEMPERATURE): "20.0",
        hk3.dap(HK_TARGET_TEMPERATURE_REDUCED): "16.0",
        hk3.dap(HK_CURRENT_TEMPERATURE): "19.5",
        hk3.dap(HK_COOLING_ENABLED): "0",
        hk3.dap(HK_COOLING_ACTIVE): "0",
        WW2.dap(WW_TARGET_TEMPERATURE): "52.0",
        WW2.dap(WW_TARGET_TEMPERATURE_REDUCED): "40.0",
        WW2.dap(WW_CURRENT_TEMPERATURE): "50.5",
    }
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    prefix = "greenline"
    ww2_target = f"number.{prefix}_warm_water_2_target_temperature"
    expected = {
        f"climate.{prefix}_heating_circuit_3": "heat",
        f"number.{prefix}_heating_circuit_3_reduced_room_temperature": "16.0",
        ww2_target: "52.0",
        f"number.{prefix}_warm_water_2_reduced_temperature": "40.0",
        f"sensor.{prefix}_warm_water_2_temperature": "50.5",
    }
    await wait_for(lambda: _states(hass, expected) == expected)
    for disabled in (
        CLIMATE,
        f"climate.{prefix}_heating_circuit_2",
        f"climate.{prefix}_heating_circuit_6",
        f"number.{prefix}_warm_water_1_target_temperature",
        WARM_WATER,
        # Heat energy sensors stay disabled by default, also for detected circuits.
        f"sensor.{prefix}_heat_energy_warm_water_2",
    ):
        assert _disabled_by(hass, disabled) is er.RegistryEntryDisabler.INTEGRATION
    assert (
        er.async_get(hass).async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{TEST_DEVICE_ID}_heat_energy_warm_water_2"
        )
        == f"sensor.{prefix}_heat_energy_warm_water_2"
    )
    subscriptions = mock_config_entry.runtime_data.client.subscriptions
    assert not {
        dap for dap in subscriptions if dap.startswith(("1.100.1.", "1.101.1."))
    }

    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: ww2_target, ATTR_VALUE: 55},
        blocking=True,
    )

    await wait_for(lambda: hass.states.get(ww2_target).state == "55.0")
    assert fake_controller.commands("setVMValue") == [
        {"dap": WW2.dap(WW_TARGET_TEMPERATURE), "value": "55.0"}
    ]


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param({"answer_list_functions": False}, id="unanswered"),
        pytest.param({"rejected_lists": {1, 2}}, id="rejected"),
        pytest.param({"circuits": []}, id="empty"),
        pytest.param({"circuits": [(102, 1)]}, id="unknown-kind"),
    ],
)
@pytest.mark.usefixtures("controller_session")
async def test_failed_circuit_detection_enables_first_circuits(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
    caplog: pytest.LogCaptureFixture,
    failure: dict[str, Any],
) -> None:
    """Test circuit 1 of each kind is enabled if the controller reports none."""
    fake_controller.circuits = [(101, 2)]
    for name, value in failure.items():
        setattr(fake_controller, name, value)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert "Could not detect the heating circuits" in caplog.text
    assert "Could not detect the warm-water circuits" in caplog.text
    expected = {CLIMATE: "heat", WARM_WATER: "47.2"}
    await wait_for(lambda: _states(hass, expected) == expected)
    assert (
        _disabled_by(hass, "sensor.greenline_warm_water_2_temperature")
        is er.RegistryEntryDisabler.INTEGRATION
    )


@pytest.mark.usefixtures("controller_session")
async def test_failed_list_falls_back_only_for_its_kind(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test a rejected warm-water list keeps the detected heating circuits."""
    fake_controller.circuits = [(100, 2), (101, 2)]
    fake_controller.rejected_lists = {2}
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.runtime_data.circuits == {HK2, WW1}
    assert _disabled_by(hass, CLIMATE) is er.RegistryEntryDisabler.INTEGRATION
    assert _disabled_by(hass, "climate.greenline_heating_circuit_2") is None
    assert _disabled_by(hass, WARM_WATER) is None


async def test_refresh_request_keeps_the_single_connection(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    fake_controller: FakeController,
) -> None:
    """Test homeassistant.update_entity does not open another connection.

    Values are pushed, so a refresh has nothing to fetch; while the controller
    is off, it keeps the entities unavailable until the client reconnects.
    """
    await async_setup_component(hass, HA_DOMAIN, {})
    update = {ATTR_ENTITY_ID: [CLIMATE]}

    await hass.services.async_call(
        HA_DOMAIN, SERVICE_UPDATE_ENTITY, update, blocking=True
    )

    assert hass.states.get(CLIMATE).state == "heat"
    assert fake_controller.connection_count == 1
    assert fake_controller.login_count == 1
    assert len(fake_controller.commands("getListFunctions")) == 2

    await fake_controller.stop()
    await wait_for(lambda: hass.states.get(CLIMATE).state == STATE_UNAVAILABLE)
    coordinator = loaded_entry.runtime_data
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE

    await fake_controller.start()
    await wait_for(lambda: hass.states.get(CLIMATE).state == "heat")
    assert fake_controller.connection_count == 1
    assert fake_controller.login_count == 2


async def test_upgrade_keeps_entities_of_first_circuits(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    controller_session: aiohttp.ClientSession,
) -> None:
    """Test entities created before 0.7.0 keep their entity IDs on the renamed device."""
    mock_config_entry.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    device = device_registry.async_get_or_create(
        config_entry_id=mock_config_entry.entry_id,
        identifiers={(DOMAIN, TEST_DEVICE_ID)},
        manufacturer="NIBE",
        model="Greenline LWSE-V",
        name="Greenline LWSE-V",
    )
    entity_registry = er.async_get(hass)
    # Entity ID: platform, unique ID suffix, and expected state.
    legacy = {
        "climate.greenline_lwse_v": (Platform.CLIMATE, "hk1", "heat"),
        "number.greenline_lwse_v_reduced_room_temperature": (
            Platform.NUMBER,
            "hk1_reduced_temperature",
            "17.0",
        ),
        "number.greenline_lwse_v_warm_water_target_temperature": (
            Platform.NUMBER,
            "warm_water_target_temperature",
            "48.0",
        ),
        "number.greenline_lwse_v_warm_water_reduced_temperature": (
            Platform.NUMBER,
            "warm_water_reduced_temperature",
            "35.0",
        ),
        "sensor.greenline_lwse_v_warm_water_temperature": (
            Platform.SENSOR,
            "warm_water_temperature",
            "47.2",
        ),
        "sensor.greenline_lwse_v_heat_energy_warm_water": (
            Platform.SENSOR,
            "heat_energy_warm_water",
            "19664",
        ),
    }
    for entity_id, (platform, key, _) in legacy.items():
        entity_registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{TEST_DEVICE_ID}_{key}",
            suggested_object_id=entity_id.split(".")[1],
            config_entry=mock_config_entry,
        )

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    expected = {entity_id: state for entity_id, (_, _, state) in legacy.items()}
    await wait_for(lambda: _states(hass, expected) == expected)
    assert hass.states.get(CLIMATE) is None
    # The device is renamed in place, so the default friendly names follow.
    device = device_registry.async_get(device.id)
    assert device is not None
    assert (device.name, device.model) == (
        "Greenline",
        "Greenline (MControl2 controller)",
    )
    climate = hass.states.get("climate.greenline_lwse_v")
    assert climate is not None
    assert climate.attributes["friendly_name"] == "Greenline Heating circuit 1"
    heat_energy = hass.states.get("sensor.greenline_lwse_v_heat_energy_warm_water")
    assert heat_energy is not None
    assert (
        heat_energy.attributes["friendly_name"] == "Greenline Heat energy warm water 1"
    )
