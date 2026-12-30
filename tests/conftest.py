"""Common fixtures for Greenline tests."""

from collections.abc import AsyncGenerator, Generator
from unittest.mock import AsyncMock, PropertyMock, patch

import aiohttp
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.greenline_lwse_v.const import (
    DAP_BACKUP_HEATER_HOURS,
    DAP_COMPRESSOR_HOURS,
    DAP_COMPRESSOR_STARTS,
    DAP_FLOW_RATE,
    DAP_FLOW_TEMPERATURE,
    DAP_HEAT_ENERGY_COOLING,
    DAP_HEAT_ENERGY_HEATING,
    DAP_HEAT_ENERGY_TOTAL,
    DAP_HEAT_ENERGY_WARM_WATER,
    DAP_HEAT_OUTPUT,
    DAP_HEAT_PUMP_STATE,
    DAP_HEATING_MODE,
    DAP_OUTDOOR_TEMPERATURE,
    DAP_RETURN_TEMPERATURE,
    DOMAIN,
    HEATING_CIRCUITS,
    HK_COOLING_ACTIVE,
    HK_COOLING_ENABLED,
    HK_CURRENT_TEMPERATURE,
    HK_HEATING_ACTIVE,
    HK_HEATING_ENABLED,
    HK_TARGET_TEMPERATURE,
    HK_TARGET_TEMPERATURE_REDUCED,
    WARM_WATER_CIRCUITS,
    WW_CURRENT_TEMPERATURE,
    WW_TARGET_TEMPERATURE,
    WW_TARGET_TEMPERATURE_REDUCED,
)
from homeassistant.config_entries import SOURCE_DHCP, ConfigEntryState, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.discovery_flow import DiscoveryKey
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.util.async_ import get_scheduled_timer_handles

from .fake_controller import (
    CONTROLLER_HOST,
    CONTROLLER_NEW_HOST,
    FakeController,
    FakeControllerResolver,
    wait_for,
)

TEST_HOST = CONTROLLER_HOST
TEST_NEW_HOST = CONTROLLER_NEW_HOST
TEST_USERNAME = "homeassistant"
TEST_PASSWORD = "test-password"
TEST_DEVICE_ID = "123456789012345"
OTHER_DEVICE_ID = "999999999999999"
# Invented; Home Assistant passes MAC addresses from DHCP without separators.
TEST_MAC = "020000aabbcc"

HK1, HK2 = HEATING_CIRCUITS[:2]
WW1, WW2 = WARM_WATER_CIRCUITS
DAP_HK_HEATING_ENABLED = HK1.dap(HK_HEATING_ENABLED)
DAP_HK_HEATING_ACTIVE = HK1.dap(HK_HEATING_ACTIVE)
DAP_HK_TARGET_TEMPERATURE = HK1.dap(HK_TARGET_TEMPERATURE)
DAP_HK_TARGET_TEMPERATURE_REDUCED = HK1.dap(HK_TARGET_TEMPERATURE_REDUCED)
DAP_HK_CURRENT_TEMPERATURE = HK1.dap(HK_CURRENT_TEMPERATURE)
DAP_HK_COOLING_ENABLED = HK1.dap(HK_COOLING_ENABLED)
DAP_HK_COOLING_ACTIVE = HK1.dap(HK_COOLING_ACTIVE)
DAP_WW_TARGET_TEMPERATURE = WW1.dap(WW_TARGET_TEMPERATURE)
DAP_WW_TARGET_TEMPERATURE_REDUCED = WW1.dap(WW_TARGET_TEMPERATURE_REDUCED)
DAP_WW_CURRENT_TEMPERATURE = WW1.dap(WW_CURRENT_TEMPERATURE)

TEST_DATA = {
    DAP_HK_HEATING_ENABLED: "1",
    DAP_HK_HEATING_ACTIVE: "1",
    DAP_HK_TARGET_TEMPERATURE: "21.0",
    DAP_HK_TARGET_TEMPERATURE_REDUCED: "17.0",
    DAP_HK_CURRENT_TEMPERATURE: "20.5",
    DAP_HK_COOLING_ENABLED: "0",
    DAP_HK_COOLING_ACTIVE: "0",
    DAP_WW_TARGET_TEMPERATURE: "48.0",
    DAP_WW_TARGET_TEMPERATURE_REDUCED: "35.0",
    DAP_WW_CURRENT_TEMPERATURE: "47.2",
    # Values recorded from a controller while heating warm water.
    DAP_HEAT_PUMP_STATE: "15",
    DAP_HEATING_MODE: "4",
    DAP_HEAT_OUTPUT: "13244",
    DAP_FLOW_RATE: "29.2",
    DAP_HEAT_ENERGY_TOTAL: "96508",
    DAP_HEAT_ENERGY_HEATING[0]: "19710",
    DAP_HEAT_ENERGY_HEATING[1]: "53069",
    DAP_HEAT_ENERGY_HEATING[2]: "5286",
    DAP_HEAT_ENERGY_WARM_WATER[1]: "19664",
    DAP_HEAT_ENERGY_WARM_WATER[2]: "2048",
    DAP_HEAT_ENERGY_COOLING: "384",
    DAP_OUTDOOR_TEMPERATURE: "7.3",
    DAP_FLOW_TEMPERATURE: "54.2",
    DAP_RETURN_TEMPERATURE: "48.2",
    DAP_COMPRESSOR_STARTS: "12540",
    DAP_COMPRESSOR_HOURS: "10235",
    DAP_BACKUP_HEATER_HOURS: "218",
}


async def discover(
    hass: HomeAssistant, host: str = TEST_HOST, mac: str = TEST_MAC
) -> ConfigFlowResult:
    """Start a flow as the DHCP integration does for a matching device."""
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_DHCP,
            "discovery_key": DiscoveryKey(domain="dhcp", key=mac, version=1),
        },
        data=DhcpServiceInfo(ip=host, hostname="knv", macaddress=mac),
    )


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: object) -> None:
    """Enable loading the integration from custom_components in every test."""


@pytest.fixture
async def mock_setup_entry(hass: HomeAssistant) -> AsyncGenerator[AsyncMock]:
    """Override setting up and unloading entries created by config flow tests.

    The entries are unloaded while the override is active; otherwise the test
    harness would unload them with the real unload function, which expects a
    connection that a mocked setup never created.
    """
    with (
        patch(
            "custom_components.greenline_lwse_v.async_setup_entry", return_value=True
        ) as mock_setup,
        patch(
            "custom_components.greenline_lwse_v.async_unload_entry", return_value=True
        ),
    ):
        yield mock_setup
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state is ConfigEntryState.LOADED:
                await hass.config_entries.async_unload(entry.entry_id)


@pytest.fixture
def entity_registry_enabled_by_default() -> Generator[None]:
    """Create entities that are disabled by default as enabled."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a Greenline mock config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_DEVICE_ID,
        data={
            CONF_HOST: TEST_HOST,
            CONF_USERNAME: TEST_USERNAME,
            CONF_PASSWORD: TEST_PASSWORD,
        },
    )


@pytest.fixture
async def fake_controller(socket_enabled: None) -> AsyncGenerator[FakeController]:
    """Run a fake controller on a local socket."""
    controller = FakeController(
        serial=TEST_DEVICE_ID,
        username=TEST_USERNAME,
        password=TEST_PASSWORD,
        values=TEST_DATA,
    )
    await controller.start()
    yield controller
    await controller.stop()


@pytest.fixture
async def controller_session(
    hass: HomeAssistant, fake_controller: FakeController
) -> AsyncGenerator[aiohttp.ClientSession]:
    """Route the integration's HTTP and WebSocket traffic to the fake controller.

    Reconnect, login, and value retry delays are shortened so recovery scenarios
    run quickly.
    """
    session = aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=FakeControllerResolver(fake_controller))
    )
    with (
        patch(
            "custom_components.greenline_lwse_v.coordinator.async_get_clientsession",
            return_value=session,
        ),
        patch(
            "custom_components.greenline_lwse_v.config_flow.async_get_clientsession",
            return_value=session,
        ),
        patch(
            "custom_components.greenline_lwse_v.config_flow.DISCOVERY_RETRY_DELAYS",
            (0.05, 0.1),
        ),
        patch("custom_components.greenline_lwse_v.api.RECONNECT_DELAY", 0.05),
        patch("custom_components.greenline_lwse_v.api.RESPONSE_TIMEOUT", 1),
        patch("custom_components.greenline_lwse_v.api.VALUE_RETRY_DELAY", 0.05),
        patch("custom_components.greenline_lwse_v.api.VALUE_RETRY_MAX_DELAY", 0.2),
    ):
        yield session
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state is ConfigEntryState.LOADED:
                await hass.config_entries.async_unload(entry.entry_id)
    await session.close()
    _cancel_closed_websocket_heartbeats(hass)


def _cancel_closed_websocket_heartbeats(hass: HomeAssistant) -> None:
    """Cancel heartbeat timers that aiohttp re-arms after a WebSocket closed.

    aiohttp 3.14 reschedules the heartbeat when the peer's close frame arrives
    during close(). The timer is harmless (its ping on the closed socket is
    ignored), but would fail the lingering-timer check. Heartbeats of WebSockets
    that are still open are left alone, so real leaks are still reported.
    """
    for handle in get_scheduled_timer_handles(hass.loop):
        websocket = getattr(handle._callback, "__self__", None)
        if isinstance(websocket, aiohttp.ClientWebSocketResponse) and websocket.closed:
            handle.cancel()


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_controller: FakeController,
    controller_session: aiohttp.ClientSession,
) -> MockConfigEntry:
    """Set up the integration against the fake controller with all values received.

    Data points of circuits the controller does not have never get a value.
    """
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry.runtime_data
    subscriptions = coordinator.client.subscriptions & fake_controller.values.keys()
    assert subscriptions
    await wait_for(lambda: subscriptions <= coordinator.data.keys())
    await hass.async_block_till_done()
    return mock_config_entry
