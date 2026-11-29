"""AIR-specific state decoding and humidification control."""

from __future__ import annotations

from typing import Any

from .api import CocoroClient, Device
from .protocol import parse_status


def hex_value(value: Any) -> int | None:
    """Decode an available hexadecimal property."""
    return int(value, 16) if value is not None else None


def parse_air_data(data: list[dict[str, Any]]) -> dict[str, Any]:
    """Decode the original k1/k2/k3 properties without retaining stale fields."""
    groups = {
        key: value
        for item in data
        for key, value in item.items()
        if key in ("k1", "k2", "k3")
    }

    def value(group: str, field: str) -> int | None:
        fields = groups.get(group)
        return hex_value(fields.get(field)) if fields is not None else None

    def flag(group: str, field: str) -> bool | None:
        return {0: False, 255: True}.get(value(group, field))

    temperature, humidity = value("k1", "s1"), value("k1", "s2")
    mode = value("k3", "s1")
    stopped = mode is not None and (mode & 0xF0 == 0 or mode == 0x1E)
    pm25 = value("k1", "s7")
    # Hn.pm25Value: the top bit marks measurement in progress, lower 10 bits
    # contain the concentration. Out-of-range readings are not exact values.
    pm25 = pm25 & 0x03FF if pm25 is not None and not pm25 & 0x8000 else None
    if pm25 is not None and pm25 >= 500:
        pm25 = None

    def level(field: str, thresholds: tuple[int, ...]) -> int | None:
        number = value("k2", field)
        if number is None or stopped:
            return None
        return sum(number >= threshold for threshold in thresholds)

    properties = {key.lower(): value for item in data for key, value in item.items()}
    return {
        "power": {0x30: True, 0x31: False}.get(hex_value(properties.get("0x80"))),
        "temperature": temperature
        if temperature is not None and 0 <= temperature <= 50 and not stopped
        else None,
        "humidity": humidity
        if humidity is not None and 0 <= humidity <= 100 and not stopped
        else None,
        "cleaned_air_volume": value("k1", "s6"),
        "pm25": pm25 if not stopped else None,
        # Official Cn/wn/Dn thresholds; rounding differs at the boundaries.
        "odor_level": level("s1", (17, 51, 76)),
        "dust_level": level("s2", (16, 36, 56, 76)),
        "cleanliness_level": level("s4", (1, 26, 51, 76)),
        "water_tank": flag("k2", "s6"),
        "humidity_mode": flag("k3", "s7"),
    }


class AirDevice:
    """An air cleaner reached through the AIR session."""

    def __init__(self, client: CocoroClient, device: Device) -> None:
        self.client = client
        self.device = device

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        return await self.client.async_request(path, None, method=method, **kwargs)

    async def _post(self, path: str, properties: list[dict]) -> dict[str, Any]:
        return await self._request(
            "POST",
            path,
            json={"deviceToken": self.device.device_id, "properties": properties},
        )

    async def async_update(self) -> dict[str, Any]:
        """Read the current state, decoded for entities."""
        body = await self.client.async_request(
            "sensors-conceal/air-cleaner",
            "sensors_aircleaner_021",
            params={
                "device_id": self.device.device_id,
                "event_key": "echonet_property",
                "opc": "k1+k2+k3",
                "epc": "0x80+0x86",
            },
        )
        raw = parse_air_data(body["data"])
        return {
            **parse_status(body, self.device.spec),
            # These four keep the decoding their entities have always used.
            **{
                key: raw[key]
                for key in (
                    "humidity_mode",
                    "water_tank",
                    "cleaned_air_volume",
                    "cleanliness_level",
                )
            },
        }

    async def async_control(self, commands: list[dict]) -> dict[str, Any]:
        """Send appliance commands built by ``protocol.build_command``."""
        return await self._request(
            "POST",
            "sync/air-cleaner",
            json={
                "deviceToken": self.device.device_id,
                "model_name": self.device.model_name,
                "additional_request": int(self.device.spec.get("seriiesCode", 0)) >= 6,
                "event_key": "echonet_control",
                "data": commands,
            },
        )

    async def async_get_notifications(self) -> dict[str, Any]:
        return await self._request(
            "GET",
            "notify_setting/air-cleaner",
            params={"device_id": self.device.device_id},
        )

    async def async_set_notifications(self, data: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST",
            "notify_setting/air-cleaner",
            json={"bff_device_id": self.device.device_id, "data": data},
        )

    async def async_get_supplies(self) -> dict[str, Any]:
        return await self._post("contents/supplies", [{"apg": "0x02", "apc": ["0x10"]}])

    async def async_set_supplies(self, properties: list[dict]) -> dict[str, Any]:
        return await self._post("contents/control/supplies", properties)

    async def async_get_pets(self) -> dict[str, Any]:
        return await self._post("contents/pets", [{"apg": "0x01", "apc": ["0x00"]}])

    async def async_set_pet(self, properties: list[dict]) -> dict[str, Any]:
        return await self._post("contents/control/pets", properties)

    async def async_delete_pet(self, pet_id: str) -> dict[str, Any]:
        return await self._request(
            "DELETE",
            "contents/control/pets",
            params={"device_id": self.device.device_id, "apc": "0x00", "adt": pet_id},
        )

    async def async_get_tariff(self) -> dict[str, Any]:
        return await self._post(
            "latest/air-cleaner", [{"apg": "0x01", "apc": ["0x50"]}]
        )

    async def async_set_tariff(self, properties: list[dict]) -> dict[str, Any]:
        return await self._post("devices/control/air-cleaner", properties)

    async def async_get_weather(self, date: str | None = None) -> dict[str, Any]:
        """Read the forecast for the appliance's registered postal code."""
        params = {"zipcode": self.device.zip_code, "apc": "0x01+0x10+0x20+0x30"}
        if date is not None:
            params["date"] = date
        return await self._request("GET", "weathers", params=params)

    async def async_get_history(
        self,
        properties: list[dict],
        from_time: str,
        to_time: str,
        count: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "history-conceal/air-cleaner",
            json={
                "deviceToken": self.device.device_id,
                "properties": properties,
                "from_time": from_time,
                "to_time": to_time,
                "count": count,
                "offset": offset,
            },
        )
