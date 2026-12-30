# MControl2 controller protocol

This document describes the parts of the controller protocol that the integration uses. The protocol is not documented by the manufacturer. It was reverse-engineered from the web app that the controller serves (web app version 1.3, © MEC Electronics) and checked against a real NIBE (KNV) Greenline LWSE-V. Other firmware versions may behave differently.

The implementation is in [`api.py`](../custom_components/greenline_lwse_v/api.py); [`tests/fake_controller.py`](../tests/fake_controller.py) simulates the controller for the tests.

## Connection

1. **Serial number:** `GET http://<host>/serial.html` (port 80) returns the controller's serial number as plain text. The integration strips surrounding whitespace and uses it as the unique ID of the device. An empty response or an HTTP error fails the connection attempt. DHCP discovery uses the same request to recognize a controller without logging in, and ignores answers that do not look like a serial number, such as a web page.
2. **WebSocket:** connect to `ws://<host>:3118/`.
3. **Handshake:** send the frame `#serial?<serial>\n`. The controller does not reply to it.
4. **Login:** send the `login` command (see below) and wait for its reply.
5. **Circuit lists:** when the integration loads (at Home Assistant start or after a reload), it requests the circuit lists with `getListFunctions` before any subscription; not on reconnects.
6. **Subscribe:** send `addHotlink` for each data point.

The connection stays open; the controller pushes changed values. In the integration:

- Each request that expects a reply (serial number, login, circuit list) times out after 10 seconds; a timeout counts as a connection error.
- The integration sends WebSocket pings every 30 seconds (a WebSocket-level heartbeat, not a protocol message).
- After a connection error, it reconnects after 30 seconds, fetches the serial number again, logs in, and repeats all subscriptions. If a different serial number than that of the configured controller answers, it does not log in, creates a repair issue, and keeps retrying. When the integration loads, it checks the serial number in the same way, but stops with an error.
- A refused login stops the reconnects; Home Assistant then asks the user to reauthenticate.

## Frames

Each WebSocket text message holds exactly one frame, terminated by `\n`. The controller's web app parses every message as a single frame, and the integration does the same:

- From the client to the controller: `#` followed by a JSON object.
- From the controller to the client: `@` followed by a JSON object.

Every JSON object has a `command` field; requests carry their arguments in `parameter`. Replies repeat the command and usually its `parameter`.

The integration accepts `#` and `@` from the controller and ignores messages it cannot parse, binary messages, and commands it does not handle. A closed or failed WebSocket counts as a connection error.

## Data points

Values are addressed by data points (DAP) of the form `a.b.c.d`:

| Part | Meaning                                                                                          |
| ---- | ------------------------------------------------------------------------------------------------ |
| `a`  | Unit (`unitId`): apparently `0` for system settings of the controller, `1` for the heat pump     |
| `b`  | Function group (`functiongroupId`), e.g. `100` heating circuits, `101` warm-water circuits       |
| `c`  | Function within the group (`functionId`), e.g. the circuit number; `0` if the group has only one |
| `d`  | Variable of the function (`variableId`)                                                          |

The field names in brackets are those the controller uses in `HLVal` and `getListFunctions` replies.

All values are transmitted as strings, also numbers (e.g. `"21.5"`). `---` means that there is no value, for example a temperature without a connected sensor. The integration parses numbers as integers or, failing that, as decimal numbers; any other text counts as no value. It writes numbers in the same format, e.g. `"21.5"`.

## Commands

### `login`

```json
{ "command": "login", "parameter": { "username": "…", "password": "…" } }
```

Reply on success, for example: `{"command": "login", "userId": 3}`. If the reply contains an `error` field with any value other than `null`, the login failed; the web app treats it the same way.

The controller can get into a state in which it refuses every login, for all users, until the heat pump is restarted.

### `addHotlink` (subscribe)

```json
{ "command": "addHotlink", "parameter": { "dap": "1.100.1.5" } }
```

The controller first acknowledges the subscription:

```json
{ "command": "addHotlink", "parameter": { "dap": "1.100.1.5" }, "retval": 0 }
```

It then sends the current value and, from then on, every change as `HLVal`. One `HLVal` can contain several values:

```json
{
  "command": "HLVal",
  "values": [
    {
      "dap": {
        "functionId": 1,
        "functiongroupId": 100,
        "unitId": 1,
        "variableId": 5
      },
      "path": "1.100.1.5",
      "result": "21.5",
      "type": 6
    }
  ]
}
```

The integration ignores the acknowledgement and uses only `path` and `result` of each value; entries whose `result` is not a string are skipped. The meaning of `type` is unknown; it differs between data points.

- There is no command to cancel a subscription; subscriptions end with the connection. The integration therefore only subscribes to the data points of enabled entities.
- The controller sometimes acknowledges a subscription without ever sending the value. The controller accepts repeated subscriptions to the same data point, so the integration repeats subscriptions without a value, first after 15 seconds and then with doubling intervals up to five minutes. The integration checks for missing values only when the current interval has passed; when a check finds all values present, the interval returns to 15 seconds.
- The controller sends no values for data points that the logged-in user may not access, for example circuits the user is not allowed to see.

### `setVMValue` (write)

```json
{
  "command": "setVMValue",
  "parameter": { "dap": "1.100.1.5", "value": "21.5" }
}
```

The integration does not wait for a reply; the changed value arrives as `HLVal` if the data point is subscribed. The integration only writes the setpoints and the heating/cooling flags listed below.

### `getListFunctions` (circuit list)

```json
{ "command": "getListFunctions", "parameter": { "listId": 1, "type": 2 } }
```

Reply:

```json
{
  "command": "getListFunctions",
  "parameter": { "listId": 1, "type": 2 },
  "retval": 0,
  "result": {
    "listfunctions": [{ "functionId": 1, "functiongroupId": 100, "unitId": 1 }]
  }
}
```

- List `1` contains the heating circuits (function group `100`), list `2` the warm-water circuits (function group `101`). `functionId` is the circuit number. The meaning of `type: 2` is unknown; the value is taken from the web app.
- The integration matches the reply to the request by `parameter.listId`. A `retval` other than `0` or a missing `listfunctions` list means the request failed. Entries without integer `functiongroupId` and `functionId` are skipped; `unitId` is ignored.
- If a request fails or reports no circuit of a kind, the integration enables circuit 1 of that kind.
- The lists contain the circuits that the **logged-in user may access**, not the installed circuits. A user without restrictions, such as the expert (installer) user, gets all six heating and both warm-water circuits. The web app uses these lists to decide which circuits its dashboard shows.
- Circuits that are not installed but that the user may access send default values, for example heating off and setpoints of 21.0 and 19.0 °C, and `---` as the current temperature.

## Data points used by the integration

### Heating circuits: `1.100.<n>.<variable>`, n = 1–6

| Variable | Meaning                            | Values                     | Written |
| -------- | ---------------------------------- | -------------------------- | ------- |
| 2        | Heating enabled                    | `0`, `1`                   | Yes     |
| 3        | Heating active                     | `0`, `1`                   | No      |
| 5        | Target room temperature            | °C, web app limit 0–40     | Yes     |
| 6        | Reduced (setback) room temperature | °C, web app limit 0–40     | Yes     |
| 100      | Current room temperature           | °C, `---` without a sensor | No      |
| 201      | Cooling enabled                    | `0`, `1`                   | Yes     |
| 202      | Cooling active                     | `0`, `1`                   | No      |

The HVAC mode of a climate entity is the combination of heating enabled and cooling enabled: off (`0`, `0`), heat (`1`, `0`), cool (`0`, `1`), and heat/cool (`1`, `1`). Any other combination, or a missing flag, gives an unknown mode. To change the mode, the integration writes the two flags one after the other, heating first. The current action is off if the mode is off, even if the controller still reports a circuit as active. Otherwise it is heating if heating is active (variable 3), cooling if cooling is active (variable 202), and idle if neither is active.

### Warm-water circuits: `1.101.<n>.<variable>`, n = 1–2

| Variable | Meaning                    | Values                     | Written |
| -------- | -------------------------- | -------------------------- | ------- |
| 5        | Target temperature         | °C, web app limit 0–99     | Yes     |
| 6        | Reduced target temperature | °C, web app limit 0–99     | Yes     |
| 20       | Current temperature        | °C, `---` without a sensor | No      |

### Heat pump

| Data point                               | Meaning                                                                                            | Values                                                                                                        |
| ---------------------------------------- | -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `1.120.0.2`                              | Heat pump state                                                                                    | List value `0`–`21`, see `HEAT_PUMP_STATES` in [`sensor.py`](../custom_components/greenline_lwse_v/sensor.py) |
| `1.120.0.56`                             | Heating mode                                                                                       | `0` standby, `1` summer, `2` reduced, `3` normal, `4` automatic                                               |
| `1.110.1.0`, `1.110.2.0`, `1.110.5.0`    | Outdoor, flow, and return temperature                                                              | °C                                                                                                            |
| `1.180.1.103`                            | Heat output                                                                                        | W                                                                                                             |
| `1.180.1.150`                            | Flow rate of the heat meter                                                                        | L/min                                                                                                         |
| `1.180.1.50`                             | Produced heat energy, total                                                                        | kWh                                                                                                           |
| `1.180.1.51`, `1.180.1.52`, `1.180.1.53` | Produced heat energy for heating, in the controller's bands up to 30 °C, 30–40 °C, and above 40 °C | kWh; the integration reports their sum, or no value if one is missing                                         |
| `1.180.1.54`, `1.180.1.55`               | Produced heat energy for warm water 1 and warm water 2                                             | kWh; readable whether or not the user may access the circuit                                                  |
| `1.180.1.58`                             | Produced heat energy for active cooling                                                            | kWh                                                                                                           |
| `1.180.0.43`                             | Compressor starts                                                                                  | Count                                                                                                         |
| `1.180.0.37`, `1.180.0.41`               | Compressor and backup heater operating hours                                                       | h                                                                                                             |

All of these data points can be read by a normal (non-expert) user.

### Other observed data points

The integration does not use these data points; they are listed for reference.

| Data point    | Meaning                                  | Values            |
| ------------- | ---------------------------------------- | ----------------- |
| `1.100.<n>.0` | Name of heating circuit _n_              | Text, URL-encoded |
| `1.101.<n>.0` | Operating mode of warm-water circuit _n_ | List value        |
| `1.180.1.56`  | Annual heat energy                       | kWh               |
| `1.180.1.57`  | Produced heat energy for the pool        | kWh               |

The controller does not calculate the total heat energy (`1.180.1.50`) as the sum of the individual counters; on the developer's heat pump the sum is about 2% higher.
