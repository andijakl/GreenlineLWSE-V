"""Constants for the Greenline LWSE-V integration."""

from dataclasses import dataclass

DOMAIN = "greenline_lwse_v"

MANUFACTURER = "NIBE (KNV)"
# The controller does not report the heat pump model, so the device shows the
# controller family instead of a specific model.
MODEL = "Greenline (MControl2 controller)"
DEVICE_NAME = "Greenline"

PORT = 3118


@dataclass(frozen=True, order=True)
class Circuit:
    """A heating or warm-water circuit; the controller numbers each kind from 1."""

    function_group: int
    number: int

    def dap(self, variable: int) -> str:
        """Return the data point of a circuit variable."""
        return f"1.{self.function_group}.{self.number}.{variable}"


HEATING_CIRCUIT_GROUP = 100
WARM_WATER_CIRCUIT_GROUP = 101
# Circuit slots offered by the controller (HK1-HK6, Warmwasser 1-2).
HEATING_CIRCUITS = tuple(Circuit(HEATING_CIRCUIT_GROUP, n) for n in range(1, 7))
WARM_WATER_CIRCUITS = tuple(Circuit(WARM_WATER_CIRCUIT_GROUP, n) for n in range(1, 3))
# Controller lists of the circuits the logged-in user can access.
HEATING_CIRCUIT_LIST = 1
WARM_WATER_CIRCUIT_LIST = 2

HK_HEATING_ENABLED = 2
HK_HEATING_ACTIVE = 3
HK_TARGET_TEMPERATURE = 5
HK_TARGET_TEMPERATURE_REDUCED = 6
HK_CURRENT_TEMPERATURE = 100
HK_COOLING_ENABLED = 201
HK_COOLING_ACTIVE = 202

WW_TARGET_TEMPERATURE = 5
WW_TARGET_TEMPERATURE_REDUCED = 6
WW_CURRENT_TEMPERATURE = 20

# Heat pump status, heat meter, and temperatures; readable without expert rights.
DAP_HEAT_PUMP_STATE = "1.120.0.2"
DAP_HEATING_MODE = "1.120.0.56"
DAP_HEAT_OUTPUT = "1.180.1.103"
DAP_FLOW_RATE = "1.180.1.150"
DAP_HEAT_ENERGY_TOTAL = "1.180.1.50"
DAP_HEAT_ENERGY_HEATING = ("1.180.1.51", "1.180.1.52", "1.180.1.53")
# Produced heat energy per warm-water circuit, keyed by circuit number.
DAP_HEAT_ENERGY_WARM_WATER = {1: "1.180.1.54", 2: "1.180.1.55"}
DAP_HEAT_ENERGY_COOLING = "1.180.1.58"
DAP_OUTDOOR_TEMPERATURE = "1.110.1.0"
DAP_FLOW_TEMPERATURE = "1.110.2.0"
DAP_RETURN_TEMPERATURE = "1.110.5.0"
DAP_COMPRESSOR_STARTS = "1.180.0.43"
DAP_COMPRESSOR_HOURS = "1.180.0.37"
DAP_BACKUP_HEATER_HOURS = "1.180.0.41"

# Setpoint limits enforced by the controller web interface.
TEMPERATURE_MIN = 0
TEMPERATURE_MAX = 40
WW_TEMPERATURE_MIN = 0
WW_TEMPERATURE_MAX = 99
