"""Disnake-style message command and cog primitives for Fluxer."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .bot import Bot

CommandCallback = Callable[..., Awaitable[None] | None]


class CommandError(Exception):
    """Base exception for command invocation errors."""


class BadArgument(CommandError):
    """Raised when a command argument cannot be converted."""


@dataclass(slots=True)
class Context:
    """Context supplied to a command callback."""

    bot: Bot
    message: dict[str, Any]
    command: Command

    @property
    def channel_id(self) -> str:
        return str(self.message["channel_id"])

    @property
    def guild_id(self) -> str | None:
        guild_id = self.message.get("guild_id")
        return str(guild_id) if guild_id is not None else None

    @property
    def author(self) -> dict[str, Any]:
        return self.message.get("author", {})

    @property
    def content(self) -> str:
        return str(self.message.get("content", ""))

    async def send(self, content: str) -> dict[str, Any]:
        """Send a message to the current channel."""
        return await self.bot.client.send_message(self.channel_id, content)

    async def reply(self, content: str) -> dict[str, Any]:
        """Send a message to the current channel."""
        return await self.send(content)


class Command:
    """A command callback registered on a bot or cog."""

    def __init__(
        self,
        callback: CommandCallback,
        *,
        name: str | None = None,
        description: str = "",
        slash: bool = False,
    ) -> None:
        self.callback = callback
        self.name = (name or callback.__name__).lower()
        self.description = description
        self.slash = slash
        self._validate_name()

    def _validate_name(self) -> None:
        if self.slash and self.name.startswith("/"):
            self.name = self.name[1:]
        if not self.name or any(char.isspace() for char in self.name):
            raise ValueError("command name must be a non-empty word")
        if "/" in self.name:
            raise ValueError("command name cannot contain '/'")

    def copy(self, callback: CommandCallback) -> Command:
        """Copy command metadata with a different (usually cog-bound) callback."""
        return Command(
            callback,
            name=self.name,
            description=self.description,
            slash=self.slash,
        )

    def __get__(self, instance: object | None, owner: type | None = None) -> Command:
        if instance is None:
            return self
        return self.copy(self.callback.__get__(instance, owner))  # type: ignore[arg-type]


def command(
    name: str | CommandCallback | None = None,
    *,
    description: str = "",
) -> Callable[[CommandCallback], Command] | Command:
    """Mark a function as a message-prefix command."""

    def decorator(callback: CommandCallback) -> Command:
        command_name = name if isinstance(name, str) else None
        return Command(callback, name=command_name, description=description)

    if callable(name):
        return decorator(name)
    return decorator


def slash_command(
    name: str | CommandCallback | None = None,
    *,
    description: str = "",
) -> Callable[[CommandCallback], Command] | Command:
    """Mark a function as a slash-shaped message command."""

    def decorator(callback: CommandCallback) -> Command:
        command_name = name if isinstance(name, str) else None
        return Command(
            callback,
            name=command_name,
            description=description,
            slash=True,
        )

    if callable(name):
        return decorator(name)
    return decorator


class Cog:
    """Base class for grouping command and Gateway event callbacks."""

    @staticmethod
    def command(
        name: str | CommandCallback | None = None,
        *,
        description: str = "",
    ) -> Callable[[CommandCallback], Command] | Command:
        return command(name, description=description)

    @staticmethod
    def slash_command(
        name: str | CommandCallback | None = None,
        *,
        description: str = "",
    ) -> Callable[[CommandCallback], Command] | Command:
        return slash_command(name, description=description)

    @staticmethod
    def listener(
        name: str | None = None,
    ) -> Callable[[CommandCallback], CommandCallback]:
        """Mark a cog method as a Gateway event listener."""

        def decorator(callback: CommandCallback) -> CommandCallback:
            setattr(callback, "__fluxer_listener_name__", name or callback.__name__)
            return callback

        return decorator


def command_parameters(callback: CommandCallback) -> list[inspect.Parameter]:
    """Return callback parameters, excluding the command context."""
    parameters = list(inspect.signature(callback).parameters.values())
    if not parameters:
        raise TypeError("command callback must accept a Context argument first")
    return parameters[1:]


def convert_arguments(
    callback: CommandCallback,
    raw_arguments: list[str],
) -> list[Any]:
    """Convert shell-tokenized command arguments using callback annotations."""
    try:
        from typing import get_type_hints

        hints = get_type_hints(callback)
    except (NameError, TypeError):
        hints = {}

    converted: list[Any] = []
    parameters = command_parameters(callback)
    argument_index = 0
    for parameter in parameters:
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            raise TypeError("command callbacks cannot use **kwargs")
        if parameter.kind == inspect.Parameter.KEYWORD_ONLY:
            if parameter.default is inspect.Parameter.empty:
                raise TypeError("required keyword-only command arguments are unsupported")
            continue

        annotation = hints.get(parameter.name, parameter.annotation)
        if parameter.kind == inspect.Parameter.VAR_POSITIONAL:
            while argument_index < len(raw_arguments):
                converted.append(_convert_one(raw_arguments[argument_index], annotation))
                argument_index += 1
            break
        if argument_index == len(raw_arguments):
            if parameter.default is inspect.Parameter.empty:
                raise BadArgument(f"missing required argument {parameter.name!r}")
            break

        try:
            converted.append(_convert_one(raw_arguments[argument_index], annotation))
        except (TypeError, ValueError) as error:
            raise BadArgument(
                f"could not convert {parameter.name!r}: {error}"
            ) from error
        argument_index += 1

    if argument_index < len(raw_arguments):
        raise BadArgument("too many command arguments")
    return converted


def _convert_one(value: str, annotation: Any) -> Any:
    from typing import Literal, Any as TypingAny, get_args, get_origin

    origin = get_origin(annotation)
    if origin is not None:
        options = get_args(annotation)
        if origin is Literal:
            for option in options:
                if isinstance(option, str) and value == option:
                    return option
                if str(option).lower() == value.lower():
                    return option
            raise ValueError("expected one of: " + ", ".join(str(option) for option in options))
        if type(None) in options and value.lower() in {"none", "null"}:
            return None
        candidates = [option for option in options if option is not type(None)]
        if candidates:
            errors: list[Exception] = []
            for candidate in candidates:
                try:
                    return _convert_one(value, candidate)
                except (TypeError, ValueError) as error:
                    errors.append(error)
            raise ValueError(" or ".join(str(error) for error in errors))
    if annotation in (inspect.Parameter.empty, str, "str", Any, TypingAny):
        return value
    if annotation in (int, "int"):
        return int(value)
    if annotation in (float, "float"):
        return float(value)
    if annotation in (bool, "bool"):
        normalized = value.lower()
        if normalized not in {"true", "false"}:
            raise ValueError("expected true or false")
        return normalized == "true"
    return annotation(value)

