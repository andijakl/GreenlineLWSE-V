"""Number platform for the Greenline LWSE-V integration."""

from dataclasses import dataclass
from typing import override

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    HEATING_CIRCUITS,
    HK_TARGET_TEMPERATURE_REDUCED,
    TEMPERATURE_MAX,
    TEMPERATURE_MIN,
    WARM_WATER_CIRCUITS,
    WW_TARGET_TEMPERATURE,
    WW_TARGET_TEMPERATURE_REDUCED,
    WW_TEMPERATURE_MAX,
    WW_TEMPERATURE_MIN,
    Circuit,
)
from .coordinator import GreenlineLWSEConfigEntry, GreenlineLWSECoordinator
from .entity import GreenlineLWSEEntity, parse_number, warm_water_key

# Values are pushed; this limits the platform to one command at a time.
PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class GreenlineLWSENumberEntityDescription(NumberEntityDescription):
    """Describe a temperature setpoint of a circuit."""

    circuit: Circuit
    variable: int


def _heating_setpoint(hk: Circuit) -> GreenlineLWSENumberEntityDescription:
    return GreenlineLWSENumberEntityDescription(
        key=f"hk{hk.number}_reduced_temperature",
        translation_key="heating_circuit_reduced_temperature",
        entity_category=EntityCategory.CONFIG,
        translation_placeholders={"circuit": str(hk.number)},
        native_min_value=TEMPERATURE_MIN,
        native_max_value=TEMPERATURE_MAX,
        circuit=hk,
        variable=HK_TARGET_TEMPERATURE_REDUCED,
    )


def _warm_water_setpoint(
    ww: Circuit,
    name: str,
    variable: int,
    entity_category: EntityCategory | None = None,
) -> GreenlineLWSENumberEntityDescription:
    return GreenlineLWSENumberEntityDescription(
        key=warm_water_key(ww, name),
        translation_key=f"warm_water_{name}",
        entity_category=entity_category,
        translation_placeholders={"circuit": str(ww.number)},
        native_min_value=WW_TEMPERATURE_MIN,
        native_max_value=WW_TEMPERATURE_MAX,
        circuit=ww,
        variable=variable,
    )


NUMBER_DESCRIPTIONS: tuple[GreenlineLWSENumberEntityDescription, ...] = (
    *(_heating_setpoint(hk) for hk in HEATING_CIRCUITS),
    *(
        description
        for ww in WARM_WATER_CIRCUITS
        for description in (
            _warm_water_setpoint(ww, "target_temperature", WW_TARGET_TEMPERATURE),
            _warm_water_setpoint(
                ww,
                "reduced_temperature",
                WW_TARGET_TEMPERATURE_REDUCED,
                EntityCategory.CONFIG,
            ),
        )
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GreenlineLWSEConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the number entities."""
    coordinator = config_entry.runtime_data
    async_add_entities(
        GreenlineLWSENumber(coordinator, description)
        for description in NUMBER_DESCRIPTIONS
    )


class GreenlineLWSENumber(GreenlineLWSEEntity, NumberEntity):
    """Representation of a Greenline temperature setpoint."""

    entity_description: GreenlineLWSENumberEntityDescription
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_step = 0.1
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: GreenlineLWSECoordinator,
        description: GreenlineLWSENumberEntityDescription,
    ) -> None:
        """Initialize the number entity."""
        super().__init__(
            coordinator,
            f"{coordinator.device_id}_{description.key}",
            description.circuit,
        )
        self.entity_description = description
        self._dap = description.circuit.dap(description.variable)
        self._daps = (self._dap,)

    @property
    @override
    def native_value(self) -> float | None:
        """Return the configured setpoint."""
        return parse_number(self.coordinator.data.get(self._dap))

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Send the new setpoint to the device."""
        await self._async_set_value(self._dap, value)
