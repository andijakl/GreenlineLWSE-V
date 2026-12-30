# NIBE Greenline (KNV) for Home Assistant

<!-- ha-marketplace:exclude-start -->

[![Open your Home Assistant instance and open this repository in the Marketplace or HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=andijakl&repository=GreenlineLWSE-V&category=integration)

Available in the Home Assistant Marketplace and in [HACS](https://hacs.xyz/): see [Installation](#installation).

<!-- ha-marketplace:exclude-end -->

A Home Assistant custom integration for [NIBE](https://www.nibe.at/) Greenline heat pumps (formerly KNV) with the MControl2 controller, such as the Greenline LWSE-V. It provides local control and monitoring through the controller's WebSocket interface.

## Compatible heat pumps

| Model                       | Status                     |
| --------------------------- | -------------------------- |
| NIBE (KNV) Greenline LWSE-V | Tested by the developer    |
| KNV Greenline DXE-F         | Reported working by a user |

Other heat pumps with the same MControl2 controller and web interface will likely work as well. Most other KNV and NIBE heat pumps (for example the KNV Topline series) use the NIBE controller instead; for those, use the [NIBE Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) integration of Home Assistant.

### Check if your heat pump is compatible

1. Open `http://<controller address>/serial.html` in a browser. It must show the controller's serial number.
2. Open `http://<controller address>/` and log in. The web interface must show the heat pump dashboard with the heating and warm-water circuits, and its footer must show "Copyright © 2017 MEC Electronics" and a version number, for example "Version 1.3".
3. Home Assistant must be able to reach the controller on port 80 and on WebSocket port 3118.

If all of this applies, the integration very likely works. Please open an issue to report your model, whether it works or not, so it can be added to the list.

> [!WARNING]
> This community integration uses an undocumented protocol reverse-engineered from the controller web interface. Controller firmware updates may change or remove that interface. The integration has been tested with controller/web-app version 1.3.

## Features

- Local push updates through a persistent WebSocket connection; no polling.
- Automatic recovery after transport failures, with subscriptions restored after reconnecting.
- Up to six heating circuits (HK1–HK6) and two warm-water circuits (WW1–WW2). During setup the integration enables the entities of the circuits that the controller user may access.
- A `climate` entity per heating circuit for current/target temperature and `off`, `heat`, `cool`, and `heat_cool` modes.
- `number` entities for each heating circuit's reduced (economy/setback) room temperature and each warm-water circuit's target and reduced temperatures.
- Sensors for the heat pump operating state (e.g. heating, warm water, defrosting, restart delay) and heating mode.
- Heat meter sensors: current heat output, flow rate, and produced heat energy in total and for heating, each warm-water circuit, and cooling — ready for long-term statistics.
- Sensors for the outdoor, flow, return, and warm-water temperatures, plus compressor starts and compressor/backup-heater operating hours.
- Automatic discovery of the controller through DHCP, and automatic updates when its IP address changes (see [Discovery](#discovery)).
- UI configuration, connection validation, reauthentication after credential changes, and reconfiguration of the address or credentials.
- Diagnostics download for troubleshooting, with the IP and MAC address, credentials, and serial number removed.
- Stable device and entity identifiers based on the controller serial number.

## Use cases

- **Use your own solar power:** raise the warm-water target temperature while the sun shines, so the heat pump runs on surplus solar power and stores it as hot water.
- **Heat only when needed:** lower the room temperature when everyone is away, and switch between heating and cooling with the season.
- **Notice problems early:** get a notification when the heat pump reports an alarm, or when the warm water gets too cold.
- **Understand your heat pump:** follow the produced heat for heating, warm water, and cooling over months and years, and combine it with an electricity meter to calculate the efficiency (COP).

## Limitations

- The developer's heat pump only uses heating circuit 1 and warm water 1. The other circuits use the same controller data points with a different circuit number, but so far they have only been tested against a simulated controller.
- The protocol client is controller-specific because no maintained public MControl2 client library is available.
- Automatic discovery only works if Home Assistant learns the controller's address, which is usually not the case if they are in different subnets (see [Discovery](#discovery)). Setting up the integration manually always works.
- Transport failures are retried after a fixed 30-second delay. Authentication failures require reauthentication and are not retried automatically.
- The controller measures produced heat, not electrical consumption. Heat output and heat energy come from its heat meter; to track electricity use or calculate the COP, combine them with a separate electricity meter.

<!-- ha-marketplace:exclude-start -->

## Installation

### Marketplace or HACS

The integration is listed in the Home Assistant Marketplace, which is built into Home Assistant 2026.11 and later, and in HACS for earlier versions. You do not need to add a custom repository.

1. In Home Assistant, go to **Settings → Marketplace**, or open **HACS** in versions before 2026.11, and search for **NIBE Greenline (KNV)**. The button at the top of this page opens it directly.
2. Install the integration.
3. Restart Home Assistant, then continue with the [configuration](#configuration).

Home Assistant shows new versions of the integration as updates.

### Manual

Copy `custom_components/greenline_lwse_v` into the Home Assistant configuration directory so that it is available at `config/custom_components/greenline_lwse_v/`, then restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

## Configuration

[![Open your Home Assistant instance and start setting up NIBE Greenline (KNV).](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=greenline_lwse_v)

In Home Assistant, select the button above, or go to **Settings → Devices & services → Add integration**, select **NIBE Greenline (KNV)**, and fill in the form:

| Field        | Description                                                                                                                                                                                                                                                    |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Host**     | IP address or hostname of the heat pump controller, for example `192.168.20.1`. It is the address you open in a browser to use the controller's web interface; you can also paste that URL. Your router lists the IP addresses of the devices in your network. |
| **Username** | User of the controller's web interface. Preferably create a separate normal user for Home Assistant that may only access the circuits your heat pump uses (see [Heating and warm-water circuits](#heating-and-warm-water-circuits)).                           |
| **Password** | Password of that user.                                                                                                                                                                                                                                         |

Home Assistant must be able to reach the controller over HTTP (port 80) and WebSocket port 3118. The connection and the credentials are tested before the integration is added. There are no further options to configure.

If Home Assistant has discovered the controller, it is already listed under **Discovered** on the **Devices & services** page. Select **Add** there and enter only the username and password.

To change the address or credentials later, open the integration, select the three-dot menu of the entry, and choose **Reconfigure**.

### Discovery

Home Assistant discovers the controller through DHCP, by the hostname `knv` with which the controller requests its IP address. The integration then reads the serial number from `http://<controller address>/serial.html`, which needs no login. Other devices are ignored, and the credentials are only sent after you submit the form.

If the controller is already set up and gets a new IP address, the integration updates the address of the entry and reconnects, but only if the device at the new address reports the same serial number. This also replaces a hostname you entered as **Host** with the IP address. It works for manually added controllers as well. Once Home Assistant has discovered a controller, it also recognizes it by its MAC address, from the next start or reload of the integration.

Home Assistant only learns the address if one of these applies:

- It is in the same subnet (broadcast domain) as the controller. DHCP requests are not visible in other subnets or VLANs, nor in a container without host networking.
- A router integration in Home Assistant provides device trackers with the IP address, MAC address, and hostname of the devices in the controller's subnet.

Otherwise, add the integration manually and assign the controller a fixed IP address in your router (DHCP reservation), so that the address does not change.

## Entities

| Entity                                       | Platform  | Description                                                            |
| -------------------------------------------- | --------- | ---------------------------------------------------------------------- |
| Heating circuit _n_                          | `climate` | Current/target room temperature and HVAC mode, per heating circuit     |
| Heating circuit _n_ reduced room temperature | `number`  | Reduced (economy/setback) target, 0–40 °C, per heating circuit         |
| Warm water _n_ target temperature            | `number`  | Normal target temperature, 0–99 °C, per warm-water circuit             |
| Warm water _n_ reduced temperature           | `number`  | Reduced target temperature, 0–99 °C, per warm-water circuit            |
| Warm water _n_ temperature                   | `sensor`  | Current temperature, per warm-water circuit                            |
| Operating state                              | `sensor`  | Heat pump state, e.g. heating, warm water 1, defrosting, restart delay |
| Heating mode                                 | `sensor`  | Automatic, normal, reduced, summer, or standby, disabled by default    |
| Heat output                                  | `sensor`  | Current heat output (W) from the heat meter                            |
| Heat energy                                  | `sensor`  | Produced heat (kWh) in total, disabled by default                      |
| Heat energy heating / cooling                | `sensor`  | Produced heat (kWh) per use, disabled by default                       |
| Heat energy warm water _n_                   | `sensor`  | Produced heat (kWh) per warm-water circuit, disabled by default        |
| Outdoor / flow / return temperature          | `sensor`  | Heat pump temperatures, disabled by default                            |
| Flow rate                                    | `sensor`  | Heat meter flow (L/min), diagnostic, disabled by default               |
| Compressor starts                            | `sensor`  | Compressor start counter, diagnostic, disabled by default              |
| Compressor / backup heater operating hours   | `sensor`  | Operating hours, diagnostic, disabled by default                       |

Entities marked as disabled by default can be enabled on the device page in Home Assistant; Home Assistant reloads the integration about 30 seconds later. The integration only subscribes to the controller values of enabled entities, which keeps the load on the controller low.

All values are readable with a regular (non-expert) user of the controller web interface. The setpoints correspond to the "room temperature desired" and "room temperature reduced" settings of the controller web interface and take effect immediately; the web interface's ranges are used as limits.

> [!NOTE]
> Versions up to 0.4.0 exposed the warm-water target temperature as a read-only sensor (`sensor.…_warm_water_target_temperature`). It is now an adjustable `number` entity (`number.…_warm_water_target_temperature`); the old sensor is removed automatically, so update automations and dashboards that reference it.

> [!NOTE]
> Versions up to 0.7.0 had a single _Heat energy warm water_ sensor, which only counted warm water 1. It is now called _Heat energy warm water 1_ and keeps its entity ID and history; warm water 2 has its own sensor.

> [!NOTE]
> In version 0.8.0, the reduced temperatures moved to the **Configuration** section of the device page. Their entity IDs and history stay the same. However, Home Assistant no longer includes them in actions that target the whole device or area, and no longer exposes them to voice assistants by default; select the entities directly in such automations.

### Data updates

The controller pushes changed values to Home Assistant immediately; the integration does not poll. When the connection is lost, all entities become unavailable, and the integration tries to reconnect every 30 seconds. If the controller refuses the login, it stops trying and asks you to reauthenticate. After reconnecting, the integration requests all current values again.

### Heating and warm-water circuits

The integration creates entities for all heating circuits (HK1–HK6) and warm-water circuits (WW1–WW2) that the controller supports. When it is set up, it asks the controller which circuits the logged-in user may access (the same circuits the controller's web dashboard shows for that user) and enables only their entities; their heat energy sensors stay disabled by default, like all heat energy sensors. The entities of all other circuits are disabled by default. If the controller does not answer, or reports no circuit of a kind, circuit 1 of that kind is enabled, and a warning is logged.

To use a circuit that is disabled:

1. Go to **Settings → Devices & services → NIBE Greenline (KNV)** and open the device.
2. Under **Controls**, **Sensors**, **Configuration**, or **Diagnostic**, select **+N disabled entities**.
3. Select each entity of the circuit, e.g. _Warm water 2 target temperature_, open its settings (gear icon), and turn on **Enabled**.

> [!IMPORTANT]
> The controller does not report which circuits are actually installed, only which ones the user may access. A user without restrictions, such as the expert (installer) user, sees all six heating and both warm-water circuits, so all of their entities would be enabled. Create a separate normal user for Home Assistant in the controller's web interface and allow it only the circuits your heat pump uses. If you restrict the user later, delete and re-add the integration, or enable and disable the entities by hand.

Entities of a circuit that is not installed show the controller's default values, for example a heating circuit that is off with default setpoints. Entities of a circuit the user may not access stay "unknown".

Circuit detection only decides which entities are enabled when they are first created.

> [!NOTE]
> After an update from a version before 0.7.0, all existing entities keep their entity IDs and settings; disable the entities of heating circuit 1 and warm water 1 manually if your heat pump does not use these circuits. The device is now called _Greenline_ instead of _Greenline LWSE-V_, because the controller does not report the heat pump model, and the entity names include the circuit number. For example, the climate entity is now called _Greenline Heating circuit 1_ instead of _Greenline LWSE-V_, and _Greenline LWSE-V Warm water target temperature_ becomes _Greenline Warm water 1 target temperature_. Names you set yourself, for the device or the entities, are kept. New installations get entity IDs based on the new names, for example `climate.greenline_heating_circuit_1`.

## Examples

Adapt the entity IDs and temperatures to your installation.

<details>
<summary>Notify when the compressor reports an alarm</summary>

```yaml
alias: Heat pump alarm
triggers:
  - trigger: state
    entity_id: sensor.greenline_operating_state
    to: compressor_alarm
    for: "00:01:00"
actions:
  - action: persistent_notification.create
    data:
      title: Heat pump
      message: The heat pump reports a compressor alarm.
```

</details>

<details>
<summary>Store surplus solar power as warm water</summary>

Replace `sensor.solar_surplus` with a sensor that shows the power you feed into the grid, in watts.

```yaml
alias: Warm water from solar power
triggers:
  - trigger: numeric_state
    entity_id: sensor.solar_surplus
    above: 2500
    for: "00:10:00"
    id: surplus
  - trigger: sun
    event: sunset
    id: sunset
actions:
  - action: number.set_value
    target:
      entity_id: number.greenline_warm_water_1_target_temperature
    data:
      value: "{{ 53 if trigger.id == 'surplus' else 48 }}"
```

</details>

<details>
<summary>Lower the room temperature when everyone is away</summary>

The condition makes sure that this only runs while heating, not while cooling.

```yaml
alias: Heating when away
triggers:
  - trigger: numeric_state
    entity_id: zone.home
    below: 1
    for: "01:00:00"
    id: away
  - trigger: numeric_state
    entity_id: zone.home
    above: 0
    id: home
conditions:
  - condition: state
    entity_id: climate.greenline_heating_circuit_1
    state: heat
actions:
  - action: climate.set_temperature
    target:
      entity_id: climate.greenline_heating_circuit_1
    data:
      temperature: "{{ 18 if trigger.id == 'away' else 21 }}"
```

</details>

## Troubleshooting

- **The controller is not discovered:** check that Home Assistant can learn its address (see [Discovery](#discovery)) and that your router lists it with the hostname `knv`. Home Assistant sees the controller when it requests an IP address after a restart or reconnect, and also scans its own subnet every hour. To trigger the discovery, restart the controller while Home Assistant is running, and wait a few minutes. The [DHCP discovery](https://www.home-assistant.io/integrations/dhcp/) integration must be active; it is part of the default configuration. If your controller uses another hostname, please open an issue. You can always add the integration manually.
- **A discovered controller cannot be added:** if its IP address changed while you were adding it, the form shows an outdated address. Add the integration manually with the current address; the outdated discovery disappears.
- **Values stay unknown:** the controller sometimes accepts a subscription without sending the current value. The integration asks again automatically, with growing intervals of up to five minutes. Entities of circuits the controller user may not access always stay unknown.
- **Login refused although the credentials are correct:** the controller can get into a state in which it refuses every login, for all users of its web interface. Home Assistant then asks you to reauthenticate. Try to log in to the controller's web interface in a browser: if that fails as well, restart the heat pump. Afterwards, complete the reauthentication with the same credentials, or reload the integration.
- **Repair issue "A different Greenline controller answers", or setup fails with "The controller at the configured address is not the Greenline controller that was set up":** the configured address now belongs to a different controller, for example after the router assigned the controller a new IP address and Home Assistant could not [discover](#discovery) it. All entities are unavailable, and Home Assistant shows a repair issue under **Settings → System → Repairs**. The integration does not log in to the other controller. The issue disappears once the right controller answers again. To fix it yourself, open the integration, select the three-dot menu of the entry, choose **Reconfigure**, and enter the controller's current address.
- **Wrong circuits enabled:** download the diagnostics (integration entry → three-dot menu → **Download diagnostics**). The `circuit_reports` section shows which circuits the controller reported for the user. If it lists all circuits, restrict the user's circuits in the controller's web interface (see [Heating and warm-water circuits](#heating-and-warm-water-circuits)). Please attach the file when you open an issue.
- **Debug logging:** enable **Debug logging** on the integration page, reproduce the problem, and disable it again to download the log. Alternatively, add this to `configuration.yaml`:

  ```yaml
  logger:
    logs:
      custom_components.greenline_lwse_v: debug
  ```

## Removal

1. Go to **Settings → Devices & services → NIBE Greenline (KNV)**, select the three-dot menu of the entry, and choose **Delete**.
2. If you installed the integration through the Marketplace or HACS, remove it there as well; for a manual installation, delete `config/custom_components/greenline_lwse_v/`.
3. Restart Home Assistant.

<!-- ha-marketplace:exclude-start -->

## Development

[uv](https://docs.astral.sh/uv/) is the sole dependency manager. The committed `uv.lock` provides a reproducible Python and tool environment.

```bash
uv sync --locked --all-groups
./validate.sh
```

The controller protocol is described in [docs/protocol.md](docs/protocol.md).

`./validate.sh` verifies the lockfile, checks version consistency, runs all pre-commit hooks (including strict mypy checks), and runs the complete test suite with coverage. For a focused test, invoke pytest through the locked test group:

```bash
uv run --locked --group test pytest tests/test_config_flow.py -k reauth
```

To run strict type checks directly, use the uv-managed mypy version from `pyproject.toml` and `uv.lock`:

```bash
uv run --locked --group quality --group test mypy --config-file=mypy.ini custom_components/greenline_lwse_v
```

Dependency versions are pinned for reproducibility. To update everything to the latest versions that work with the current stable Home Assistant release and then run `./validate.sh`, use:

```bash
./update-dependencies.sh
```

The script selects the newest `pytest-homeassistant-custom-component` release that targets the current stable (not beta) Home Assistant version, updates the other pinned development tools, all transitive dependencies in `uv.lock`, pre-commit hook revisions, and GitHub Actions versions, and prints a summary of every change. Use `--check` to only list available updates without changing files, or `--skip-validation` to skip the final validation run. Dependabot and pre-commit.ci continue to propose individual updates between runs.

To build a validated HACS-compatible archive for the version declared in the manifest:

```bash
./create-release.sh
```

Use `--skip-validation` only if the same checkout has already passed `./validate.sh`.

<!-- ha-marketplace:exclude-end -->

## License and attribution

This integration is distributed under the [Apache License 2.0](LICENSE.md).

The NIBE icon is sourced from the [Home Assistant brands repository](https://github.com/home-assistant/brands/tree/master/core_integrations/nibe_heatpump) and is used only to identify compatible products. NIBE and KNV names and trademarks belong to their respective owners. This unofficial community integration is not affiliated with or endorsed by NIBE, KNV, or Home Assistant.
