"""Shared authentication and discovery for the COCORO web APIs."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from html.parser import HTMLParser
import logging
from typing import Any

import httpx

from .const import AUTH_HOST, BASE_URL, OBJECT_IDS, REQUEST_TIMEOUT, USER_AGENT, Service

_LOGGER = logging.getLogger(__name__)

_BASE_HOST = httpx.URL(BASE_URL).host
# Fixed labels for what a login page says, so that no page text reaches the log.
_PAGE_SIGNALS = {
    "invalid_credentials": ("wrong email or password", "invalid username or password"),
    "captcha": ("captcha",),
    "account_blocked": ("account has been blocked", "account is blocked"),
    "too_many_attempts": ("too many attempts", "too many requests"),
}


class CocoroError(Exception):
    """A cloud request failed."""


class AuthenticationError(CocoroError):
    """Authentication failed or requires interactive verification."""


class CocoroResponseError(CocoroError):
    """An embedded API status failed; retain details without logging its body."""

    def __init__(self, status: int, info: str | None) -> None:
        super().__init__(f"COCORO service returned status {status}")
        self.status = status
        self.info = info


@dataclass(frozen=True)
class Device:
    """An appliance registered with the account, as its service describes it."""

    service: Service
    device_id: str
    model_name: str
    name: str
    place: str = ""
    zip_code: str = ""
    firmware_version: str = ""
    spec: dict[str, Any] = field(default_factory=dict)

    @property
    def has_pm25(self) -> bool:
        return bool(self.spec.get("hasPM25Sensor"))

    @property
    def has_dust(self) -> bool:
        return bool(self.spec.get("hasDustSensor"))

    @property
    def has_humidifier(self) -> bool:
        return bool(self.spec.get("hasHumidFunc"))

    @property
    def can_control_humidifier(self) -> bool:
        return self.has_humidifier and not self.spec.get("cannotControlHumid")


class _LoginForm(HTMLParser):
    """Handle different attribute order, quoting, and HTML entities."""

    state: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "input" and values.get("name") == "state":
            self.state = values.get("value")


def _endpoint(url: httpx.URL, service: Service) -> str:
    """Name a URL for the log: known routes only, never a query or fragment."""
    known = {
        _BASE_HOST: {
            f"/v1/cocoro-{service}/login",
            f"/v1/cocoro-{service}/login/callback/cocoromembers",
            f"/{service}",
        },
        AUTH_HOST: {
            "/authorize",
            "/authorize/resume",
            "/u/login/identifier",
            "/u/login/password",
        },
    }
    if url.host not in known:
        return "<other-host>/<redacted>"
    if url.path.startswith("/u/custom-prompt/"):
        return f"{url.host}/u/custom-prompt/<redacted>"
    return url.host + (url.path if url.path in known[url.host] else "/<redacted>")


def _state(response: httpx.Response) -> str:
    form = _LoginForm()
    form.feed(response.text)
    if not form.state:
        raise AuthenticationError("Login form is unavailable")
    return form.state


class CocoroClient:
    """One service's session, on an HTTP client with its own cookie jar.

    AIR and WASH complete separate OAuth callbacks, so each needs a client of
    its own. Credentials, tokens, redirect queries and response bodies are
    never logged.
    """

    def __init__(
        self, client: httpx.AsyncClient, email: str, password: str, service: Service
    ) -> None:
        self.client = client
        self.email = email
        self._password = password
        self.service = service
        self._authenticated = False
        self._login_lock = asyncio.Lock()
        self._generation = 0

    async def _login_request(
        self, stage: str, method: str, url: httpx.URL | str, **kwargs: Any
    ) -> httpx.Response:
        """Send one login step, logging its shape but none of its contents."""
        try:
            response = await self.client.request(
                method,
                url,
                follow_redirects=True,
                timeout=REQUEST_TIMEOUT,
                headers={"User-Agent": USER_AGENT},
                **kwargs,
            )
        except httpx.RequestError as err:
            _LOGGER.debug("Login %s: %s", stage, type(err).__name__)
            raise
        if _LOGGER.isEnabledFor(logging.DEBUG):
            for hop in (*response.history, response):
                _LOGGER.debug(
                    "Login %s: %s %s -> %s",
                    stage,
                    hop.request.method,
                    _endpoint(hop.url, self.service),
                    hop.status_code,
                )
        return response

    async def async_login(self, *, generation: int | None = None) -> None:
        """Complete the COCORO MEMBERS login for this service."""
        async with self._login_lock:
            if generation is not None and self._generation != generation:
                return
            self._authenticated = False
            entry = f"{BASE_URL}/v1/cocoro-{self.service}/login"
            try:
                response = await self._login_request("entry", "GET", entry)
                response.raise_for_status()
                response = await self._login_request(
                    "authorize", "GET", response.json()["redirectUrl"]
                )
                if (
                    response.url.host == AUTH_HOST
                    and response.url.path == "/u/login/identifier"
                ):
                    response = await self._login_request(
                        "identifier",
                        "POST",
                        response.url,
                        data={
                            "state": _state(response),
                            "username": self.email,
                            "captcha": "",
                            "js-available": "true",
                            "webauthn-available": "false",
                            "is-brave": "false",
                            "webauthn-platform-available": "false",
                            "action": "default",
                        },
                    )
                if (
                    response.url.host == AUTH_HOST
                    and response.url.path == "/u/login/password"
                ):
                    response = await self._login_request(
                        "password",
                        "POST",
                        response.url,
                        data={
                            "state": _state(response),
                            "username": self.email,
                            "password": self._password,
                            "action": "default",
                        },
                    )
                if (
                    response.status_code != 200
                    or response.url.host != _BASE_HOST
                    or response.url.path.rstrip("/") != f"/{self.service}"
                    or response.url.params.get("login") not in (None, "success")
                ):
                    if _LOGGER.isEnabledFor(logging.DEBUG):
                        text = response.text.lower()
                        _LOGGER.debug(
                            "Login stopped at %s with status %s; page signals: %s",
                            _endpoint(response.url, self.service),
                            response.status_code,
                            [
                                label
                                for label, phrases in _PAGE_SIGNALS.items()
                                if any(phrase in text for phrase in phrases)
                            ],
                        )
                    raise AuthenticationError("Login did not complete")
            except httpx.HTTPStatusError as err:
                status = err.response.status_code
                # Sharp's own endpoint refusing the request says nothing about
                # the credentials, which have not been sent at that point.
                if status == 403 and err.request.url == httpx.URL(entry):
                    raise CocoroError(
                        "Sharp login endpoint rejected the request (HTTP 403)"
                    ) from None
                if status in (400, 401, 403):
                    raise AuthenticationError("Authentication was rejected") from None
                raise CocoroError(
                    f"Authentication service is unavailable (HTTP {status})"
                ) from None
            except httpx.RequestError:
                raise CocoroError("Cannot reach authentication service") from None
            self._authenticated = True
            self._generation += 1

    async def async_request(
        self, path: str, envelope: str | None, *, method: str = "GET", **kwargs: Any
    ) -> dict[str, Any]:
        """Read the BFF status inside HTTP 200; reauthenticate at most once."""
        if not self._authenticated:
            await self.async_login(generation=self._generation)
        retried = False
        while True:
            generation = self._generation
            try:
                response = await self.client.request(
                    method,
                    f"{BASE_URL}/v1/cocoro-{self.service}/{path}",
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": USER_AGENT},
                    **kwargs,
                )
                if not response.is_success:
                    # Paths are fixed route names; identifiers travel elsewhere.
                    _LOGGER.debug(
                        "%s %s %s -> %s (%s)",
                        self.service.upper(),
                        method,
                        path,
                        response.status_code,
                        response.headers.get("content-type", "").partition(";")[0]
                        or "no content type",
                    )
                if response.status_code == 401:
                    status = response.status_code
                    result: dict[str, Any] = {}
                else:
                    response.raise_for_status()
                    envelopes = response.json()
                    result = (
                        envelopes[envelope]
                        if envelope is not None
                        else next(iter(envelopes.values()))
                    )
                    status = result["status"]
                if status == 401:
                    if retried:
                        raise AuthenticationError("Service authentication expired")
                    await self.async_login(generation=generation)
                    retried = True
                    continue
                if status == 404:
                    raise CocoroError("Device is unavailable or no longer registered")
                if status < 200 or status >= 300:
                    raise CocoroResponseError(status, result["body"].get("info"))
                return result["body"]
            except httpx.HTTPStatusError as err:
                if err.response.status_code == 404:
                    raise CocoroError("Device is unavailable") from None
                raise CocoroError(
                    f"COCORO HTTP status {err.response.status_code}"
                ) from None
            except httpx.RequestError:
                raise CocoroError("Cannot reach COCORO service") from None

    async def async_get_devices(self) -> list[Device]:
        """List this service's appliances among everything the account owns."""
        body = await self.async_request("devices/cocoro-home", "devices_cocorohome_003")
        device_ids = [
            raw["device_id"]
            for raw in body["devices"]
            if raw["object_id"].lower() == OBJECT_IDS[self.service]
        ]
        if not device_ids:
            return []
        if self.service is Service.AIR:
            body = await self.async_request("deviceinfos", "device_infos_003_010")
            infos = {info["device_id"]: info for info in body["devices"]}
        else:
            infos = {
                device_id: await self.async_request(
                    "deviceinfo", "deviceinfo_010", params={"device_id": device_id}
                )
                for device_id in device_ids
            }
        return [
            Device(
                service=self.service,
                device_id=device_id,
                model_name=info["model_name"],
                name=info.get("device_name")
                or f"COCORO {self.service.upper()} {info['model_name']}",
                place=info.get("place") or "",
                zip_code=info.get("zip_code") or "",
                firmware_version=info.get("firmware_version") or "",
                spec=info.get("spec") or {},
            )
            for device_id in device_ids
            if (info := infos.get(device_id)) is not None
        ]
