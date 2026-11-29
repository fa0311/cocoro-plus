"""The HTTP client: signing in, and what its debug log may contain."""

from collections.abc import Callable
import logging

import httpx
import pytest

from custom_components.cocoro_air.api import (
    AuthenticationError,
    CocoroClient,
    CocoroError,
    _endpoint,
)
from custom_components.cocoro_air.const import AUTH_HOST, BASE_URL, Service

AUTH = f"https://{AUTH_HOST}"
ENTRY = f"{BASE_URL}/v1/cocoro-air/login"
PRIVATE = ("user@example.com", "hunter2", "TOKEN", "PRIVATE", "?", "session=")


def login_page(step: str) -> httpx.Response:
    return httpx.Response(200, text='<input name="state" value="TOKEN">')


def sharp(request: httpx.Request) -> httpx.Response:
    """A cloud that accepts the login the way the real one does."""
    url = request.url
    if str(url) == ENTRY:
        return httpx.Response(
            200, json={"redirectUrl": f"{AUTH}/authorize?state=TOKEN"}
        )
    if url.path == "/authorize":
        return httpx.Response(
            302, headers={"Location": f"{AUTH}/u/login/identifier?state=TOKEN"}
        )
    if url.path == "/u/login/identifier":
        if request.method == "GET":
            return login_page("identifier")
        return httpx.Response(
            302, headers={"Location": f"{AUTH}/u/login/password?state=TOKEN"}
        )
    if url.path == "/u/login/password":
        if request.method == "GET":
            return login_page("password")
        return httpx.Response(
            302,
            headers={
                "Location": f"{BASE_URL}/air?login=success",
                "Set-Cookie": "session=PRIVATE",
            },
        )
    if url.path == "/air":
        return httpx.Response(200, text="<html>PRIVATE</html>")
    return httpx.Response(404)


def logged(caplog: pytest.LogCaptureFixture) -> str:
    """What the integration logged; httpx itself logs complete URLs."""
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.cocoro_air")
    )


def client(handler: Callable[[httpx.Request], httpx.Response]) -> CocoroClient:
    return CocoroClient(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        "user@example.com",
        "hunter2",
        Service.AIR,
    )


async def test_login(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, "custom_components.cocoro_air")

    await client(sharp).async_login()

    for expected in (
        "Login entry: GET cocoroplusapp.jp.sharp/v1/cocoro-air/login -> 200",
        "Login authorize: GET auth.cocoromembers.jp.sharp/authorize -> 302",
        "Login identifier: POST auth.cocoromembers.jp.sharp/u/login/identifier -> 302",
        "Login password: GET cocoroplusapp.jp.sharp/air -> 200",
    ):
        assert expected in logged(caplog)
    for private in PRIVATE:
        assert private not in logged(caplog)


async def test_rejected_password_is_an_authentication_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, "custom_components.cocoro_air")

    def reject(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/u/login/password":
            return httpx.Response(
                200, text="<p>Wrong email or password. user@example.com PRIVATE</p>"
            )
        return sharp(request)

    with pytest.raises(AuthenticationError):
        await client(reject).async_login()

    assert "page signals: ['invalid_credentials']" in logged(caplog)
    for private in PRIVATE:
        assert private not in logged(caplog)


async def test_refusal_before_credentials_is_not_an_authentication_error() -> None:
    with pytest.raises(CocoroError, match="HTTP 403") as error:
        await client(lambda request: httpx.Response(403)).async_login()

    assert not isinstance(error.value, AuthenticationError)


async def test_failed_request_logs_only_its_shape(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, "custom_components.cocoro_air")

    def forbid(request: httpx.Request) -> httpx.Response:
        if "sensors" in request.url.path:
            return httpx.Response(
                403,
                text="PRIVATE",
                headers={"Content-Type": "text/html; PRIVATE", "Set-Cookie": "PRIVATE"},
            )
        return sharp(request)

    with pytest.raises(CocoroError, match="COCORO HTTP status 403"):
        await client(forbid).async_request(
            "sensors-conceal/air-cleaner", None, params={"device_id": "PRIVATE"}
        )

    assert "AIR GET sensors-conceal/air-cleaner -> 403 (text/html)" in logged(caplog)
    for private in PRIVATE:
        assert private not in logged(caplog)


@pytest.mark.parametrize(
    "url",
    [
        "https://user:password@unknown.example/private?state=TOKEN#SECRET",
        f"{AUTH}/private-token?state=TOKEN#SECRET",
        f"{AUTH}/u/custom-prompt/private-token?state=TOKEN",
        f"{AUTH}/u/login/password?state=TOKEN",
        f"{BASE_URL}/v1/cocoro-air/private?state=TOKEN",
    ],
)
def test_logged_endpoints_are_redacted(url: str) -> None:
    endpoint = _endpoint(httpx.URL(url), Service.AIR)

    for private in ("user:", "password@", "unknown.example", "private", "TOKEN", "?"):
        assert private not in endpoint
