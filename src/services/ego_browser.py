from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx


class EgoBrowserError(RuntimeError):
    """Base error for Ego Browser Bridge failures."""


class EgoBrowserConfigurationError(EgoBrowserError):
    """Raised when required bridge configuration is missing."""


class EgoBrowserUnavailableError(EgoBrowserError):
    """Raised when the bridge cannot be reached."""


class EgoBrowserResponseError(EgoBrowserError):
    """Raised when the bridge returns an invalid or unsuccessful response."""


@dataclass(frozen=True, slots=True)
class EgoBrowserHealth:
    status: str
    ego_browser_found: bool
    api_key_configured: bool


@dataclass(frozen=True, slots=True)
class EgoBrowserReadResult:
    task_space_id: int
    page: str
    title: str
    url: str
    snapshot: str


class EgoBrowserService:
    """Async client for the read-only Windows Ego Bridge v1 API."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        resolved_url = (base_url or os.getenv("EGO_BRIDGE_URL", "")).strip().rstrip("/")
        resolved_key = (api_key or os.getenv("EGO_BRIDGE_API_KEY", "")).strip()

        if not resolved_url:
            raise EgoBrowserConfigurationError("EGO_BRIDGE_URL is not configured.")
        if not resolved_key:
            raise EgoBrowserConfigurationError("EGO_BRIDGE_API_KEY is not configured.")

        self._base_url = resolved_url
        self._api_key = resolved_key
        self._timeout = timeout_seconds or float(os.getenv("EGO_BRIDGE_TIMEOUT_SECONDS", "120"))
        self._client = client
        self._owns_client = client is None

    async def __aenter__(self) -> "EgoBrowserService":
        await self._get_client()
        return self

    async def __aexit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        await self.aclose()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                headers={"X-API-Key": self._api_key},
                timeout=httpx.Timeout(self._timeout),
            )
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def health(self) -> EgoBrowserHealth:
        data = await self._request_json("GET", "/health", authenticated=False)
        try:
            return EgoBrowserHealth(
                status=str(data["status"]),
                ego_browser_found=bool(data["ego_browser_found"]),
                api_key_configured=bool(data["api_key_configured"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise EgoBrowserResponseError("Invalid /health response from Ego Bridge.") from exc

    async def read_page(
        self,
        url: str,
        *,
        full_page: bool = False,
        task_name: str = "Local AI read-only task",
    ) -> EgoBrowserReadResult:
        if not url.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        if not task_name.strip():
            raise ValueError("task_name must not be empty")

        data = await self._request_json(
            "POST",
            "/v1/read",
            json={"url": url, "full_page": full_page, "task_name": task_name.strip()},
        )
        try:
            return EgoBrowserReadResult(
                task_space_id=int(data["task_space_id"]),
                page=str(data["page"]),
                title=str(data["title"]),
                url=str(data["url"]),
                snapshot=str(data["snapshot"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise EgoBrowserResponseError("Invalid /v1/read response from Ego Bridge.") from exc

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = True,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        client = await self._get_client()
        headers = None if authenticated else {"X-API-Key": ""}
        try:
            response = await client.request(method, path, json=json, headers=headers)
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise EgoBrowserUnavailableError("Ego Bridge request timed out.") from exc
        except httpx.NetworkError as exc:
            raise EgoBrowserUnavailableError("Could not connect to Ego Bridge.") from exc
        except httpx.HTTPStatusError as exc:
            detail = _response_detail(exc.response)
            raise EgoBrowserResponseError(
                f"Ego Bridge returned HTTP {exc.response.status_code}: {detail}"
            ) from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise EgoBrowserResponseError("Ego Bridge returned invalid JSON.") from exc
        if not isinstance(payload, dict):
            raise EgoBrowserResponseError("Ego Bridge JSON response must be an object.")
        return payload


def _response_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict) and "detail" in payload:
            return str(payload["detail"])
    except ValueError:
        pass
    return response.text.strip()[:500] or response.reason_phrase
