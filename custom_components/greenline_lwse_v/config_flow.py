"""Config flow for the Greenline LWSE-V integration."""

import asyncio
from collections.abc import Mapping
import logging
import re
from typing import Any, override
from urllib.parse import urlsplit

import probatio

from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_REAUTH,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .api import (
    GreenlineLWSEAuthError,
    GreenlineLWSEClient,
    GreenlineLWSEConnectionError,
    GreenlineLWSEWrongDeviceError,
    async_get_serial,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# DHCP discovery sees a controller when it requests its address, before it can answer,
# and does not report it again. Keep trying for two to three minutes.
DISCOVERY_RETRY_DELAYS = (2, 5, 10, 20, 30, 60)
# A tested controller has 15 digits. Other formats are accepted, but not web pages or
# short messages, which some devices return for every address.
_SERIAL_PATTERN = re.compile(r"(?=.*[0-9])[0-9A-Za-z._-]{6,64}")

_CREDENTIALS = {
    probatio.Required(CONF_USERNAME): str,
    probatio.Required(CONF_PASSWORD): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
}
STEP_USER_DATA_SCHEMA = probatio.Schema(
    {probatio.Required(CONF_HOST): str, **_CREDENTIALS}
)
STEP_DISCOVERY_DATA_SCHEMA = probatio.Schema(_CREDENTIALS)


class _ValidationError(Exception):
    """Raised with a form error key when connection details cannot be validated."""

    def __init__(self, reason: str) -> None:
        """Initialize the error."""
        super().__init__(reason)
        self.reason = reason


async def validate_input(
    hass: HomeAssistant, data: dict[str, Any], serial: str | None = None
) -> str:
    """Validate connection details and return the controller serial.

    With a serial, the credentials are only sent to the controller that has it.
    """
    client = GreenlineLWSEClient(
        session=async_get_clientsession(hass),
        host=data[CONF_HOST],
        username=data[CONF_USERNAME],
        password=data[CONF_PASSWORD],
        on_data=lambda _values: None,
        on_connection_lost=lambda _err: None,
        serial=serial,
    )
    try:
        return await client.async_connect()
    finally:
        await client.async_disconnect()


class GreenlineLWSEConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Greenline LWSE-V."""

    VERSION = 1

    _discovered_host: str

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial and reauthentication forms."""
        errors: dict[str, str] = {}
        reauth_entry = (
            self._get_reauth_entry() if self.source == SOURCE_REAUTH else None
        )
        if user_input is not None:
            try:
                device_id = await self._async_validate(
                    user_input, reauth_entry.unique_id if reauth_entry else None
                )
            except _ValidationError as err:
                errors["base"] = err.reason
            else:
                if reauth_entry is not None:
                    return self.async_update_reload_and_abort(
                        reauth_entry, data=user_input
                    )
                # Creating the entry ends an open discovery of this controller.
                await self.async_set_unique_id(device_id, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="NIBE Greenline", data=user_input)

        existing = reauth_entry.data if reauth_entry else None
        return self._async_show_connection_form("user", user_input or existing, errors)

    @override
    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a device that DHCP reports as a possible or known controller."""
        host = discovery_info.ip
        serial = await self._async_discover_serial(host)
        if serial is None:
            return self.async_abort(reason="cannot_connect")

        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, serial
        )
        self._abort_outdated_discoveries(serial, host)
        await self.async_set_unique_id(serial)
        if (
            entry is not None
            and entry.source != SOURCE_IGNORE
            and (
                entry.data[CONF_HOST] != host
                # Setup failed because another controller answered at the address.
                or (
                    entry.state is ConfigEntryState.SETUP_ERROR
                    and not any(
                        entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})
                    )
                )
            )
        ):
            # _abort_if_unique_id_configured would not reload an entry in SETUP_ERROR.
            return self.async_update_reload_and_abort(
                entry, data_updates={CONF_HOST: host}, reason="already_configured"
            )
        self._abort_if_unique_id_configured()

        self._discovered_host = host
        self.context["title_placeholders"] = {"name": host}
        return await self.async_step_discovery_confirm()

    def _abort_outdated_discoveries(self, serial: str, host: str) -> None:
        """Close discoveries of the controller at an old address, unless in use."""
        flows = self.hass.config_entries.flow
        for flow in flows.async_progress_by_handler(
            DOMAIN, match_context={"source": SOURCE_DHCP, "unique_id": serial}
        ):
            context = flow["context"]
            if context["title_placeholders"]["name"] != host and not context.get(
                "dismiss_protected"
            ):
                flows.async_abort(flow["flow_id"])

    async def _async_discover_serial(self, host: str) -> str | None:
        """Read the serial of a discovered device, or None if it is no controller."""
        session = async_get_clientsession(self.hass)
        for delay in (0, *DISCOVERY_RETRY_DELAYS):
            await asyncio.sleep(delay)
            try:
                serial = await async_get_serial(session, host)
            except GreenlineLWSEConnectionError as err:
                _LOGGER.debug("No serial from the discovered %s: %s", host, err)
                continue
            if _SERIAL_PATTERN.fullmatch(serial):
                return serial
            _LOGGER.debug("The answer of the discovered %s is not a serial", host)
        return None

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the credentials of a discovered controller."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {CONF_HOST: self._discovered_host, **user_input}
            try:
                await self._async_validate(data, self.unique_id)
            except _ValidationError as err:
                if err.reason == "wrong_device":
                    return self.async_abort(reason="wrong_device")
                errors["base"] = err.reason
            else:
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="NIBE Greenline", data=data)
        return self._async_show_connection_form(
            "discovery_confirm",
            user_input,
            errors,
            schema=STEP_DISCOVERY_DATA_SCHEMA,
            description_placeholders={"host": self._discovered_host},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication."""
        return await self.async_step_user()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or credentials of the configured controller."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._async_validate(user_input, entry.unique_id)
            except _ValidationError as err:
                errors["base"] = err.reason
            else:
                return self.async_update_reload_and_abort(entry, data=user_input)
        return self._async_show_connection_form(
            "reconfigure", user_input or entry.data, errors
        )

    def _async_show_connection_form(
        self,
        step_id: str,
        values: Mapping[str, Any] | None,
        errors: dict[str, str],
        *,
        schema: probatio.Schema = STEP_USER_DATA_SCHEMA,
        description_placeholders: Mapping[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Show the connection form, pre-filled except for the password."""
        suggested = {
            key: value for key, value in (values or {}).items() if key != CONF_PASSWORD
        }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def _async_validate(
        self, user_input: dict[str, Any], serial: str | None = None
    ) -> str:
        """Validate user input and return the controller serial."""
        try:
            user_input[CONF_HOST] = _normalize_host(user_input[CONF_HOST])
        except ValueError as err:
            raise _ValidationError("cannot_connect") from err

        try:
            return await validate_input(self.hass, user_input, serial)
        except GreenlineLWSEAuthError as err:
            raise _ValidationError("invalid_auth") from err
        except GreenlineLWSEWrongDeviceError as err:
            raise _ValidationError("wrong_device") from err
        except GreenlineLWSEConnectionError as err:
            _LOGGER.debug(
                "Could not connect to the Greenline controller at %s: %s",
                user_input[CONF_HOST],
                err,
            )
            raise _ValidationError("cannot_connect") from err
        except Exception as err:
            _LOGGER.exception("Unexpected exception")
            raise _ValidationError("unknown") from err


def _normalize_host(value: str) -> str:
    """Extract a bare host from an IP, hostname, or controller URL."""
    value = value.strip()
    parsed = urlsplit(value if "://" in value else f"//{value}")
    if parsed.scheme and parsed.scheme not in ("http", "https"):
        raise ValueError("Unsupported controller URL scheme")
    if parsed.hostname is None:
        raise ValueError("Controller host is missing")
    return parsed.hostname
