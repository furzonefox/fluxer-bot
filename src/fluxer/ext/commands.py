"""Disnake-like commands namespace."""

from ..bot import Bot
from ..commands import BadArgument, Cog, Command, CommandError, Context, command, slash_command

__all__ = [
    "BadArgument",
    "Bot",
    "Cog",
    "Command",
    "CommandError",
    "Context",
    "command",
    "slash_command",
]
