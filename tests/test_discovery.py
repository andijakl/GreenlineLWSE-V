"""Test DHCP discovery of the Greenline controller against a fake controller."""

from collections.abc import Generator
import importlib
from ipaddress import ip_address
import sys
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.greenline_lwse_v.config_flow import validate_input
from custom_components.greenline_lwse_v.const import DOMAIN
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.loader import async_get_dhcp

from .conftest import (
    OTHER_DEVICE_ID,
    TEST_DEVICE_ID,
    TEST_HOST,
    TEST_MAC,
    TEST_NEW_HOST,
    TEST_PASSWORD,
    TEST_USERNAME,
    discover,
)
from .fake_controller import FakeController, wait_for

CREDENTIALS = {CONF_USERNAME: TEST_USERNAME, CONF_PASSWORD: TEST_PASSWORD}
ENTRY_DATA = {CONF_HOST: TEST_HOST, **CREDENTIALS}

pytestmark = pytest.mark.usefixtures("controller_session")


async def test_new_controller(
    hass: HomeAssistant, fake_controller: FakeController, mock_setup_entry: AsyncMock
) -> None:
    """Test a new controller only gets the credentials the user submits."""
    result = await discover(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["description_placeholders"] == {"host": TEST_HOST}
    assert set(result["data_schema"].schema) == {CONF_USERNAME, CONF_PASSWORD}
    # Neither a login nor a connection to the WebSocket was attempted.
    assert fake_controller.handshake_count == 0

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**CREDENTIALS, CONF_PASSWORD: "wrong-password"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["errors"] == {"base": "invalid_auth"}
    assert result["description_placeholders"] == {"host": TEST_HOST}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "NIBE Greenline"
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == TEST_DEVICE_ID
    assert mock_setup_entry.call_count == 1
    await wait_for(lambda: fake_controller.connection_count == 0)


@pytest.mark.parametrize(
    ("status", "body"),
    [
        pytest.param(404, "Not found", id="no-serial-page"),
        pytest.param(200, "", id="empty"),
        pytest.param(200, "<html><body>Login</body></html>", id="web-page"),
        pytest.param(200, "OK", id="short-text"),
        pytest.param(200, "404", id="short-number"),
    ],
)
async def test_different_device(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
    status: int,
    body: str,
) -> None:
    """Test a device that is not a Greenline controller is ignored."""
    mock_config_entry.add_to_hass(hass)
    fake_controller.serial_status = status
    fake_controller.serial = body

    result = await discover(hass, TEST_NEW_HOST)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
    assert mock_config_entry.data == ENTRY_DATA
    assert fake_controller.handshake_count == 0


async def test_unreachable(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test an address that does not answer never replaces the configured one."""
    mock_config_entry.add_to_hass(hass)
    await fake_controller.stop()

    result = await discover(hass, TEST_NEW_HOST)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
    assert mock_config_entry.data == ENTRY_DATA


async def test_controller_still_starting(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
    mock_setup_entry: AsyncMock,
) -> None:
    """Test the new address is found although the controller cannot answer yet.

    Home Assistant reports a device once, when it requests its address.
    """
    mock_config_entry.add_to_hass(hass)
    fake_controller.serial_status = 503

    flow = hass.async_create_task(discover(hass, TEST_NEW_HOST))
    await wait_for(lambda: fake_controller.serial_requests == 1)
    assert mock_config_entry.data == ENTRY_DATA
    fake_controller.serial_status = 200
    result = await flow
    await hass.async_block_till_done()

    assert result["reason"] == "already_configured"
    assert mock_config_entry.data == {**ENTRY_DATA, CONF_HOST: TEST_NEW_HOST}
    assert mock_setup_entry.call_count == 1


async def test_second_controller(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
    mock_setup_entry: AsyncMock,
) -> None:
    """Test another Greenline controller is offered and leaves the entry alone."""
    mock_config_entry.add_to_hass(hass)
    fake_controller.serial = OTHER_DEVICE_ID

    result = await discover(hass, TEST_NEW_HOST)

    assert result["type"] is FlowResultType.FORM
    assert mock_config_entry.data == ENTRY_DATA
    assert fake_controller.handshake_count == 0
    assert mock_setup_entry.call_count == 0


async def test_controller_replaced_before_submit(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test the credentials are not sent if another controller answers by then."""
    result = await discover(hass)
    fake_controller.serial = OTHER_DEVICE_ID

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert not fake_controller.commands("login")
    await wait_for(lambda: fake_controller.connection_count == 0)


async def test_configured_at_same_address(
    hass: HomeAssistant, fake_controller: FakeController, loaded_entry: MockConfigEntry
) -> None:
    """Test rediscovery without a change does not interrupt the connection."""
    result = await discover(hass)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert loaded_entry.data == ENTRY_DATA
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert fake_controller.login_count == 1


async def test_configured_at_new_address(
    hass: HomeAssistant, fake_controller: FakeController, loaded_entry: MockConfigEntry
) -> None:
    """Test a new address is stored and used; the MAC address is registered."""
    device_registry = dr.async_get(hass)
    identifier = (DOMAIN, TEST_DEVICE_ID)
    device = device_registry.async_get_device_by_identifier(
        identifier, loaded_entry.entry_id
    )
    assert device is not None
    assert device.connections == set()

    result = await discover(hass, TEST_NEW_HOST)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert loaded_entry.data == {**ENTRY_DATA, CONF_HOST: TEST_NEW_HOST}
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert fake_controller.login_count == 2
    device = device_registry.async_get_device_by_identifier(
        identifier, loaded_entry.entry_id
    )
    assert device is not None
    assert device.configuration_url == f"http://{TEST_NEW_HOST}"
    assert device.connections == {(dr.CONNECTION_NETWORK_MAC, dr.format_mac(TEST_MAC))}


@pytest.mark.parametrize("online", [True, False], ids=["wrong-device", "offline"])
async def test_new_address_recovers_failed_setup(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
    online: bool,
) -> None:
    """Test discovery repairs an entry whose old address no longer works."""
    if online:
        fake_controller.serial = OTHER_DEVICE_ID
    else:
        await fake_controller.stop()
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is (
        ConfigEntryState.SETUP_ERROR if online else ConfigEntryState.SETUP_RETRY
    )

    fake_controller.serial = TEST_DEVICE_ID
    if not online:
        await fake_controller.start()
    await discover(hass, TEST_NEW_HOST)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.data[CONF_HOST] == TEST_NEW_HOST
    assert not ir.async_get(hass).issues


async def test_same_address_recovers_from_a_different_controller(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test the entry loads once the right controller is back at its address."""
    fake_controller.serial = OTHER_DEVICE_ID
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR

    fake_controller.serial = TEST_DEVICE_ID
    await discover(hass)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.data == ENTRY_DATA
    assert not ir.async_get(hass).issues


async def test_same_address_keeps_reauth_open(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test rediscovery does not close a reauthentication dialog."""
    fake_controller.password = "new-password"
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    (reauth,) = hass.config_entries.flow.async_progress()

    await discover(hass)
    await hass.async_block_till_done()

    (still_open,) = hass.config_entries.flow.async_progress()
    assert still_open["flow_id"] == reauth["flow_id"]
    assert fake_controller.login_count == 1


async def test_ignored_controller(
    hass: HomeAssistant, fake_controller: FakeController, mock_setup_entry: AsyncMock
) -> None:
    """Test an ignored controller stays ignored, but can be added manually."""
    result = await discover(hass)
    await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_IGNORE},
        data={"unique_id": TEST_DEVICE_ID, "title": "Ignored"},
    )
    assert not hass.config_entries.flow.async_progress()

    result = await discover(hass, TEST_NEW_HOST)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_setup_entry.call_count == 0

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=ENTRY_DATA
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await wait_for(lambda: fake_controller.connection_count == 0)


@pytest.mark.usefixtures("mock_setup_entry")
async def test_manual_setup_during_discovery(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test manual setup works while a discovery is open, and ends the discovery."""
    await discover(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert len(hass.config_entries.flow.async_progress()) == 2
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert not hass.config_entries.flow.async_progress()
    await wait_for(lambda: fake_controller.connection_count == 0)


async def test_new_address_replaces_open_discovery(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test an unused discovery is replaced when the controller moves."""
    outdated = await discover(hass)

    current = await discover(hass, TEST_NEW_HOST)

    assert current["type"] is FlowResultType.FORM
    assert current["description_placeholders"] == {"host": TEST_NEW_HOST}
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["flow_id"] == current["flow_id"] != outdated["flow_id"]

    # The same address again does not close the form.
    result = await discover(hass, TEST_NEW_HOST)
    assert result["reason"] == "already_in_progress"

    # A form the user already submitted stays open.
    await hass.config_entries.flow.async_configure(
        current["flow_id"], {**CREDENTIALS, CONF_PASSWORD: "wrong-password"}
    )
    result = await discover(hass)
    assert result["reason"] == "already_in_progress"
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["flow_id"] == current["flow_id"]
    await wait_for(lambda: fake_controller.connection_count == 0)


@pytest.mark.usefixtures("mock_setup_entry")
async def test_manual_setup_completed_during_discovery_login(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test no second entry is created if the manual form was faster."""
    flows = hass.config_entries.flow
    discovery = await discover(hass)
    manual = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})

    async def validate_after_manual_setup(
        hass: HomeAssistant, data: dict[str, Any], serial: str | None = None
    ) -> str:
        if serial is not None:  # Only the discovery knows the serial in advance.
            result = await flows.async_configure(manual["flow_id"], ENTRY_DATA)
            assert result["type"] is FlowResultType.CREATE_ENTRY
        return await validate_input(hass, data, serial)

    with patch(
        "custom_components.greenline_lwse_v.config_flow.validate_input",
        validate_after_manual_setup,
    ):
        result = await flows.async_configure(discovery["flow_id"], CREDENTIALS)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.source == SOURCE_USER
    await wait_for(lambda: fake_controller.connection_count == 0)


@pytest.mark.usefixtures("mock_setup_entry")
async def test_discovery_completed_during_manual_setup(
    hass: HomeAssistant, fake_controller: FakeController
) -> None:
    """Test an open manual form cannot add a controller added through discovery."""
    manual = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    discovery = await discover(hass)
    result = await hass.config_entries.flow.async_configure(
        discovery["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    result = await hass.config_entries.flow.async_configure(
        manual["flow_id"], ENTRY_DATA
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    await wait_for(lambda: fake_controller.connection_count == 0)


async def test_new_address_during_reauth(
    hass: HomeAssistant,
    fake_controller: FakeController,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test the reauthentication opened after an address update can be completed."""
    fake_controller.password = "new-password"
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR

    result = await discover(hass, TEST_NEW_HOST)
    await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data[CONF_HOST] == TEST_NEW_HOST

    (reauth,) = hass.config_entries.flow.async_progress()
    new_data = {**ENTRY_DATA, CONF_HOST: TEST_NEW_HOST, CONF_PASSWORD: "new-password"}
    result = await hass.config_entries.flow.async_configure(reauth["flow_id"], new_data)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data == new_data
    assert mock_config_entry.state is ConfigEntryState.LOADED


async def test_new_address_during_reconfigure(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Test an open reconfigure dialog does not block an address update."""
    reconfigure = await loaded_entry.start_reconfigure_flow(hass)

    result = await discover(hass, TEST_NEW_HOST)
    await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    assert loaded_entry.data[CONF_HOST] == TEST_NEW_HOST

    result = await hass.config_entries.flow.async_configure(
        reconfigure["flow_id"], ENTRY_DATA
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data == ENTRY_DATA
    assert loaded_entry.state is ConfigEntryState.LOADED


@pytest.fixture
def dhcp_integration() -> Generator[ModuleType]:
    """Import Home Assistant's DHCP integration without its packet capture.

    Its requirements are not installed for tests; the matching does not need them.
    """
    requirements = {
        "aiodhcpwatcher": MagicMock(),
        "aiodiscover": MagicMock(),
        "aiodiscover.discovery": MagicMock(),
        "cached_ipaddress": MagicMock(cached_ip_addresses=ip_address),
    }
    with patch.dict(sys.modules, requirements):
        yield importlib.import_module("homeassistant.components.dhcp")


@pytest.mark.parametrize(
    ("client", "discovered"),
    [
        pytest.param(("knv", "020000000001"), True, id="new-controller"),
        pytest.param(("KNV", "020000000001"), True, id="uppercase-hostname"),
        pytest.param(("knv-printer", "020000000001"), False, id="similar-hostname"),
        pytest.param(("", "020000000001"), False, id="unknown-device"),
        pytest.param(("", TEST_MAC), True, id="known-mac-without-hostname"),
    ],
)
async def test_manifest_matchers(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    dhcp_integration: ModuleType,
    client: tuple[str, str],
    discovered: bool,
) -> None:
    """Test which clients, by hostname and MAC, the DHCP integration passes on."""
    await discover(hass)
    await hass.config_entries.async_reload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    matchers = [m for m in await async_get_dhcp(hass) if m["domain"] == DOMAIN]
    data = dhcp_integration.DHCPData(
        dhcp_integration.async_index_integration_matchers(matchers)
    )

    with patch.object(hass.config_entries.flow, "async_init") as mock_init:
        dhcp_integration.WatcherBase(hass, data).async_process_client(
            "192.0.2.10", *client
        )
        await hass.async_block_till_done()

    assert mock_init.called is discovered
    if discovered:
        assert mock_init.call_args.args == (DOMAIN,)
        assert mock_init.call_args.kwargs["context"]["source"] == SOURCE_DHCP
