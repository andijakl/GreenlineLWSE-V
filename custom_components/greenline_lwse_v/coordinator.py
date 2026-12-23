"""Data update coordinator for the Greenline LWSE-V integration."""

from collections.abc import Iterable
import logging
from typing import override

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    GreenlineLWSEAuthError,
    GreenlineLWSEClient,
    GreenlineLWSEConnectionError,
    GreenlineLWSEError,
)
from .const import (
    DOMAIN,
    HEATING_CIRCUIT_LIST,
    HEATING_CIRCUITS,
    WARM_WATER_CIRCUIT_LIST,
    WARM_WATER_CIRCUITS,
    Circuit,
)

_LOGGER = logging.getLogger(__name__)

type GreenlineLWSEConfigEntry = ConfigEntry[GreenlineLWSECoordinator]

# Controller list, the circuits of that kind, and a name for log messages.
_CIRCUIT_LISTS = (
    (HEATING_CIRCUIT_LIST, HEATING_CIRCUITS, "heating"),
    (WARM_WATER_CIRCUIT_LIST, WARM_WATER_CIRCUITS, "warm-water"),
)


class GreenlineLWSECoordinator(DataUpdateCoordinator[dict[str, str]]):
    """Keep the latest values pushed by the device."""

    config_entry: GreenlineLWSEConfigEntry

    def __init__(
        self, hass: HomeAssistant, config_entry: GreenlineLWSEConfigEntry
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=None,
        )
        if (device_id := config_entry.unique_id) is None:
            raise ValueError("Greenline LWSE-V config entry has no device identifier")
        self.device_id = device_id
        self.data = {}
        # Circuits that exist on the controller; their entities are enabled by default.
        self.circuits: frozenset[Circuit] = frozenset()
        # What the controller answered for each circuit list, for diagnostics.
        self.circuit_reports: dict[str, str] = {}
        self.client = GreenlineLWSEClient(
            session=async_get_clientsession(hass),
            host=config_entry.data[CONF_HOST],
            username=config_entry.data[CONF_USERNAME],
            password=config_entry.data[CONF_PASSWORD],
            on_data=self._handle_data,
            on_connection_lost=self._handle_connection_lost,
        )

    async def async_subscribe(self, daps: Iterable[str]) -> None:
        """Subscribe to data points needed by an entity."""
        try:
            for dap in daps:
                await self.client.async_subscribe(dap)
        except GreenlineLWSEConnectionError:
            # Subscriptions are kept and sent again after reconnecting.
            _LOGGER.debug("Connection lost while subscribing; retrying on reconnect")

    async def _async_detect_circuits(self) -> frozenset[Circuit]:
        """Ask the controller which circuits the logged-in user may access.

        The controller does not report which circuits are installed, so users
        restrict the Home Assistant user to theirs. Circuit 1 of a kind is used
        if the controller reports none of that kind.
        """
        circuits: set[Circuit] = set()
        for list_id, known, kind in _CIRCUIT_LISTS:
            try:
                entries = await self.client.async_get_list_functions(list_id)
            except GreenlineLWSEError as err:
                detected: set[Circuit] = set()
                reason = str(err)
            else:
                detected = {Circuit(*entry) for entry in entries} & set(known)
                reason = f"reported circuits: {entries}"
            self.circuit_reports[kind] = reason
            if not detected:
                _LOGGER.warning(
                    "Could not detect the %s circuits of the controller (%s); "
                    "enabling circuit 1 by default",
                    kind,
                    reason,
                )
                detected = {known[0]}
            circuits |= detected
        _LOGGER.debug("Circuits the user may access: %s", sorted(circuits))
        return frozenset(circuits)

    def _handle_data(self, values: dict[str, str]) -> None:
        """Handle values pushed by the device."""
        if not self.last_update_success:
            _LOGGER.info("Connection to the Greenline controller restored")
        self.async_set_updated_data({**self.data, **values})

    def _handle_connection_lost(self, err: Exception) -> None:
        """Mark entities unavailable; failed reconnects are not logged again."""
        if isinstance(err, GreenlineLWSEAuthError):
            self.config_entry.async_start_reauth(self.hass)
        self.last_exception = err
        if self.last_update_success:
            _LOGGER.info("Connection to the Greenline controller lost: %s", err)
            self.last_update_success = False
            self.async_update_listeners()

    @override
    async def _async_setup(self) -> None:
        """Connect once; the client keeps the connection and reconnects itself."""
        try:
            serial = await self.client.async_connect()
        except GreenlineLWSEAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except GreenlineLWSEConnectionError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err

        if serial != self.device_id:
            # Retrying cannot help; the address must be changed with Reconfigure.
            await self.client.async_disconnect()
            raise ConfigEntryError(
                translation_domain=DOMAIN, translation_key="wrong_device"
            )

        self.circuits = await self._async_detect_circuits()
        self.config_entry.async_create_background_task(
            self.hass, self.client.async_run(), f"{DOMAIN}-connection"
        )

    @override
    async def _async_update_data(self) -> dict[str, str]:
        """Return the pushed values; refresh requests cannot fetch anything."""
        if not self.client.connected:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="not_connected"
            )
        return self.data
