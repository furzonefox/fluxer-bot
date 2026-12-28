"""Gateway client and message-based slash command framework."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import shlex
from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp

from .client import Client, FluxerError
from .commands import (
    BadArgument,
    Cog,
    Command,
    CommandCallback,
    CommandError,
    Context,
    convert_arguments,
)

logger = logging.getLogger("fluxer")
EventHandler = Callable[..., Awaitable[None] | None]
CommandContext = Context


class Bot:
    """Connect to Fluxer's Gateway and respond to message-based slash commands."""

    def __init__(
        self,
        token: str,
        base_url: str = "https://fluxer.com/api",
        *,
        reconnect: bool = True,
        command_prefix: str | Sequence[str] = "!",
    ) -> None:
        if isinstance(command_prefix, str):
            prefixes = (command_prefix,)
        else:
            prefixes = tuple(command_prefix)
        if not prefixes or any(not prefix for prefix in prefixes):
            raise ValueError("command_prefix must contain at least one non-empty prefix")
        self.client = Client(token, base_url)
        self.reconnect = reconnect
        self.command_prefix = prefixes
        self._handlers: dict[str, list[EventHandler]] = {}
        self._commands: dict[str, Command] = {}
        self._cogs: dict[str, Cog] = {}
        self._gateway: aiohttp.ClientWebSocketResponse | None = None
        self._closed = False
        self._session_id: str | None = None
        self._sequence: int | None = None
        self._gateway_url: str | None = None

    def event(
        self,
        name: str | EventHandler | None = None,
    ) -> Callable[[EventHandler], EventHandler] | EventHandler:
        """Register an event using a name or an ``on_ready``-style function."""

        def decorator(callback: EventHandler) -> EventHandler:
            event_name = name if isinstance(name, str) else callback.__name__
            if event_name.startswith("on_"):
                event_name = event_name[3:]
            self.add_listener(event_name, callback)
            return callback

        if callable(name):
            return decorator(name)
        return decorator

    def add_listener(self, name: str, callback: EventHandler) -> None:
        name = name[3:] if name.lower().startswith("on_") else name
        self._handlers.setdefault(name.upper(), []).append(callback)

    def command(
        self,
        name: str | CommandCallback | None = None,
        *,
        description: str = "",
    ) -> Callable[[CommandCallback], Command] | Command:
        """Register a command invoked with ``command_prefix``."""
        return self._command_decorator(name, description=description, slash=False)

    def slash_command(
        self,
        name: str | CommandCallback | None = None,
        *,
        description: str = "",
    ) -> Callable[[CommandCallback], Command] | Command:
        """Register a local slash-shaped message command.

        Fluxer currently documents no native application-command interaction
        endpoint, so slash commands are parsed from ordinary message content.
        """
        return self._command_decorator(name, description=description, slash=True)

    def _command_decorator(
        self,
        name: str | CommandCallback | None,
        *,
        description: str,
        slash: bool,
    ) -> Callable[[CommandCallback], Command] | Command:
        def register(callback: CommandCallback) -> Command:
            if isinstance(callback, Command):
                command = callback
            else:
                command_name = name if isinstance(name, str) else None
                command = Command(
                    callback,
                    name=command_name,
                    description=description,
                    slash=slash,
                )
            if command.name in self._commands:
                raise ValueError(f"command {command.name!r} is already registered")
            self._commands[command.name] = command
            return command

        if callable(name):
            return register(name)
        return register

    async def add_cog(self, cog: Cog) -> None:
        """Register a cog's commands and decorated Gateway listeners."""
        cog_name = type(cog).__name__
        if cog_name in self._cogs:
            raise ValueError(f"cog {cog_name!r} is already registered")

        new_commands: list[Command] = []
        new_listeners: list[tuple[str, EventHandler]] = []
        for attribute_name in dir(cog):
            attribute = getattr(cog, attribute_name)
            if isinstance(attribute, Command):
                if attribute.name in self._commands:
                    raise ValueError(f"command {attribute.name!r} is already registered")
                new_commands.append(attribute)
            listener_name = getattr(attribute, "__fluxer_listener_name__", None)
            if listener_name:
                event_name = listener_name[3:] if listener_name.startswith("on_") else listener_name
                new_listeners.append((event_name, attribute))

        self._cogs[cog_name] = cog
        for command in new_commands:
            self._commands[command.name] = command
        for event_name, callback in new_listeners:
            self.add_listener(event_name, callback)

    async def remove_cog(self, name: str) -> Cog | None:
        """Unregister a cog and its commands and listeners."""
        cog = self._cogs.pop(name, None)
        if cog is None:
            return None
        for attribute_name in dir(cog):
            attribute = getattr(cog, attribute_name)
            if isinstance(attribute, Command):
                self._commands.pop(attribute.name, None)
            listener_name = getattr(attribute, "__fluxer_listener_name__", None)
            if listener_name:
                event_name = listener_name[3:] if listener_name.startswith("on_") else listener_name
                handlers = self._handlers.get(event_name.upper(), [])
                if attribute in handlers:
                    handlers.remove(attribute)
        return cog

    def get_cog(self, name: str) -> Cog | None:
        return self._cogs.get(name)

    def get_command(self, name: str) -> Command | None:
        return self._commands.get(name.lower())

    async def start(self) -> None:
        """Connect to Fluxer and run until cancelled or explicitly closed."""
        self._closed = False
        try:
            gateway_info = await self.client.get_gateway()
            self._gateway_url = str(gateway_info["url"])
            retry_delay = 1.0
            while not self._closed:
                try:
                    await self._connect_once()
                    retry_delay = 1.0
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    if not self.reconnect or self._closed:
                        raise
                    logger.exception("Fluxer Gateway connection failed")
                if self._closed or not self.reconnect:
                    break
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 30.0)
        finally:
            await self.client.close()

    async def close(self) -> None:
        """Stop the Gateway connection and close the HTTP client."""
        self._closed = True
        if self._gateway is not None and not self._gateway.closed:
            await self._gateway.close()
        await self.client.close()

    async def send_gateway_command(self, opcode: int, data: Any) -> None:
        """Send a raw Fluxer Gateway command, used by voice support."""
        if self._gateway is None or self._gateway.closed:
            raise FluxerError("Gateway is not connected")
        await self._gateway.send_json({"op": opcode, "d": data})

    async def _connect_once(self) -> None:
        if self._gateway_url is None:
            raise FluxerError("Gateway URL has not been discovered")
        gateway_url = self._with_gateway_parameters(self._gateway_url)
        session = await self.client._get_session()
        async with session.ws_connect(gateway_url, heartbeat=None) as websocket:
            self._gateway = websocket
            first = await websocket.receive()
            if first.type != aiohttp.WSMsgType.TEXT:
                raise FluxerError("Gateway did not send a JSON Hello payload")
            try:
                hello = json.loads(first.data)
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise FluxerError("Gateway sent an invalid JSON Hello payload") from error
            if not isinstance(hello, dict):
                raise FluxerError("Gateway sent an invalid Hello payload")
            if hello.get("op") != 10:
                raise FluxerError("Gateway's first payload was not Hello (opcode 10)")
            heartbeat = asyncio.create_task(
                self._heartbeat(websocket, hello["d"]["heartbeat_interval"])
            )
            try:
                if self._session_id is not None and self._sequence is not None:
                    await websocket.send_json(
                        {
                            "op": 6,
                            "d": {
                                "token": self.client.token,
                                "session_id": self._session_id,
                                "seq": self._sequence,
                            },
                        }
                    )
                else:
                    await websocket.send_json(
                        {
                            "op": 2,
                            "d": {
                                "token": self.client.token,
                                "properties": {
                                    "os": "python",
                                    "browser": "fluxer-bot",
                                    "device": "python",
                                },
                            },
                        }
                    )
                await self._read_gateway(websocket)
            finally:
                heartbeat.cancel()
                try:
                    await heartbeat
                except asyncio.CancelledError:
                    pass
                self._gateway = None

    async def _heartbeat(
        self,
        websocket: aiohttp.ClientWebSocketResponse,
        interval_ms: int,
    ) -> None:
        while not websocket.closed and not self._closed:
            await asyncio.sleep(interval_ms / 1000)
            if not websocket.closed:
                await websocket.send_json({"op": 1, "d": self._sequence})

    async def _read_gateway(
        self,
        websocket: aiohttp.ClientWebSocketResponse,
    ) -> None:
        async for message in websocket:
            if message.type in (
                aiohttp.WSMsgType.CLOSED,
                aiohttp.WSMsgType.CLOSE,
                aiohttp.WSMsgType.ERROR,
            ):
                break
            if message.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                try:
                    payload = json.loads(message.data)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    logger.warning("Ignoring malformed Gateway payload")
                    continue
            else:
                continue
            if not isinstance(payload, dict):
                logger.warning("Ignoring non-object Gateway payload")
                continue

            opcode = payload.get("op")
            if opcode == 0:
                self._sequence = payload.get("s", self._sequence)
                event_name = payload.get("t")
                data = payload.get("d", {})
                if event_name == "READY":
                    self._session_id = data.get("session_id")
                await self._dispatch(str(event_name), data)
            elif opcode == 1:
                await websocket.send_json({"op": 1, "d": self._sequence})
            elif opcode == 7:
                return
            elif opcode == 9:
                if not payload.get("d"):
                    self._session_id = None
                    self._sequence = None
                return

    async def _dispatch(self, name: str, data: dict[str, Any]) -> None:
        for callback in self._handlers.get(name.upper(), []):
            try:
                result = callback(data)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("Error in %s event handler", name)
        if name.upper() == "MESSAGE_CREATE":
            await self._dispatch_slash_command(data)

    async def _dispatch_slash_command(self, message: dict[str, Any]) -> None:
        author = message.get("author", {})
        if author.get("bot") or not isinstance(message.get("content"), str):
            return
        try:
            parts = shlex.split(message["content"])
        except ValueError:
            logger.warning("Ignoring malformed command message")
            return
        if not parts:
            return
        slash = parts[0].startswith("/")
        if slash:
            command_name = parts[0][1:].lower()
        else:
            prefix = next(
                (
                    candidate
                    for candidate in sorted(self.command_prefix, key=len, reverse=True)
                    if parts[0].startswith(candidate)
                ),
                None,
            )
            if prefix is None:
                return
            command_name = parts[0][len(prefix):].lower()
        command = self._commands.get(command_name)
        if command is not None and command.slash != slash:
            return
        if command is None:
            return
        context = Context(self, message, command)
        try:
            converted = convert_arguments(command.callback, parts[1:])
            result = command.callback(context, *converted)
            if inspect.isawaitable(result):
                await result
        except BadArgument as error:
            await context.send(f"Invalid arguments: {error}")
            await self._dispatch_command_error(context, error, log_if_unhandled=False)
        except (CommandError, ValueError, TypeError) as error:
            await self._dispatch_command_error(context, error)
        except Exception as error:
            await self._dispatch_command_error(context, error)

    async def _dispatch_command_error(
        self,
        context: Context,
        error: Exception,
        *,
        log_if_unhandled: bool = True,
    ) -> None:
        handlers = self._handlers.get("COMMAND_ERROR", [])
        if not handlers:
            if log_if_unhandled:
                logger.error(
                    "Error invoking command %s",
                    context.command.name,
                    exc_info=(type(error), error, error.__traceback__),
                )
            return
        for callback in handlers:
            result = callback(context, error)  # type: ignore[call-arg]
            if inspect.isawaitable(result):
                await result

    @staticmethod
    def _with_gateway_parameters(url: str) -> str:
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query.update({"v": "1", "encoding": "json"})
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
        )
