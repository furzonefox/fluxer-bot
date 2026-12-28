"""HTTP API client for Fluxer."""

from __future__ import annotations

from typing import Any

import aiohttp


class FluxerError(Exception):
    """Base exception for Fluxer API errors."""


class HTTPError(FluxerError):
    """Raised when the Fluxer HTTP API returns an unsuccessful status."""

    def __init__(self, status: int, message: str, body: Any = None) -> None:
        super().__init__(f"Fluxer API returned HTTP {status}: {message}")
        self.status = status
        self.body = body


class Client:
    """A small async HTTP client for the Fluxer API."""

    def __init__(
        self,
        token: str,
        base_url: str = "https://fluxer.com/api",
        *,
        timeout: float = 30.0,
    ) -> None:
        if not token.strip():
            raise ValueError("token must not be empty")
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> Client:
        await self._get_session()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self.timeout)
        return self._session

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        session = await self._get_session()
        url = f"{self.base_url}/v1/{path.lstrip('/')}"
        request_headers = {"Authorization": f"Bot {self.token}"}
        if headers:
            request_headers.update(headers)
        request_kwargs: dict[str, Any] = {
            "headers": request_headers,
        }
        if json is not None:
            request_kwargs["json"] = json
        if params is not None:
            request_kwargs["params"] = params
        async with session.request(
            method,
            url,
            **request_kwargs,
        ) as response:
            if response.status >= 400:
                try:
                    body = await response.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    body = await response.text()
                if isinstance(body, dict):
                    message = str(body.get("message") or body.get("code") or body)
                else:
                    message = str(body)
                raise HTTPError(response.status, message, body)
            if response.status in (204, 205):
                return None
            try:
                return await response.json(content_type=None)
            except (aiohttp.ContentTypeError, ValueError):
                text = await response.text()
                if not text:
                    return None
                raise

    async def get_gateway(self) -> dict[str, Any]:
        """Return the Gateway URL and shard recommendation for this bot."""
        return await self.request("GET", "gateway/bot")

    async def send_message(self, channel_id: str, content: str) -> dict[str, Any]:
        """Send a text message to a channel."""
        return await self.request(
            "POST",
            f"channels/{channel_id}/messages",
            json={"content": content},
        )

    async def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        if self._session is not None and not self._session.closed:
            await self._session.close()
