"""Washer fields decoded from the official app's JavaScript."""

from datetime import datetime

import pytest

from custom_components.cocoro_air.cloud import JST
from custom_components.cocoro_air.wash import (
    builtin_course,
    parse_dose,
    parse_reservation,
)

NOW = datetime(2026, 12, 13, 18, 30, tzinfo=JST)


@pytest.mark.parametrize(
    ("machine", "properties", "due"),
    [
        # Drums keep the clock time; one already past is tomorrow's.
        ("drum", {"0X91": "0x1000"}, datetime(2026, 12, 14, 16, 0, tzinfo=JST)),
        ("drum", {"0X91": "0x1700"}, datetime(2026, 12, 13, 23, 0, tzinfo=JST)),
        # Others keep the delay from now.
        ("vertical", {"0X92": "0x021E"}, datetime(2026, 12, 13, 21, 0, tzinfo=JST)),
        ("drum", {"0X91": "0xFFFF"}, None),
    ],
)
def test_reservation(machine: str, properties: dict, due: datetime | None) -> None:
    assert parse_reservation(True, machine, properties, NOW) == due
    assert parse_reservation(False, machine, properties, NOW) is None


def test_course_names() -> None:
    assert builtin_course(4, "drum", 0x17, 2025) == "柔軟剤プラスコース"
    assert builtin_course(4, "drum", 0x10, 2025) == "香りプラスコース"
    assert builtin_course(7, "drum", 0x17, 2025) == "毛布コース"
    assert builtin_course(7, "drum", 0x17, 2026) == "大物・毛布コース"
    # Blank in the app, and a downloaded course.
    assert builtin_course(8, "drum", 0x17, 2025) is None
    assert builtin_course(64, "drum", 0x17, 2025) is False


def test_dose() -> None:
    supply = {"0x05": "0x08", "0x06": "0x0A", "0x07": "0x0C"}
    assert [parse_dose(level, supply) for level in (8, 10, 12)] == [
        "less",
        "standard",
        "more",
    ]
    assert parse_dose(10, None) is None
    assert parse_dose(None, supply) is None
