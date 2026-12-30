"""WebSocket client for the Greenline LWSE-V MControl2 controller."""

import asyncio
from collections.abc import Callable
from contextlib import suppress
import json
import logging
from typing import Any

import aiohttp
from yarl import URL

from .const import PORT

_LOGGER = logging.getLogger(__name__)

# Time to wait for the controller to answer a request.
RESPONSE_TIMEOUT = 10
RECONNECT_DELAY = 30
# The controller occasionally acknowledges a subscription without sending the
# current value. Subscriptions without a value are repeated with growing delays.
VALUE_RETRY_DELAY = 15
VALUE_RETRY_MAX_DELAY = 300


class GreenlineLWSEError(Exception):
    """Base error for the Greenline API client."""


class GreenlineLWSEAuthError(GreenlineLWSEError):
    """Raised when authentication with the device fails."""


class GreenlineLWSEConnectionError(GreenlineLWSEError):
    """Raised when the connection to the device fails or is lost."""


class GreenlineLWSEWrongDeviceError(GreenlineLWSEConnectionError):
    """Raised when a controller with another serial answers."""


async def async_get_serial(session: aiohttp.ClientSession, host: str) -> str:
    """Read the serial of the controller, which does not require a login."""
    url = URL.build(scheme="http", host=host, path="/serial.html")
    timeout = aiohttp.ClientTimeout(total=RESPONSE_TIMEOUT)
    try:
        async with session.get(url, timeout=timeout) as response:
            response.raise_for_status()
            serial = (await response.read()).decode(errors="replace").strip()
    except (aiohttp.ClientError, TimeoutError) as err:
        raise GreenlineLWSEConnectionError(
            f"Could not retrieve controller serial: {err}"
        ) from err
    if not serial:
        raise GreenlineLWSEConnectionError("Controller returned an empty serial")
    return serial


class GreenlineLWSEClient:
    """Client for the MControl2 WebSocket JSON protocol."""

    def __init__(
        self,
        *,
        session: aiohttp.ClientSession,
        host: str,
        username: str,
        password: str,
        on_data: Callable[[dict[str, str]], None],
        on_connection_lost: Callable[[Exception], None],
        serial: str | None = None,
    ) -> None:
        """Initialize the client; with a serial, it only logs in to that controller."""
        self._session = session
        self._host = host
        self._username = username
        self._password = password
        self._on_data = on_data
        self._on_connection_lost = on_connection_lost
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._subscriptions: set[str] = set()
        self._received: set[str] = set()
        self._pending_login: asyncio.Future[str | None] | None = None
        self._pending_lists: dict[
            int, asyncio.Future[list[tuple[int, int]] | None]
        ] = {}
        self._serial = serial
        self._logged_in = False
        self._stopped = asyncio.Event()

    async def async_connect(self) -> str:
        """Open the connection, log in, subscribe, and return the controller serial."""
        serial = await self._async_connect_and_login()
        for dap in sorted(self._subscriptions):
            await self._async_add_hotlink(dap)
        return serial

    async def async_disconnect(self) -> None:
        """Close the connection."""
        self._stopped.set()
        await self._async_close_websocket()

    @property
    def connected(self) -> bool:
        """Return whether the connection is open and the controller accepted the login."""
        return self._logged_in and self._ws is not None and not self._ws.closed

    @property
    def subscriptions(self) -> frozenset[str]:
        """Return the subscribed data points."""
        return frozenset(self._subscriptions)

    async def async_subscribe(self, dap: str) -> None:
        """Subscribe to data-point updates, now if connected and after reconnecting.

        The controller cannot cancel subscriptions; they end with the connection.
        """
        if dap in self._subscriptions:
            return
        self._subscriptions.add(dap)
        if self.connected:
            await self._async_add_hotlink(dap)

    async def async_get_list_functions(self, list_id: int) -> list[tuple[int, int]]:
        """Return the (function group, function) entries of a controller list.

        Lists 1 and 2 hold the heating and warm-water circuits the user can access.
        Only call this while async_run is not reading from the connection.
        """
        if (ws := self._ws) is None:
            raise GreenlineLWSEConnectionError("Not connected")
        pending: asyncio.Future[list[tuple[int, int]] | None]
        pending = asyncio.get_running_loop().create_future()
        self._pending_lists[list_id] = pending
        try:
            await self._async_send(
                {
                    "command": "getListFunctions",
                    "parameter": {"listId": list_id, "type": 2},
                }
            )
            entries = await self._async_receive_until(ws, pending, f"list {list_id}")
        finally:
            del self._pending_lists[list_id]
        if entries is None:
            raise GreenlineLWSEError(
                f"Controller rejected the request for list {list_id}"
            )
        return entries

    async def async_set_value(self, dap: str, value: float | str) -> None:
        """Set a data-point value on the device.

        The controller ignores writes before the login, so they are refused here.
        """
        if not self.connected:
            raise GreenlineLWSEConnectionError("Not connected")
        await self._async_send(
            {"command": "setVMValue", "parameter": {"dap": dap, "value": str(value)}}
        )

    async def async_run(self) -> None:
        """Maintain the connection until it is explicitly disconnected."""
        self._stopped.clear()
        while not self._stopped.is_set():
            try:
                if not self.connected:
                    await self.async_connect()
                if self._stopped.is_set():
                    # Disconnected while the connection was being established.
                    await self._async_close_websocket()
                    return
                retry = asyncio.create_task(self._async_request_missing_values())
                try:
                    await self._async_receive_forever()
                finally:
                    retry.cancel()
                    await asyncio.wait([retry])
            except GreenlineLWSEAuthError as err:
                if not self._stopped.is_set():
                    self._on_connection_lost(err)
                return
            except GreenlineLWSEConnectionError as err:
                if self._stopped.is_set():
                    return
                await self._async_close_websocket()
                self._on_connection_lost(err)
                with suppress(TimeoutError):
                    async with asyncio.timeout(RECONNECT_DELAY):
                        await self._stopped.wait()

    async def _async_request_missing_values(self) -> None:
        """Repeat subscriptions until the controller has sent a value for each."""
        delay: float = VALUE_RETRY_DELAY
        while True:
            await asyncio.sleep(delay)
            if not (missing := self._subscriptions - self._received):
                delay = VALUE_RETRY_DELAY
                continue
            _LOGGER.debug("Requesting values not received yet: %s", sorted(missing))
            try:
                for dap in sorted(missing):
                    await self._async_add_hotlink(dap)
            except GreenlineLWSEConnectionError:
                return
            delay = min(delay * 2, VALUE_RETRY_MAX_DELAY)

    async def _async_connect_and_login(self) -> str:
        """Open the WebSocket connection and wait for the login response."""
        url = URL.build(scheme="ws", host=self._host, port=PORT)
        self._logged_in = False
        try:
            async with asyncio.timeout(RESPONSE_TIMEOUT):
                ws = self._ws = await self._session.ws_connect(url, heartbeat=30)
        except TimeoutError as err:
            raise GreenlineLWSEConnectionError(
                "Timed out opening the WebSocket connection"
            ) from err
        except aiohttp.ClientError as err:
            raise GreenlineLWSEConnectionError(str(err)) from err

        pending_login: asyncio.Future[str | None]
        pending_login = asyncio.get_running_loop().create_future()
        self._pending_login = pending_login
        try:
            serial = await async_get_serial(self._session, self._host)
            if self._serial is not None and serial != self._serial:
                raise GreenlineLWSEWrongDeviceError(
                    "A controller with a different serial answered"
                )
            await self._async_send_frame(f"serial?{serial}")
            await self._async_send(
                {
                    "command": "login",
                    "parameter": {
                        "username": self._username,
                        "password": self._password,
                    },
                }
            )
            error = await self._async_receive_until(ws, pending_login, "login response")
            if error is not None:
                raise GreenlineLWSEAuthError(error)
        except GreenlineLWSEError:
            await self._async_close_websocket()
            raise
        else:
            self._serial = serial
            self._logged_in = True
            self._received.clear()
            return serial
        finally:
            self._pending_login = None

    async def _async_receive_until[T](
        self,
        ws: aiohttp.ClientWebSocketResponse,
        reply: asyncio.Future[T],
        description: str,
    ) -> T:
        """Process incoming messages until the reply has arrived, and return it."""
        try:
            async with asyncio.timeout(RESPONSE_TIMEOUT):
                while not reply.done():
                    self._handle_ws_message(await self._async_receive(ws))
        except TimeoutError as err:
            raise GreenlineLWSEConnectionError(
                f"Timed out waiting for {description}"
            ) from err
        return reply.result()

    async def _async_receive_forever(self) -> None:
        """Read and process messages until the connection is closed."""
        if self._ws is None:
            raise GreenlineLWSEConnectionError("Not connected")
        ws = self._ws
        while True:
            self._handle_ws_message(await self._async_receive(ws))

    async def _async_receive(
        self, ws: aiohttp.ClientWebSocketResponse
    ) -> aiohttp.WSMessage:
        """Receive a WebSocket message, translating transport errors."""
        try:
            return await ws.receive()
        except (aiohttp.ClientError, ConnectionError) as err:
            raise GreenlineLWSEConnectionError(str(err)) from err

    def _handle_ws_message(self, msg: aiohttp.WSMessage) -> None:
        """Handle a single WebSocket message."""
        if msg.type is aiohttp.WSMsgType.TEXT:
            self._handle_payload(msg.data)
        elif msg.type in (
            aiohttp.WSMsgType.ERROR,
            aiohttp.WSMsgType.CLOSE,
            aiohttp.WSMsgType.CLOSED,
        ):
            raise GreenlineLWSEConnectionError("Connection to the device was closed")

    def _handle_payload(self, raw: str) -> None:
        """Parse and dispatch a single text payload from the device."""
        if not raw.startswith(("#", "@")):
            _LOGGER.debug("Ignoring message with an invalid frame prefix: %s", raw)
            return
        try:
            message = json.loads(raw[1:])
        except ValueError:
            _LOGGER.debug("Ignoring message that could not be parsed: %s", raw)
            return

        if not isinstance(message, dict):
            _LOGGER.debug("Ignoring malformed message: %s", raw)
            return

        command = message.get("command")
        if command == "login":
            # The web app treats any error field, whatever its type, as a failed login.
            error = message.get("error")
            if self._pending_login is not None and not self._pending_login.done():
                self._pending_login.set_result(None if error is None else str(error))
        elif command == "getListFunctions":
            self._handle_list_functions(message)
        elif command == "HLVal" and isinstance(message.get("values"), list):
            values = {
                value["path"]: value["result"]
                for value in message["values"]
                if isinstance(value, dict)
                and isinstance(value.get("path"), str)
                and isinstance(value.get("result"), str)
            }
            if values:
                self._received.update(values)
                self._on_data(values)

    def _handle_list_functions(self, message: dict[str, Any]) -> None:
        """Complete a pending list request; malformed or failed replies yield None."""
        parameter = message.get("parameter")
        list_id = parameter.get("listId") if isinstance(parameter, dict) else None
        pending = self._pending_lists.get(list_id) if isinstance(list_id, int) else None
        if pending is None or pending.done():
            return
        result = message.get("result")
        functions = result.get("listfunctions") if isinstance(result, dict) else None
        if message.get("retval") != 0 or not isinstance(functions, list):
            pending.set_result(None)
            return
        pending.set_result(
            [
                (function["functiongroupId"], function["functionId"])
                for function in functions
                if isinstance(function, dict)
                and isinstance(function.get("functiongroupId"), int)
                and isinstance(function.get("functionId"), int)
            ]
        )

    async def _async_add_hotlink(self, dap: str) -> None:
        """Ask the controller for the value and future changes of a data point."""
        await self._async_send({"command": "addHotlink", "parameter": {"dap": dap}})

    async def _async_send(self, payload: dict[str, Any]) -> None:
        """Send a JSON payload to the device."""
        await self._async_send_frame(json.dumps(payload))

    async def _async_send_frame(self, payload: str) -> None:
        """Send a framed protocol payload to the device."""
        if self._ws is None:
            raise GreenlineLWSEConnectionError("Not connected")
        try:
            await self._ws.send_str(f"#{payload}\n")
        except (aiohttp.ClientError, ConnectionError) as err:
            raise GreenlineLWSEConnectionError(str(err)) from err

    async def _async_close_websocket(self) -> None:
        """Close and clear the current WebSocket connection."""
        self._logged_in = False
        ws, self._ws = self._ws, None
        if ws is not None and not ws.closed:
            await ws.close()
