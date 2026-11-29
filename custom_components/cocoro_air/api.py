"""Shared authentication and discovery for the COCORO web APIs."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

import httpx

from .const import AUTH_HOST, BASE_URL, OBJECT_IDS, REQUEST_TIMEOUT, USER_AGENT, Service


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

    async def async_login(self, *, generation: int | None = None) -> None:
        """Complete the COCORO MEMBERS login for this service."""
        async with self._login_lock:
            if generation is not None and self._generation != generation:
                return
            self._authenticated = False
            try:
                response = await self.client.get(
                    f"{BASE_URL}/v1/cocoro-{self.service}/login",
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": USER_AGENT},
                )
                response.raise_for_status()
                redirect = httpx.URL(response.json()["redirectUrl"])
                response = await self.client.get(
                    redirect,
                    follow_redirects=True,
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": USER_AGENT},
                )
                if (
                    response.url.host == AUTH_HOST
                    and response.url.path == "/u/login/identifier"
                ):
                    response = await self.client.post(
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
                        follow_redirects=True,
                        timeout=REQUEST_TIMEOUT,
                        headers={"User-Agent": USER_AGENT},
                    )
                if (
                    response.url.host == AUTH_HOST
                    and response.url.path == "/u/login/password"
                ):
                    response = await self.client.post(
                        response.url,
                        data={
                            "state": _state(response),
                            "username": self.email,
                            "password": self._password,
                            "action": "default",
                        },
                        follow_redirects=True,
                        timeout=REQUEST_TIMEOUT,
                        headers={"User-Agent": USER_AGENT},
                    )
                if (
                    response.status_code != 200
                    or response.url.host != httpx.URL(BASE_URL).host
                    or response.url.path.rstrip("/") != f"/{self.service}"
                    or response.url.params.get("login") not in (None, "success")
                ):
                    raise AuthenticationError("Login did not complete")
            except httpx.HTTPStatusError as err:
                if err.response.status_code in (400, 401, 403):
                    raise AuthenticationError("Authentication was rejected") from None
                raise CocoroError("Authentication service is unavailable") from None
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
