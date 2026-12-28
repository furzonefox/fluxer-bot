"""Optional LiveKit voice support for Fluxer bots."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import Any

from .bot import Bot
from .client import FluxerError

logger = logging.getLogger("fluxer_bot.voice")


class VoiceClient:
    """Join a Fluxer voice channel and publish audio through LiveKit."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.room: Any = None
        self.guild_id: str | None = None
        self.channel_id: str | None = None
        self._playing = False

    async def join(
        self,
        guild_id: str,
        channel_id: str,
        *,
        timeout: float = 15.0,
        self_mute: bool = False,
        self_deaf: bool = False,
    ) -> None:
        """Join a guild voice channel using the grant delivered by the Gateway."""
        if self.room is not None:
            raise FluxerError("Voice client is already connected")
        grant_future: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )

        def on_server_update(data: dict[str, Any]) -> None:
            if (
                str(data.get("guild_id")) == str(guild_id)
                and str(data.get("channel_id")) == str(channel_id)
                and not grant_future.done()
            ):
                grant_future.set_result(data)

        self.bot.add_listener("VOICE_SERVER_UPDATE", on_server_update)
        try:
            await self.bot.send_gateway_command(
                4,
                {
                    "guild_id": str(guild_id),
                    "channel_id": str(channel_id),
                    "self_mute": self_mute,
                    "self_deaf": self_deaf,
                },
            )
            grant = await asyncio.wait_for(grant_future, timeout)
        finally:
            listeners = self.bot._handlers.get("VOICE_SERVER_UPDATE", [])
            with contextlib.suppress(ValueError):
                listeners.remove(on_server_update)

        endpoint = grant.get("endpoint")
        token = grant.get("token")
        if not endpoint or not token:
            raise FluxerError("Fluxer returned a voice grant without an endpoint or token")
        if grant.get("p2p"):
            raise FluxerError("Peer-to-peer voice grants are not supported")
        try:
            from livekit import rtc
        except ImportError as error:
            raise RuntimeError(
                "Voice support requires the optional dependency: pip install fluxer-bot[voice]"
            ) from error

        room = rtc.Room()
        await room.connect(endpoint, token)
        self.room = room
        self.guild_id = str(guild_id)
        self.channel_id = str(channel_id)

    async def play(self, source: str | Path) -> None:
        """Decode an audio file with ffmpeg and publish it to the connected room."""
        if self.room is None:
            raise FluxerError("Join a voice channel before playing audio")
        if self._playing:
            raise FluxerError("Audio is already playing")
        try:
            from livekit import rtc
        except ImportError as error:
            raise RuntimeError(
                "Voice support requires the optional dependency: pip install fluxer-bot[voice]"
            ) from error

        self._playing = True
        process: asyncio.subprocess.Process | None = None
        try:
            try:
                process = await asyncio.create_subprocess_exec(
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-i",
                    str(source),
                    "-f",
                    "s16le",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "pipe:1",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            except FileNotFoundError as error:
                raise RuntimeError("Voice playback requires ffmpeg on PATH") from error
            if process.stdout is None:
                raise FluxerError("Could not read decoded audio from ffmpeg")

            audio_source = rtc.AudioSource(48000, 2)
            track = rtc.LocalAudioTrack.create_audio_track("fluxer-bot-audio", audio_source)
            await self.room.local_participant.publish_track(track)
            frame_size = 480 * 2 * 2
            while True:
                try:
                    frame_data = await process.stdout.readexactly(frame_size)
                except asyncio.IncompleteReadError as error:
                    if not error.partial:
                        break
                    frame_data = error.partial.ljust(frame_size, b"\x00")
                await audio_source.capture_frame(
                    rtc.AudioFrame(
                        frame_data,
                        sample_rate=48000,
                        num_channels=2,
                        samples_per_channel=480,
                    )
                )
            return_code = await process.wait()
            if return_code:
                raise FluxerError(f"ffmpeg exited with status {return_code}")
            await audio_source.wait_for_playout()
        finally:
            if process is not None and process.returncode is None:
                process.kill()
                await process.wait()
            self._playing = False

    async def disconnect(self) -> None:
        """Leave the connected voice channel and close the LiveKit room."""
        if self.room is not None:
            room, self.room = self.room, None
            await room.disconnect()
        if self.guild_id is not None:
            await self.bot.send_gateway_command(
                4,
                {"guild_id": self.guild_id, "channel_id": None},
            )
        self.guild_id = None
        self.channel_id = None
