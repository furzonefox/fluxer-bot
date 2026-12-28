# Fluxer Bot

An async Python bot library with a command API inspired by disnake: a `Bot`,
prefix commands, slash-shaped commands, cogs, and Gateway event listeners.

## Installation

```bash
python -m pip install fluxer-bot
```

For voice support, install the optional extra and `ffmpeg`:

```bash
python -m pip install "fluxer-bot[voice]"
```

## Quick start

```python
import asyncio

from fluxer.ext import commands

bot = commands.Bot("YOUR_BOT_TOKEN", command_prefix="!")


@bot.event
async def on_ready(data):
    print(f"Connected as {data['user']['username']}")


@bot.command()
async def ping(ctx):
    await ctx.send("Pong!")


@bot.slash_command(description="Add two numbers")
async def add(ctx, first: int, second: int):
    await ctx.send(str(first + second))


class Greeter(commands.Cog):
    @commands.command()
    async def hello(self, ctx, name: str = "there"):
        await ctx.reply(f"Hello, {name}!")

    @commands.Cog.listener()
    async def on_message_create(self, message):
        if message.get("content") == "hello bot":
            await bot.client.send_message(message["channel_id"], "Hello!")


async def main():
    await bot.add_cog(Greeter())
    await bot.start()


asyncio.run(main())
```

`ctx.send()` and `ctx.reply()` send a channel message. Arguments are parsed
using shell-style quoting and converted from `str`, `int`, `float`, `bool`, and
common optional and union type annotations. Command errors are logged, or can
be handled with `@bot.event` and
`async def on_command_error(ctx, error): ...`.

## Slash command limitation

`@bot.slash_command()` follows a disnake-like decorator shape, but Fluxer's
currently documented bot API does not expose native application-command
registration or interaction callbacks. This implementation therefore parses
`/add 2 3` from an ordinary message; it will **not** show up in Fluxer's slash
command picker. Prefix commands such as `!ping` are also ordinary messages.

## Voice

```python
from fluxer import VoiceClient

voice = VoiceClient(bot)
await voice.join(guild_id="GUILD_ID", channel_id="VOICE_CHANNEL_ID")
await voice.play("welcome.mp3")
await voice.disconnect()
```

Voice media is delivered through LiveKit. `VoiceClient.play()` decodes audio to
48 kHz stereo PCM with `ffmpeg`.

## Main API

- `commands.Bot(token, command_prefix="!")`: Gateway bot and command registry.
- `@bot.command()` / `@commands.command()`: prefix command decorators.
- `@bot.slash_command()` / `@commands.slash_command()`: local slash-shaped
  message command decorators.
- `commands.Cog`: group commands and Gateway listeners; register with
  `await bot.add_cog(cog)`.
- `@bot.event` and `@commands.Cog.listener()`: Gateway dispatch listeners.
- `Client`: direct HTTP API requests, gateway discovery, and message sending.
- `VoiceClient`: join a voice channel, play audio, and disconnect.

The HTTP API defaults to `https://fluxer.com/api`; pass `base_url` to `Bot` or
`Client` to target another Fluxer instance.

## Creation
This library has been created via Github's copilot and has not yet been fully tested of its capabilities.
The repo has been created solely to publish it to PyPI for easy installation and usage.

If you don't trust what has been created or dislike AI, you're free to roam elsewhere: this has only been created for those who want to create Fluxer bots like they do on Discord.
Mostly inspired by the `disnake` python package.
