import unittest
from typing import Optional, Union

from fluxer_bot import Bot, Cog
from fluxer_bot.commands import convert_arguments
from fluxer_bot.ext import commands


class _FakeClient:
    def __init__(self) -> None:
        self.messages: list[dict[str, str]] = []

    async def send_message(self, channel_id: str, content: str) -> dict[str, str]:
        message = {"channel_id": channel_id, "content": content}
        self.messages.append(message)
        return message


class SlashCommandTests(unittest.IsolatedAsyncioTestCase):
    def test_optional_and_union_arguments_convert(self) -> None:
        async def optional_command(ctx, value: Optional[int]):
            pass

        async def union_command(ctx, value: Union[int, float]):
            pass

        self.assertEqual(convert_arguments(optional_command, ["none"]), [None])
        self.assertEqual(convert_arguments(union_command, ["1.25"]), [1.25])

    async def test_longest_prefix_is_used(self) -> None:
        bot = Bot("test-token", command_prefix=("!", "!ad"))
        bot.client = _FakeClient()
        received: list[str] = []

        @bot.command("admin")
        async def admin(ctx):
            received.append("admin")

        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": "!admin admin",
                "author": {"id": "user-1"},
            },
        )
        self.assertFalse(received)

    async def test_add_listener_accepts_on_prefixed_names(self) -> None:
        bot = Bot("test-token")
        received: list[dict[str, str]] = []

        @bot.event("on_ready")
        async def ready(data):
            received.append(data)

        await bot._dispatch("READY", {"user": {"id": "bot-1"}})
        self.assertEqual(received, [{"user": {"id": "bot-1"}}])

    async def test_message_command_converts_arguments_and_replies(self) -> None:
        bot = Bot("test-token")
        bot.client = _FakeClient()
        replies: list[dict[str, str]] = []

        @bot.slash_command("sum")
        async def sum_command(ctx, first: int, second: int):
            replies.append(await ctx.reply(str(first + second)))

        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": "/sum 2 3",
                "author": {"id": "user-1"},
            },
        )

        self.assertEqual(replies, [{"channel_id": "channel-1", "content": "5"}])

    async def test_quoted_arguments_are_parsed(self) -> None:
        bot = Bot("test-token")
        bot.client = _FakeClient()
        received: list[str] = []

        @bot.slash_command("echo")
        async def echo(ctx, text: str):
            received.append(text)

        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": '/echo "hello Fluxer"',
                "author": {"id": "user-1"},
            },
        )

        self.assertEqual(received, ["hello Fluxer"])

    async def test_bot_authored_messages_do_not_run_commands(self) -> None:
        bot = Bot("test-token")
        bot.client = _FakeClient()
        called = False

        @bot.slash_command("ping")
        async def ping(ctx):
            nonlocal called
            called = True

        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": "/ping",
                "author": {"id": "bot-1", "bot": True},
            },
        )

        self.assertFalse(called)

    async def test_invalid_arguments_get_a_reply_instead_of_stopping_dispatch(self) -> None:
        bot = Bot("test-token")
        client = _FakeClient()
        bot.client = client

        @bot.slash_command("sum")
        async def sum_command(ctx, first: int):
            await ctx.reply(str(first))

        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": "/sum not-a-number",
                "author": {"id": "user-1"},
            },
        )

        self.assertIn("Invalid arguments", client.messages[0]["content"])

    async def test_gateway_url_keeps_existing_query(self) -> None:
        url = Bot._with_gateway_parameters("wss://gateway.example/ws?existing=yes")
        self.assertIn("existing=yes", url)
        self.assertIn("v=1", url)
        self.assertIn("encoding=json", url)

    async def test_prefix_command_uses_disnake_style_context(self) -> None:
        bot = Bot("test-token", command_prefix="!")
        client = _FakeClient()
        bot.client = client

        @bot.command()
        async def greet(ctx, name: str = "there"):
            await ctx.send(f"Hello, {name}!")

        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": '!greet "Fluxer user"',
                "author": {"id": "user-1"},
            },
        )

        self.assertEqual(client.messages[0]["content"], "Hello, Fluxer user!")

    async def test_cog_commands_and_listeners_register_and_remove(self) -> None:
        bot = commands.Bot("test-token")
        client = _FakeClient()
        bot.client = client

        class GreetingCog(Cog):
            @commands.command()
            async def greet(self, ctx, name: str):
                await ctx.send(f"Hello, {name}!")

            @Cog.listener()
            async def on_message_create(self, message):
                if message.get("content") == "trigger":
                    await bot.client.send_message(message["channel_id"], "heard")

        cog = GreetingCog()
        await bot.add_cog(cog)
        self.assertIs(bot.get_cog("GreetingCog"), cog)

        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": "!greet Fluxer",
                "author": {"id": "user-1"},
            },
        )
        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": "trigger",
                "author": {"id": "user-1"},
            },
        )
        self.assertEqual(
            [message["content"] for message in client.messages],
            ["Hello, Fluxer!", "heard"],
        )

        await bot.remove_cog("GreetingCog")
        self.assertIsNone(bot.get_command("greet"))
        await bot._dispatch(
            "MESSAGE_CREATE",
            {
                "channel_id": "channel-1",
                "content": "trigger",
                "author": {"id": "user-1"},
            },
        )
        self.assertEqual(len(client.messages), 2)


if __name__ == "__main__":
    unittest.main()
