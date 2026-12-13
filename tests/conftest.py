"""A fake COCORO cloud, standing in for both services' HTTP APIs."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cocoro_air.api import CocoroClient
from custom_components.cocoro_air.const import DOMAIN, OBJECT_IDS, Service

EMAIL = "user@example.com"
AIR_1 = "a1" * 32
AIR_2 = "a2" * 32
WASH_1 = "b1" * 32

SPEC = {
    "cannotControlHumid": False,
    "dustFilterLimit": 3000,
    "hasCloudService": True,
    "hasDustSensor": True,
    "hasHumidFunc": True,
    "hasLightSensor": True,
    "hasPM25Sensor": True,
    "hasPetMode": True,
    "seriiesCode": 8,
}
AIR_STATE = {
    "data": [
        {"0x80": "0x30", "time": "2026-11-29T14:39:24+00:00"},
        {"0x86": "0x080000050000000000000000"},
        {
            "k1": {
                "s1": "16",
                "s2": "32",
                "s3": "0007a2ba",
                "s6": "000bf9d7",
                "s7": "0008",
                "s8": "0025",
                "s15": "f0",
            }
        },
        {
            "k2": {
                "s1": "00",
                "s2": "00",
                "s4": "00",
                "s6": "ff",
                "s7": "ff",
                "s9": "00",
                "s10": "00",
                "s11": "81",
                "s12": "ff",
            }
        },
        {"k3": {"s1": "10", "s2": "80", "s7": "ff", "s9": "00", "s10": "00"}},
    ]
}
WASH_STATE = {
    "data": [
        {"0x88": "0x42"},
        {"0xE2": "0x41"},
        {"0xED": "0x0123"},
        {"0x90": "0x42"},
        {"0xD0": "0x00"},
        # Detergent dispenser on at level 100, softener dispenser off.
        {"0xF9": "0x0A0164010A640000"},
        # A drum (byte 10) of generation 0x17 (byte 4), on the standard course.
        {"0xF0": "0x00000000170003783C02001F0111111111111100000000000000004A50000101"},
        {"0xF4": "0x" + "00" * 15 + "00" + "00" * 50},
        {"0xFC": "0x0207E9"},
    ]
}
WASH_SUPPLIES = {
    "data": [
        {
            "0x10": [
                {"0x00": "0xFFFFFFFF", "0x01": "0x80", "0x03": "0x10"},
                {"0x00": "0xFFFFFFFF", "0x01": "0x80", "0x03": "0x11"},
                {
                    "0x00": "0x000000D1",
                    "0x01": "0x70",
                    "0x03": "0x20",
                    "0x04": "アタックZERO ドラム式専用",
                    "0x05": "0x08",
                    "0x06": "0x0A",
                    "0x07": "0x0C",
                },
                {"0x00": "0xFFFFFFFF", "0x01": "0x80", "0x03": "0x21"},
            ],
            "0x20": [{"0x00": "0x0000000D", "0x01": "0x10", "0x04": "アタック"}],
        }
    ]
}
WASH_REPORT = {
    "data": [
        {
            "0x10": "標準コース",
            "0x11": "0x00000003",
            "0x12": "0x00000005",
            "0x13": "0x02",
            "0x14": "綿多めの衣類と判定しました。",
            "0x15": "2026-12-06T09:44:04Z",
        }
    ]
}
SUPPLIES = {
    "data": [
        {
            "0x10": [
                {"0x00": "0x00", "0x01": "FZ-D70HF", "0x02": "0x000A"},
                {
                    "0x00": "0x40",
                    "0x02": "0x000A",
                    "0x11": "0x000002D0",
                    "0x20": "0x00079715",
                    "0x21": "2026-11-27T21:55:02+09:00",
                },
            ]
        }
    ]
}
NOTIFICATIONS = {
    "advertising": True,
    "air_cleaner": True,
    "temperature": False,
    "temperature_detail": {"temperature_lower": None, "temperature_upper": None},
}
TARIFF = {"data": [{"0x50": [{"0x10": "0x00000000", "0x11": ["0x00007918"] * 24}]}]}
WEATHER = {
    "data": [
        {
            "0x20": [{"0x05": "1", "0x06": "2", "0x07": "1", "0x08": "60"}],
            "0x30": [{"0x02": "100", "0x03": "12", "0x05": "40"}] * 8,
        }
    ]
}


def air_info(device_id: str, name: str) -> dict[str, Any]:
    """An air cleaner as ``deviceinfos`` lists it."""
    return {
        "device_id": device_id,
        "device_name": name,
        "firmware_version": "SHARP_A04",
        "model_name": "KISX70",
        "place": "Study",
        "spec": SPEC,
        "zip_code": "1000001",
    }


def wash_info(device_id: str, name: str) -> dict[str, Any]:
    """A washer as ``deviceinfo`` describes it."""
    return {"device_id": device_id, "device_name": name, "model_name": "ES-12X1"}


class FakeCloud:
    """Answers API requests from mutable state, recording what was asked."""

    def __init__(self) -> None:
        self.devices = {
            Service.AIR: [air_info(AIR_1, "Purifier")],
            Service.WASH: [wash_info(WASH_1, "Washer")],
        }
        self.login_error: Exception | None = None
        self.errors: dict[str, Exception] = {}
        self.requests: list[tuple[str, str, dict[str, Any]]] = []
        # Overrides of what a GET of a path answers.
        self.responses: dict[str, dict[str, Any]] = {}
        self.logins = 0

    async def login(self, client: CocoroClient, **kwargs: Any) -> None:
        self.logins += 1
        if self.login_error:
            raise self.login_error

    async def request(
        self,
        client: CocoroClient,
        path: str,
        envelope: str | None,
        *,
        method: str = "GET",
        **kwargs: Any,
    ) -> dict[str, Any]:
        if self.login_error:
            raise self.login_error
        if path in self.errors:
            raise self.errors[path]
        self.requests.append((method, path, kwargs))
        devices = self.devices[client.service]
        if path == "devices/cocoro-home":
            object_id = OBJECT_IDS[client.service]
            return {
                "devices": [
                    {"device_id": device["device_id"], "object_id": object_id}
                    for device in devices
                ]
            }
        if path == "deviceinfos":
            return {"devices": devices}
        if path == "deviceinfo":
            return next(
                device
                for device in devices
                if device["device_id"] == kwargs["params"]["device_id"]
            )
        if client.service is Service.WASH and method == "POST":
            return {"contents/supplies": WASH_SUPPLIES, "sensors": WASH_REPORT}.get(
                path, {"data": []}
            )
        if method == "GET" and path in self.responses:
            return self.responses[path]
        if method == "GET":
            return {
                "sensors-conceal/air-cleaner": AIR_STATE,
                "sensors": WASH_STATE,
                "notify_setting/air-cleaner": NOTIFICATIONS,
                "weathers": WEATHER,
            }[path]
        return {
            "contents/supplies": SUPPLIES,
            "contents/pets": {"data": []},
            "latest/air-cleaner": TARIFF,
        }.get(path, {"data": []})

    def sent(self, path: str) -> list[dict[str, Any]]:
        """Bodies posted to a path."""
        return [
            kwargs["json"]
            for method, requested, kwargs in self.requests
            if method == "POST" and requested == path
        ]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration under test."""


@pytest.fixture
def cloud() -> Iterator[FakeCloud]:
    """Replace the HTTP layer of ``CocoroClient`` with the fake cloud."""
    fake = FakeCloud()
    with (
        patch.object(
            CocoroClient, "async_login", autospec=True, side_effect=fake.login
        ),
        patch.object(
            CocoroClient, "async_request", autospec=True, side_effect=fake.request
        ),
    ):
        yield fake


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """An account entry, not yet set up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=EMAIL,
        unique_id=EMAIL,
        version=3,
        data={CONF_EMAIL: EMAIL, CONF_PASSWORD: "secret"},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant, cloud: FakeCloud, entry: MockConfigEntry
) -> MockConfigEntry:
    """The account entry, set up against the fake cloud."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
