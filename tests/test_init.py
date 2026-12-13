"""Setting up an account and following its appliances."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.cocoro_air import async_remove_config_entry_device
from custom_components.cocoro_air.api import AuthenticationError, CocoroError
from custom_components.cocoro_air.const import (
    DISCOVERY_INTERVAL,
    DOMAIN,
    STALE_AFTER_DISCOVERIES,
    Service,
)
from custom_components.cocoro_air.coordinator import FAILURES_BEFORE_UNAVAILABLE
from custom_components.cocoro_air.wash import STATE_HOLD

from .conftest import AIR_1, AIR_2, WASH_1, FakeCloud, air_info


async def discover(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let the next periodic discovery happen."""
    freezer.tick(DISCOVERY_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def device(hass: HomeAssistant, device_id: str) -> dr.DeviceEntry | None:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, device_id), entry.entry_id
    )


async def test_setup_creates_every_appliance(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    assert loaded_entry.state is ConfigEntryState.LOADED

    purifier = device(hass, AIR_1)
    assert purifier.name == "Purifier"
    assert purifier.model == "KISX70"
    assert purifier.sw_version == "SHARP_A04"
    assert device(hass, WASH_1).name == "Washer"

    states = {
        "sensor.study_purifier_temperature": "22",
        "sensor.study_purifier_humidity": "50",
        "sensor.study_purifier_pm2_5": "8",
        "sensor.study_purifier_operating_status": "auto",
        "sensor.study_purifier_electricity_rate": "31.0",
        "sensor.study_purifier_outdoor_temperature": "12.0",
        "sensor.study_purifier_dust_filter_remaining_life": "98",
        "sensor.study_purifier_back_panel_last_cleaned": "2026-11-27T12:55:02+00:00",
        "binary_sensor.study_purifier_water_tank": "on",
        "binary_sensor.study_purifier_humidifying": "on",
        "binary_sensor.study_purifier_dust_filter_care_required": "unknown",
        "switch.study_purifier_power": "on",
        "switch.study_purifier_cloud_home_fit": "on",
        "switch.study_purifier_temperature_notification": "off",
        "fan.study_purifier_air_purifier": "on",
        "humidifier.study_purifier_humidity_mode": "on",
        "number.study_purifier_temperature_lower_notification": "unknown",
        "button.study_purifier_refresh_cloud_data": "unknown",
        "sensor.washer_operation_state": "washing",
        "sensor.washer_remaining_time": "95",
        "sensor.washer_detergent_level": "low",
        "sensor.washer_softener_level": "unknown",
        "sensor.washer_course": "標準コース",
        "sensor.washer_reservation_time": "unknown",
        "sensor.washer_detergent_dose": "standard",
        "sensor.washer_softener_dose": "unknown",
        "sensor.washer_auto_dispensed_detergent": "アタックZERO ドラム式専用",
        "sensor.washer_auto_dispensed_softener": "unknown",
        "sensor.washer_detergent": "unknown",
        "sensor.washer_last_wash": "2026-12-06T09:44:04+00:00",
        "sensor.washer_last_wash_course": "標準コース",
        "sensor.washer_last_wash_report": "綿多めの衣類と判定しました。",
        "binary_sensor.washer_running": "on",
        "binary_sensor.washer_fault": "off",
    }
    assert {entity_id: hass.states.get(entity_id).state for entity_id in states} == (
        states
    )
    # The back panel has no lifetime, so it gets no remaining-life sensor.
    assert hass.states.get("sensor.study_purifier_back_panel_remaining_life") is None
    assert hass.states.get("fan.study_purifier_air_purifier").attributes[
        "preset_mode"
    ] == ("auto")


async def test_unique_ids_stay_compatible(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """Entity IDs survive upgrades only as long as unique IDs do not change."""
    registry = er.async_get(hass)
    assert (
        registry.async_get("sensor.study_purifier_pm2_5").unique_id == f"{AIR_1}_pm25"
    )
    assert (
        registry.async_get("sensor.study_purifier_dust_filter_remaining_life").unique_id
        == f"{AIR_1}_dust_filter_remaining"
    )
    assert (
        registry.async_get(
            "binary_sensor.study_purifier_dust_filter_care_required"
        ).unique_id
        == f"{AIR_1}_care_dust_filter"
    )
    assert (
        registry.async_get("sensor.washer_operation_state").unique_id
        == f"{WASH_1}_operation_state"
    )


async def test_appliance_registered_later_is_added(
    hass: HomeAssistant,
    cloud: FakeCloud,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert device(hass, AIR_2) is None

    cloud.devices[Service.AIR].append(air_info(AIR_2, "Bedroom"))
    await discover(hass, freezer)

    assert device(hass, AIR_2).name == "Bedroom"
    assert hass.states.get("sensor.study_bedroom_temperature").state == "22"
    assert hass.states.get("fan.study_bedroom_air_purifier").state == "on"
    assert (
        hass.states.get("sensor.study_bedroom_dust_filter_remaining_life").state == "98"
    )


async def test_appliance_removed_from_account_is_deleted(
    hass: HomeAssistant,
    cloud: FakeCloud,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    cloud.devices[Service.WASH].clear()

    for _ in range(STALE_AFTER_DISCOVERIES - 1):
        await discover(hass, freezer)
        assert device(hass, WASH_1) is not None

    await discover(hass, freezer)

    assert device(hass, WASH_1) is None
    assert hass.states.get("sensor.washer_operation_state") is None
    assert WASH_1 not in loaded_entry.runtime_data.data
    assert device(hass, AIR_1) is not None


async def test_appliance_missing_once_is_kept(
    hass: HomeAssistant,
    cloud: FakeCloud,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    washers = cloud.devices[Service.WASH]
    cloud.devices[Service.WASH] = []
    for _ in range(STALE_AFTER_DISCOVERIES - 1):
        await discover(hass, freezer)

    cloud.devices[Service.WASH] = washers
    await discover(hass, freezer)
    cloud.devices[Service.WASH] = []
    await discover(hass, freezer)

    assert device(hass, WASH_1) is not None


async def test_failed_discovery_changes_nothing(
    hass: HomeAssistant,
    cloud: FakeCloud,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    cloud.errors["devices/cocoro-home"] = CocoroError("unreachable")
    for _ in range(STALE_AFTER_DISCOVERIES + 1):
        await discover(hass, freezer)

    assert device(hass, AIR_1) is not None
    assert device(hass, WASH_1) is not None
    assert hass.states.get("sensor.study_purifier_temperature").state == "22"


async def test_offline_appliance_still_gets_entities(
    hass: HomeAssistant, cloud: FakeCloud, entry: MockConfigEntry
) -> None:
    cloud.errors["sensors"] = CocoroError("Device is unavailable")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.washer_operation_state").state == "unavailable"
    assert hass.states.get("sensor.study_purifier_temperature").state == "22"


async def test_failed_cloud_extras_keep_the_appliance_available(
    hass: HomeAssistant, cloud: FakeCloud, entry: MockConfigEntry
) -> None:
    cloud.errors["latest/air-cleaner"] = CocoroError("COCORO HTTP status 500")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.study_purifier_temperature").state == "22"
    assert hass.states.get("sensor.study_purifier_electricity_rate").state == "unknown"


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (CocoroError("unreachable"), ConfigEntryState.SETUP_RETRY),
        (AuthenticationError("rejected"), ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_setup_failures(
    hass: HomeAssistant,
    cloud: FakeCloud,
    entry: MockConfigEntry,
    error: Exception,
    state: ConfigEntryState,
) -> None:
    cloud.login_error = error

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is state
    reauth = any(entry.async_get_active_flows(hass, {"reauth"}))
    assert reauth is (state is ConfigEntryState.SETUP_ERROR)


async def test_unload_stops_polling(
    hass: HomeAssistant,
    cloud: FakeCloud,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    account = loaded_entry.runtime_data
    polled = cloud.requests.copy()

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert loaded_entry.state is ConfigEntryState.NOT_LOADED

    await discover(hass, freezer)
    assert cloud.requests == polled
    assert account.data


async def test_only_absent_devices_can_be_deleted_by_hand(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    washer = device(hass, WASH_1)
    assert not await async_remove_config_entry_device(hass, loaded_entry, washer)

    del loaded_entry.runtime_data.data[WASH_1]
    assert await async_remove_config_entry_device(hass, loaded_entry, washer)


async def refresh_washer(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.data[WASH_1].async_refresh()
    await hass.async_block_till_done()


async def test_washer_keeps_its_last_full_state(
    hass: HomeAssistant,
    cloud: FakeCloud,
    freezer: FrozenDateTimeFactory,
    loaded_entry: MockConfigEntry,
) -> None:
    assert (
        hass.states.get("sensor.washer_detergent_level").attributes["raw_level"] == 100
    )
    # Identification only, as the cloud answers most polls.
    cloud.responses["sensors"] = {"data": [{"0x8A": "0x000005"}]}
    freezer.tick(STATE_HOLD - timedelta(minutes=1))
    await refresh_washer(hass, loaded_entry)
    assert hass.states.get("sensor.washer_operation_state").state == "washing"

    freezer.tick(timedelta(minutes=2))
    await refresh_washer(hass, loaded_entry)
    assert hass.states.get("sensor.washer_operation_state").state == "unknown"


async def test_only_repeated_failures_make_an_appliance_unavailable(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry
) -> None:
    cloud.errors["sensors"] = CocoroError("Device is unavailable")
    for _ in range(FAILURES_BEFORE_UNAVAILABLE - 1):
        await refresh_washer(hass, loaded_entry)
        assert hass.states.get("sensor.washer_operation_state").state == "washing"

    await refresh_washer(hass, loaded_entry)
    assert hass.states.get("sensor.washer_operation_state").state == "unavailable"
