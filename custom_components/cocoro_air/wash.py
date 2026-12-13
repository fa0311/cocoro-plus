"""WASH monitoring decoded from the official OperationCheck web UI."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import time
from typing import Any

from .air import hex_value
from .api import CocoroClient, CocoroResponseError, Device
from .cloud import JST

WASH_PROPERTIES = "0x88+0xE2+0xED+0x90+0xD0+0xF0+0xF4+0xF9+0x91+0x92+0xFC"
# Everything the cloud lets us read, for diagnostics of fields not decoded yet.
READABLE_PROPERTIES = (
    "0x82+0x86+0x88+0x8A+0x8B+0x8C+0x90+0x91+0x92+0xB0+0xB2+0xD0+0xE2+0xE5"
    "+0xE6+0xE8+0xE9+0xED+0xF0+0xF1+0xF2+0xF3+0xF4+0xF6+0xF9+0xFA+0xFC"
)
OPERATION_STATES = {
    0x41: "washing",
    0x42: "rinsing",
    0x43: "spinning",
    0x45: "finished",
    0x51: "finished",
    0x52: "drying",
    0x53: "finished",
    0x54: "finished",
    0x61: "idle",
    0xE0: "running",
    0xE1: "deodorizing",
    0xE2: "idle",
    0xE4: "calculating_drying_time",
    0xE5: "recalculating_drying_time",
    0xE6: "prewashing",
}
ACTIVE_STATES = {
    "washing",
    "rinsing",
    "spinning",
    "drying",
    "running",
    "deodorizing",
    "calculating_drying_time",
    "recalculating_drying_time",
    "prewashing",
    "tub_cleaning",
    "tub_drying",
    "water_path_cleaning",
}
STATE_OPTIONS = [
    *dict.fromkeys(OPERATION_STATES.values()),
    "reserved",
    "error",
    "tub_cleaning",
    "tub_drying",
    "water_path_cleaning",
]


MACHINE_TYPES = {0: "drum", 1: "vertical", 2: "auto"}
DOSE_OPTIONS = ["less", "standard", "more"]
LEVEL_OPTIONS = ["sufficient", "low", "empty"]
# The cloud answers most polls with identification only, even mid-wash: a full
# answer comes every few minutes, but at times not for over 20. The last full
# answer stands in for this long; a washer that is off never answers in full.
STATE_HOLD = timedelta(minutes=30)
# Supply registrations, by the code the official app files them under.
SUPPLIES = {
    "0x20": "auto_detergent",
    "0x21": "auto_softener",
    "0x10": "detergent",
    "0x11": "delicate_detergent",
}
UNREGISTERED = "0xFFFFFFFF"
# The last wash report the official app shows (0x40 is an access token).
REPORT_PROPERTIES = ["0x10", "0x11", "0x12", "0x13", "0x14", "0x15"]


def _scented(threshold: int) -> Callable[[int, int], str]:
    def name(generation: int, year: int) -> str:
        return "柔軟剤プラスコース" if generation >= threshold else "香りプラスコース"

    return name


def _by_year(since: int, new: str, old: str) -> Callable[[int, int], str]:
    return lambda generation, year: new if year >= since else old


# Built-in course names per machine type, as the official app lists them. A
# name may depend on the appliance generation (F0 byte 4) or model year (FC).
# Codes the app leaves blank are absent; codes past them are downloaded
# courses, whose names come from the cloud.
type CourseName = str | Callable[[int, int], str]
COURSES: dict[str, tuple[dict[int, CourseName], set[int]]] = {
    "drum": (
        {
            0: "標準コース",
            14: "標準コース",
            1: "時短コース",
            2: "シワ抑えコース",
            3: "おうち流コース",
            4: _scented(20),
            5: "温水極め洗いコース",
            6: "ホームクリーニングコース",
            7: _by_year(2026, "大物・毛布コース", "毛布コース"),
            9: "槽洗浄コース",
            11: _by_year(2020, "除菌・消臭コース", "消臭コース"),
            12: "サッと予洗いコース",
            13: "槽クリーンコース",
            15: "ガンコ汚れコース",
            25: "洗乾80分コース",
            27: "タオルケアコース",
        },
        {8, 10, *range(16, 25), 26, *range(28, 64)},
    ),
    "vertical": (
        {
            0: "標準コース",
            18: "標準コース",
            1: "おうち流コース",
            2: "10分洗濯コース",
            3: "サッと予洗いコース",
            4: "温風プラス洗いコース",
            5: "ホームクリーニングコース",
            6: "シワ抑えコース",
            7: "毛布コース",
            8: _scented(19),
            9: _by_year(2021, "ハンガー除菌・乾燥コース", "ハンガー乾燥コース"),
            10: "槽クリーンコース",
            11: _by_year(
                2021, "ハンガー除菌・消臭コース（５分）", "ハンガー消臭コース（５分）"
            ),
            12: _by_year(
                2021,
                "ハンガー除菌・消臭コース（１０分）",
                "ハンガー消臭コース（１０分）",
            ),
            13: _by_year(
                2021,
                "ハンガー除菌・消臭コース（３０分）",
                "ハンガー消臭コース（３０分）",
            ),
            17: "槽洗浄コース",
            19: "温つけおき洗いコース",
        },
        {*range(14, 17), *range(20, 64)},
    ),
    "auto": (
        {
            0: "標準コース",
            18: "標準コース",
            1: "おうち流コース",
            2: "10分洗濯コース",
            3: "サッと予洗いコース",
            4: _by_year(2026, "大物・毛布コース", "毛布コース"),
            5: "槽クリーンコース",
            6: "ガンコ汚れコース",
            7: "おしゃれ着コース",
            8: "シワ抑えコース",
            9: "槽洗浄コース",
            10: _scented(18),
            19: "ガンコつけおきコース",
            20: "ていねいすすぎコース",
        },
        {*range(11, 18), *range(21, 64)},
    ),
}


def _bytes(value: Any) -> bytes | None:
    if value is None:
        return None
    return bytes.fromhex(value.removeprefix("0x").removeprefix("0X"))


def parse_duration(value: Any) -> int | None:
    """ED contains separate hour/minute bytes; 0xFFFF means unknown."""
    data = _bytes(value)
    if data is None or len(data) != 2 or data[0] == 255 or data[1] > 59:
        return None
    return data[0] * 60 + data[1]


def builtin_course(
    code: int, machine: str, generation: int, year: int
) -> str | bool | None:
    """A built-in course's name, None for a blank one, False if downloaded."""
    names, blank = COURSES[machine]
    if code in blank:
        return None
    name = names.get(code)
    if name is None:
        return False
    return name if isinstance(name, str) else name(generation, year)


def parse_reservation(
    reserved: bool | None,
    machine: str | None,
    properties: dict[str, Any],
    now: datetime,
) -> datetime | None:
    """When a reservation is due: drums store a clock time (91), others a delay (92)."""
    if reserved is not True or machine is None:
        return None
    if machine == "drum":
        data = _bytes(properties.get("0X91"))
        if data is None or len(data) < 2 or data[0] > 23 or data[1] > 59:
            return None
        due = now.astimezone(JST).replace(
            hour=data[0], minute=data[1], second=0, microsecond=0
        )
        return due if due > now else due + timedelta(days=1)
    data = _bytes(properties.get("0X92"))
    if data is None or len(data) < 2 or data[1] > 59:
        return None
    due = now + timedelta(hours=data[0], minutes=data[1])
    return due.replace(second=0, microsecond=0)


def parse_supplies(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Registered detergents by role; an unregistered one is left out."""
    return {
        SUPPLIES[row["0x03"]]: row
        for row in record.get("0x10", [])
        if row.get("0x03") in SUPPLIES and row.get("0x00") != UNREGISTERED
    }


def parse_dose(level: int | None, supply: dict[str, Any] | None) -> str | None:
    """Compare the dose set in F9 with the registered detergent's standard dose."""
    if level is None or supply is None or "0x06" not in supply:
        return None
    standard = int(supply["0x06"], 16)
    if level == standard:
        return "standard"
    return "less" if level < standard else "more"


def parse_report(record: dict[str, Any]) -> dict[str, Any]:
    """The last wash report: its course, its message and when it ended."""
    finished = record.get("0x15")
    return {
        "last_wash": datetime.fromisoformat(finished) if finished else None,
        "last_wash_course": record.get("0x10") or None,
        "last_wash_report": record.get("0x14") or None,
    }


def level_name(level: int | None) -> str | None:
    """255 while enough is left: a dose does not lower it until it runs low."""
    if level is None:
        return None
    return {255: "sufficient", 0: "empty"}.get(level, "low")


def parse_dosing(value: Any) -> dict[str, Any]:
    """F9 holds each automatic dispenser's level, dose and whether it is in use.

    A dispenser that is switched off has no meaningful level or dose.
    """
    data = _bytes(value)
    if data is None or len(data) < 7:
        return dict.fromkeys(
            (
                "detergent_level",
                "detergent_raw_level",
                "softener_level",
                "softener_raw_level",
                "detergent_dose",
                "softener_dose",
            )
        )
    detergent, softener = data[3] == 1, data[6] == 1
    return {
        "detergent_level": level_name(data[2] if detergent else None),
        "detergent_raw_level": data[2] if detergent else None,
        "softener_level": level_name(data[5] if softener else None),
        "softener_raw_level": data[5] if softener else None,
        # Raw doses; named against the registered detergent by the coordinator.
        "detergent_dose": data[0] if detergent else None,
        "softener_dose": data[4] if softener else None,
    }


def _properties(data: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        key.upper(): value
        for item in data
        for key, value in item.items()
        if key != "time"
    }


def parse_wash_data(
    properties: dict[str, Any], now: datetime | None = None
) -> dict[str, Any]:
    """Decode established fields; do not guess unknown operation codes."""
    stage = hex_value(properties.get("0XE2"))
    fault = {0x41: True, 0x42: False}.get(hex_value(properties.get("0X88")))
    reserved = {0x41: True, 0x42: False}.get(hex_value(properties.get("0X90")))
    course = _bytes(properties.get("0XF4"))
    course_code = course[15] if course is not None and len(course) > 15 else None
    capabilities = _bytes(properties.get("0XF0"))
    machine_type = (
        capabilities[10]
        if capabilities is not None and len(capabilities) > 10
        else None
    )
    mode = hex_value(properties.get("0XD0"))
    state = OPERATION_STATES.get(stage)
    if stage == 0xEF and course_code == 63:
        state = "water_path_cleaning"
    if state in ACTIVE_STATES and mode == 0x42:
        state = "tub_cleaning"
    elif stage == 0x52 and machine_type in (1, 2) and mode == 0xBF:
        state = "tub_drying"
    if fault is True:
        state = "error"
    elif reserved is True and state in ("idle",):
        state = "reserved"
    running = None if state is None else state in ACTIVE_STATES
    remaining = parse_duration(properties.get("0XED"))
    if state not in ACTIVE_STATES or stage in (0xE4, 0xE5):
        remaining = None
    machine = MACHINE_TYPES.get(machine_type)
    model_year = _bytes(properties.get("0XFC"))
    return {
        "course_code": course_code,
        "machine": machine,
        "generation": capabilities[4] if capabilities and len(capabilities) > 4 else 0,
        "model_year": (
            int.from_bytes(model_year[1:3]) if model_year and len(model_year) > 2 else 0
        ),
        "reservation_time": parse_reservation(
            reserved, machine, properties, now or datetime.now(JST)
        ),
        "operation_state": state,
        "remaining_time": remaining,
        "running": running,
        "reserved": reserved,
        "fault": fault,
        **parse_dosing(properties.get("0XF9")),
    }


class WashDevice:
    """A washer reached through the WASH session."""

    def __init__(self, client: CocoroClient, device: Device) -> None:
        self.client = client
        self.device = device
        self._downloaded: dict[int, str | None] = {}
        self._full: dict[str, Any] = {}
        self._full_at = 0.0

    async def async_update(self) -> dict[str, Any]:
        body = await self.client.async_request(
            "sensors",
            "sensors_021",
            params={
                "device_id": self.device.device_id,
                "event_key": "echonet_property",
                "epc": WASH_PROPERTIES,
            },
        )
        properties = _properties(body["data"])
        if "0XE2" in properties:
            self._full, self._full_at = properties, time.monotonic()
        elif time.monotonic() - self._full_at < STATE_HOLD.total_seconds():
            properties = self._full
        state = parse_wash_data(properties)
        state["course"] = await self.async_course_name(state)
        return state

    async def async_course_name(self, state: dict[str, Any]) -> str | None:
        """Name the selected course; a downloaded one is looked up once."""
        code, machine = state["course_code"], state["machine"]
        if code is None or machine is None:
            return None
        name = builtin_course(code, machine, state["generation"], state["model_year"])
        if name is not False:
            return name
        if code not in self._downloaded:
            try:
                body = await self.client.async_request(
                    "sensors",
                    "sensors_post_021",
                    method="POST",
                    json={
                        "deviceToken": self.device.device_id,
                        "properties": [
                            {
                                "apg": "0x02",
                                "apc": ["0x00", "0x01", "0x02", "0x09"],
                                "code": {
                                    "0x00": {"0x00": "0x11"},
                                    "0x01": {"0x00": f"0x{code:02x}"},
                                },
                            }
                        ],
                    },
                )
            except CocoroResponseError:
                # Not known to the cloud (yet): try again on the next poll.
                return None
            self._downloaded[code] = (body["data"] or [{}])[0].get("0x02")
        return self._downloaded[code]

    async def async_get_supplies(self) -> dict[str, Any]:
        """Registered detergents and their standard doses."""
        return await self.client.async_request(
            "contents/supplies",
            "contents_supplies_021",
            method="POST",
            json={
                "deviceToken": self.device.device_id,
                "properties": [{"apg": "0x01", "apc": ["0x10", "0x20"]}],
            },
        )

    async def async_get_report(self) -> dict[str, Any]:
        """The report of the last wash."""
        return await self.client.async_request(
            "sensors",
            "sensors_post_021",
            method="POST",
            json={
                "deviceToken": self.device.device_id,
                "properties": [{"apg": "0x02", "apc": REPORT_PROPERTIES}],
            },
        )

    async def async_read_properties(self) -> dict[str, Any]:
        """Every readable property, raw, for fields that are not decoded yet."""
        body = await self.client.async_request(
            "sensors",
            "sensors_021",
            params={
                "device_id": self.device.device_id,
                "event_key": "echonet_property",
                "epc": READABLE_PROPERTIES,
            },
        )
        return dict(sorted(_properties(body["data"]).items()))

    async def async_get_course(self, course_id: str) -> dict:
        """Fetch the same device-specific course detail used by the official page."""
        body = await self.client.async_request(
            "sensors",
            "sensors_post_021",
            method="POST",
            json={
                "deviceToken": self.device.device_id,
                "properties": [
                    {
                        "apg": "0x02",
                        "apc": ["0x00", "0x01", "0x02", "0x04", "0x07", "0x08", "0x09"],
                        "code": {"0x00": {"0x00": "0x10"}, "0x01": {"0x00": course_id}},
                    }
                ],
            },
        )
        return body["data"][0]

    async def async_send_course(
        self, course_id: str, slot: int = 1, drying: bool = False
    ) -> dict:
        """Download a course; starting it requires the appliance's physical button."""
        course = await self.async_get_course(course_id)
        body = await self.client.async_request(
            "sensors",
            "sensors_021",
            params={
                "device_id": self.device.device_id,
                "event_key": "echonet_property",
                "epc": "0xF0+0xF1",
            },
        )
        properties = {key: value for row in body["data"] for key, value in row.items()}
        capabilities = _bytes(properties["0xF0"])
        slots = capabilities[26] if capabilities[11] & 0x20 else 1
        if not 1 <= slot <= slots:
            raise ValueError("Download slot does not exist on this appliance")
        commands = course_commands(course, properties["0xF1"], slot, drying)
        try:
            await self.client.async_request(
                "sync/epc",
                "sync_epc_032",
                method="POST",
                json={
                    "deviceToken": self.device.device_id,
                    "event_key": "echonet_control",
                    "data": commands,
                },
            )
        except CocoroResponseError as err:
            # ES-12X1 applies the download despite this specific response. The
            # official UI accepts it; require the registered course to match.
            if err.status != 400 or err.info != "xdt is invalid":
                raise
            expected = int(commands[1]["edt"][8:10], 16)
            registered = await self.async_registered_course(capabilities, slot)
            if (
                registered is None
                or registered[0] != expected
                or int(registered[1]["0x01"], 16) != int(course_id, 16)
            ):
                raise
        return {"accepted": True, "course": course["0x02"], "slot": slot}

    async def async_registered_course(self, capabilities: bytes, slot: int):
        """Read a download slot using the official DownloadFavorite lookup."""
        body = await self.client.async_request(
            "sensors",
            "sensors_021",
            params={
                "device_id": self.device.device_id,
                "event_key": "echonet_property",
                "epc": "0xF1+0xFA",
            },
        )
        properties = {key: value for row in body["data"] for key, value in row.items()}
        short_id = (
            _bytes(properties["0xFA"])[12 + 2 * slot]
            if capabilities[11] & 0x20
            else _bytes(properties["0xF1"])[0]
        )
        if short_id == 0:
            return None
        body = await self.client.async_request(
            "sensors",
            "sensors_post_021",
            method="POST",
            json={
                "deviceToken": self.device.device_id,
                "properties": [
                    {
                        "apg": "0x02",
                        "apc": ["0x00", "0x01", "0x02", "0x09"],
                        "code": {
                            "0x00": {"0x00": "0x11"},
                            "0x01": {"0x00": f"0x{short_id:08x}"},
                        },
                    }
                ],
            },
        )
        return short_id, body["data"][0]


def course_commands(
    course: dict, current_f1: str, slot: int, drying: bool
) -> list[dict]:
    """Match NaviCourseDetailSend's EPC payload, preserving unrelated F1 bits."""
    if course["0x07"] != "0x01":
        raise ValueError("This course cannot be downloaded to the appliance")
    variants = {row["0x00"]: row["0x10"] for row in course["0x08"]}
    kind = "0x01" if drying else "0x00"
    if kind not in variants:
        raise ValueError("This course does not support the selected drying option")
    values = variants[kind]
    f1 = (
        current_f1[:8]
        + values["0x01"][2:].upper()
        + f"{slot - 1:02x}"
        + current_f1[14:18]
    )
    commands = [{"epc": "0xD0", "edt": values["0x00"]}, {"epc": "0xF1", "edt": f1}]
    # E4 is omitted by the official application when the washing-time field is zero.
    fields = {
        "0xE4": "0x02",
        "0xE5": "0x03",
        "0xE6": "0x04",
        "0xE7": "0x05",
        "0xE8": "0x06",
        "0xE9": "0x07",
    }
    commands.extend(
        {"epc": epc, "edt": values[key]}
        for epc, key in fields.items()
        if epc != "0xE4" or variants.get("0x00", values)["0x02"] != "0x00"
    )
    return commands
