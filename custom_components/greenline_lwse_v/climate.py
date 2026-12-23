"""Climate platform for the Greenline LWSE-V integration."""

from typing import Any, override

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    HEATING_CIRCUITS,
    HK_COOLING_ACTIVE,
    HK_COOLING_ENABLED,
    HK_CURRENT_TEMPERATURE,
    HK_HEATING_ACTIVE,
    HK_HEATING_ENABLED,
    HK_TARGET_TEMPERATURE,
    TEMPERATURE_MAX,
    TEMPERATURE_MIN,
    Circuit,
)
from .coordinator import GreenlineLWSEConfigEntry, GreenlineLWSECoordinator
from .entity import GreenlineLWSEEntity, parse_number

# Values are pushed; this limits the platform to one command at a time.
PARALLEL_UPDATES = 1

_HVAC_MODE_TO_FLAGS = {
    HVACMode.HEAT_COOL: ("1", "1"),
    HVACMode.HEAT: ("1", "0"),
    HVACMode.COOL: ("0", "1"),
    HVACMode.OFF: ("0", "0"),
}
_FLAGS_TO_HVAC_MODE: dict[tuple[str | None, str | None], HVACMode] = {
    flags: mode for mode, flags in _HVAC_MODE_TO_FLAGS.items()
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GreenlineLWSEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up a climate entity for each heating circuit."""
    coordinator = config_entry.runtime_data
    async_add_entities(
        GreenlineLWSEClimate(coordinator, circuit) for circuit in HEATING_CIRCUITS
    )


class GreenlineLWSEClimate(GreenlineLWSEEntity, ClimateEntity):
    """Representation of a heating circuit."""

    _attr_translation_key = "heating_circuit"
    # Home Assistant 2027.1 renamed the temperature members to native_*. It uses
    # them when a class provides both names; older versions use the original
    # names. Drop the original names once 2027.1 is the minimum version.
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.COOL,
        HVACMode.HEAT_COOL,
    ]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_min_temp = TEMPERATURE_MIN
    _attr_max_temp = TEMPERATURE_MAX
    _attr_target_temperature_step = 0.5

    def __init__(self, coordinator: GreenlineLWSECoordinator, circuit: Circuit) -> None:
        """Initialize the climate entity."""
        super().__init__(
            coordinator, f"{coordinator.device_id}_hk{circuit.number}", circuit
        )
        self._attr_translation_placeholders = {"circuit": str(circuit.number)}
        self._dap_heating_enabled = circuit.dap(HK_HEATING_ENABLED)
        self._dap_heating_active = circuit.dap(HK_HEATING_ACTIVE)
        self._dap_target_temperature = circuit.dap(HK_TARGET_TEMPERATURE)
        self._dap_current_temperature = circuit.dap(HK_CURRENT_TEMPERATURE)
        self._dap_cooling_enabled = circuit.dap(HK_COOLING_ENABLED)
        self._dap_cooling_active = circuit.dap(HK_COOLING_ACTIVE)
        self._daps = (
            self._dap_heating_enabled,
            self._dap_heating_active,
            self._dap_target_temperature,
            self._dap_current_temperature,
            self._dap_cooling_enabled,
            self._dap_cooling_active,
        )

    @property
    def native_current_temperature(self) -> float | None:
        """Return the current room temperature."""
        return parse_number(self.coordinator.data.get(self._dap_current_temperature))

    @property
    def native_target_temperature(self) -> float | None:
        """Return the desired room temperature."""
        return parse_number(self.coordinator.data.get(self._dap_target_temperature))

    @property
    @override
    def current_temperature(self) -> float | None:
        """Return the current room temperature on Home Assistant before 2027.1."""
        return self.native_current_temperature

    @property
    @override
    def target_temperature(self) -> float | None:
        """Return the desired room temperature on Home Assistant before 2027.1."""
        return self.native_target_temperature

    @property
    @override
    def hvac_mode(self) -> HVACMode | None:
        """Return the HVAC mode; unknown until the controller sent both flags."""
        heating = self.coordinator.data.get(self._dap_heating_enabled)
        cooling = self.coordinator.data.get(self._dap_cooling_enabled)
        return _FLAGS_TO_HVAC_MODE.get((heating, cooling))

    @property
    @override
    def hvac_action(self) -> HVACAction | None:
        """Return whether the circuit is heating, cooling, or idle."""
        if (hvac_mode := self.hvac_mode) is None:
            return None
        if hvac_mode is HVACMode.OFF:
            return HVACAction.OFF
        if self.coordinator.data.get(self._dap_heating_active) == "1":
            return HVACAction.HEATING
        if self.coordinator.data.get(self._dap_cooling_active) == "1":
            return HVACAction.COOLING
        return HVACAction.IDLE

    @override
    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the desired room temperature and, if given, the HVAC mode."""
        # Home Assistant 2027.1 deprecated the ATTR_HVAC_MODE constant; its
        # replacement does not exist in older versions.
        if (hvac_mode := kwargs.get("hvac_mode")) is not None:
            await self.async_handle_set_hvac_mode_service(hvac_mode)
        await self._async_set_value(
            self._dap_target_temperature, kwargs[ATTR_TEMPERATURE]
        )

    @override
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Enable or disable heating and cooling."""
        heating_flag, cooling_flag = _HVAC_MODE_TO_FLAGS[hvac_mode]
        await self._async_set_value(self._dap_heating_enabled, heating_flag)
        await self._async_set_value(self._dap_cooling_enabled, cooling_flag)
