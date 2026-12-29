"""Config flow for the Greenline LWSE-V integration."""

from collections.abc import Mapping
import logging
from typing import Any, override
from urllib.parse import urlsplit

import probatio

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    GreenlineLWSEAuthError,
    GreenlineLWSEClient,
    GreenlineLWSEConnectionError,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        probatio.Required(CONF_USERNAME): str,
        probatio.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class _ValidationError(Exception):
    """Raised with a form error key when connection details cannot be validated."""

    def __init__(self, reason: str) -> None:
        """Initialize the error."""
        super().__init__(reason)
        self.reason = reason


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> str:
    """Validate connection details and return the controller serial."""
    client = GreenlineLWSEClient(
        session=async_get_clientsession(hass),
        host=data[CONF_HOST],
        username=data[CONF_USERNAME],
        password=data[CONF_PASSWORD],
        on_data=lambda _values: None,
        on_connection_lost=lambda _err: None,
    )
    try:
        return await client.async_connect()
    finally:
        await client.async_disconnect()


class GreenlineLWSEConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Greenline LWSE-V."""

    VERSION = 1

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial and reauthentication forms."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                device_id = await self._async_validate(user_input)
            except _ValidationError as err:
                errors["base"] = err.reason
            else:
                if self.source != SOURCE_REAUTH:
                    await self.async_set_unique_id(device_id)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title="NIBE Greenline", data=user_input
                    )
                reauth_entry = self._get_reauth_entry()
                if device_id == reauth_entry.unique_id:
                    return self.async_update_reload_and_abort(
                        reauth_entry, data=user_input
                    )
                errors["base"] = "wrong_device"

        existing = (
            self._get_reauth_entry().data if self.source == SOURCE_REAUTH else None
        )
        return self._async_show_connection_form("user", user_input or existing, errors)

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
                device_id = await self._async_validate(user_input)
            except _ValidationError as err:
                errors["base"] = err.reason
            else:
                if device_id == entry.unique_id:
                    return self.async_update_reload_and_abort(entry, data=user_input)
                errors["base"] = "wrong_device"
        return self._async_show_connection_form(
            "reconfigure", user_input or entry.data, errors
        )

    def _async_show_connection_form(
        self,
        step_id: str,
        values: Mapping[str, Any] | None,
        errors: dict[str, str],
    ) -> ConfigFlowResult:
        """Show the connection form, pre-filled except for the password."""
        suggested = {
            key: value for key, value in (values or {}).items() if key != CONF_PASSWORD
        }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, suggested
            ),
            errors=errors,
        )

    async def _async_validate(self, user_input: dict[str, Any]) -> str:
        """Validate user input and return the controller serial."""
        try:
            user_input[CONF_HOST] = _normalize_host(user_input[CONF_HOST])
        except ValueError as err:
            raise _ValidationError("cannot_connect") from err

        try:
            return await validate_input(self.hass, user_input)
        except GreenlineLWSEAuthError as err:
            raise _ValidationError("invalid_auth") from err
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
