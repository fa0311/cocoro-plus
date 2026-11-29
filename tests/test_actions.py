"""Entity controls and the integration's actions."""

from typing import Any

from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cocoro_air.api import CocoroError
from custom_components.cocoro_air.const import DOMAIN

from .conftest import AIR_1, WASH_1, FakeCloud


def device_id(hass: HomeAssistant, entry: MockConfigEntry, sharp_id: str) -> str:
    registry = dr.async_get(hass)
    return registry.async_get_device_by_identifier(
        (DOMAIN, sharp_id), entry.entry_id
    ).id


async def call(
    hass: HomeAssistant, domain: str, service: str, **data: Any
) -> dict[str, Any] | None:
    return await hass.services.async_call(
        domain, service, data, blocking=True, return_response=domain == DOMAIN
    )


@pytest.mark.parametrize(
    ("domain", "service", "entity", "extra", "commands"),
    [
        (
            "switch",
            "turn_off",
            "switch.study_purifier_power",
            {},
            [{"epc": "0x80", "edt": "0x31"}, {"opc": "k3", "odt": {"s6": "00"}}],
        ),
        (
            "fan",
            "set_preset_mode",
            "fan.study_purifier_air_purifier",
            {"preset_mode": "sleep"},
            [{"opc": "k3", "odt": {"s1": "11", "s5": "00"}}],
        ),
        (
            "humidifier",
            "turn_off",
            "humidifier.study_purifier_humidity_mode",
            {},
            [{"opc": "k3", "odt": {"s5": "00", "s7": "00"}}],
        ),
        (
            "switch",
            "turn_off",
            "switch.study_purifier_cloud_home_fit",
            {},
            [{"opc": "k3", "odt": {"s11": "0009"}}],
        ),
    ],
)
async def test_controls_send_appliance_commands(
    hass: HomeAssistant,
    cloud: FakeCloud,
    loaded_entry: MockConfigEntry,
    domain: str,
    service: str,
    entity: str,
    extra: dict[str, Any],
    commands: list[dict],
) -> None:
    await call(hass, domain, service, **{ATTR_ENTITY_ID: entity}, **extra)

    assert cloud.sent("sync/air-cleaner") == [
        {
            "deviceToken": AIR_1,
            "model_name": "KISX70",
            "additional_request": True,
            "event_key": "echonet_control",
            "data": commands,
        }
    ]


async def test_notification_settings_keep_other_preferences(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    await call(
        hass,
        "number",
        "set_value",
        entity_id="number.study_purifier_temperature_lower_notification",
        value=10,
    )
    await call(
        hass,
        "switch",
        "turn_on",
        entity_id="switch.study_purifier_temperature_notification",
    )

    kept = {"advertising": True, "air_cleaner": True}
    assert [body["data"] for body in cloud.sent("notify_setting/air-cleaner")] == [
        {
            **kept,
            "temperature": False,
            "temperature_detail": {"temperature_lower": 10, "temperature_upper": None},
        },
        {
            **kept,
            "temperature": True,
            "temperature_detail": {
                "temperature_lower": None,
                "temperature_upper": None,
            },
        },
    ]


async def test_failed_control_is_reported(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    cloud.errors["sync/air-cleaner"] = CocoroError("Cannot reach COCORO service")

    with pytest.raises(HomeAssistantError, match="Cannot reach COCORO service"):
        await call(hass, "switch", "turn_off", entity_id="switch.study_purifier_power")


async def test_unsupported_preset_is_rejected(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError):
        await call(
            hass,
            "fan",
            "set_preset_mode",
            entity_id="fan.study_purifier_air_purifier",
            preset_mode="turbo",
        )
    assert not cloud.sent("sync/air-cleaner")


async def test_get_cloud_info(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    response = await call(
        hass,
        DOMAIN,
        "get_cloud_info",
        **{ATTR_DEVICE_ID: device_id(hass, loaded_entry, AIR_1)},
    )

    assert response["model"] == "KISX70"
    assert "auto" in response["modes"]
    assert response["hourly_tariff"] == [31.0] * 24
    assert response["supplies"]["dust_filter"]["remaining"] == 98


async def test_maintain_supply_resets_counter_and_records_care(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    await call(
        hass,
        DOMAIN,
        "maintain_supply",
        **{ATTR_DEVICE_ID: device_id(hass, loaded_entry, AIR_1)},
        supply="dust_filter",
        action="replace",
    )

    assert cloud.sent("sync/air-cleaner")[0]["data"] == [
        {"opc": "k3", "odt": {"s4": "08"}}
    ]
    (record,) = cloud.sent("contents/control/supplies")
    assert record["properties"][0]["code"]["0x10"]["0x00"] == "0x00"


async def test_set_electricity_tariff(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    await call(
        hass,
        DOMAIN,
        "set_electricity_tariff",
        **{ATTR_DEVICE_ID: device_id(hass, loaded_entry, AIR_1)},
        hourly_prices=[27.5] * 24,
    )

    (body,) = cloud.sent("devices/control/air-cleaner")
    assert body["properties"][0]["code"]["0x50"]["0x11"] == ["0x00006B6C"] * 24


async def test_invalid_input_is_a_validation_error(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError, match="Exactly 24 hourly prices"):
        await call(
            hass,
            DOMAIN,
            "set_electricity_tariff",
            **{ATTR_DEVICE_ID: device_id(hass, loaded_entry, AIR_1)},
            hourly_prices=[27.5],
        )


async def test_actions_check_the_kind_of_appliance(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError) as error:
        await call(
            hass,
            DOMAIN,
            "get_cloud_info",
            **{ATTR_DEVICE_ID: device_id(hass, loaded_entry, WASH_1)},
        )
    assert error.value.translation_key == "unsupported_appliance"

    with pytest.raises(ServiceValidationError) as error:
        await call(hass, DOMAIN, "get_cloud_info", **{ATTR_DEVICE_ID: "nonexistent"})
    assert error.value.translation_key == "device_not_found"
