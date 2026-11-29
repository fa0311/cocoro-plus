"""Upgrading from entries that stored a chosen list of appliances."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cocoro_air.const import DOMAIN

from .conftest import AIR_1, EMAIL, WASH_1, FakeCloud


def old_entry(
    hass: HomeAssistant, unique_id: str | None, device: dict
) -> MockConfigEntry:
    """A version 2 entry, as left behind by the appliance selection."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="COCORO AIR & WASH",
        unique_id=unique_id,
        version=2,
        data={
            CONF_EMAIL: EMAIL.title(),
            CONF_PASSWORD: "secret",
            "devices": [device],
        },
    )
    entry.add_to_hass(hass)
    return entry


def register(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    device_id: str,
    name: str,
    entities: dict[str, str],
) -> None:
    """Register a device with entities given as ``domain.object_id: unique_id``."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, device_id)}, name=name
    )
    for entity_id, unique_id in entities.items():
        domain, object_id = entity_id.split(".")
        er.async_get(hass).async_get_or_create(
            domain,
            DOMAIN,
            unique_id,
            config_entry=entry,
            device_id=device.id,
            suggested_object_id=object_id,
        )


async def test_entries_of_one_account_are_merged(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    air = old_entry(hass, None, {"device_id": AIR_1, "service": "air"})
    wash = old_entry(hass, EMAIL, {"device_id": WASH_1, "service": "wash"})
    register(
        hass,
        air,
        AIR_1,
        "Cocoro Air KISX70",
        {
            "sensor.cocoro_air_kisx70_temperature": f"{AIR_1}_temperature",
            "sensor.cocoro_air_kisx70_water_tank": f"{AIR_1}_water_tank",
            "binary_sensor.cocoro_air_kisx70_water_tank": f"{AIR_1}_water_tank",
            "fan.cocoro_air_kisx70_air_purifier": f"{DOMAIN}_{AIR_1}_fan",
            "switch.cocoro_air_kisx70_humidification": f"{DOMAIN}_{AIR_1}_humidification",
        },
    )
    register(
        hass,
        wash,
        WASH_1,
        "My washer",
        {"sensor.my_washer_operation_state": f"{WASH_1}_operation_state"},
    )

    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()

    # The entry that already identified the account survives.
    assert hass.config_entries.async_entries(DOMAIN) == [wash]
    assert wash.state is ConfigEntryState.LOADED
    assert wash.version == 3
    assert wash.unique_id == EMAIL
    assert wash.title == EMAIL.title()
    assert wash.data == {CONF_EMAIL: EMAIL.title(), CONF_PASSWORD: "secret"}

    # Entity IDs are kept, now fed by the entities of the merged entry.
    entities = er.async_get(hass)
    for entity_id, unique_id, state in (
        ("sensor.cocoro_air_kisx70_temperature", f"{AIR_1}_temperature", "22"),
        ("binary_sensor.cocoro_air_kisx70_water_tank", f"{AIR_1}_water_tank", "on"),
        ("fan.cocoro_air_kisx70_air_purifier", f"{AIR_1}_fan", "on"),
        ("sensor.my_washer_operation_state", f"{WASH_1}_operation_state", "washing"),
    ):
        entity = entities.async_get(entity_id)
        assert entity.unique_id == unique_id
        assert entity.config_entry_id == wash.entry_id
        assert hass.states.get(entity_id).state == state

    # Aliases kept for releases long gone are dropped.
    assert entities.async_get("sensor.cocoro_air_kisx70_water_tank") is None
    assert entities.async_get("switch.cocoro_air_kisx70_humidification") is None

    # Names follow the cloud from now on; what was shown before stays shown.
    devices = dr.async_get(hass)
    purifier = devices.async_get_device_by_identifier((DOMAIN, AIR_1), wash.entry_id)
    assert (purifier.name, purifier.name_by_user) == ("Purifier", "Cocoro Air KISX70")
    washer = devices.async_get_device_by_identifier((DOMAIN, WASH_1), wash.entry_id)
    assert (washer.name, washer.name_by_user) == ("Washer", "My washer")


async def test_single_entry_becomes_the_account(
    hass: HomeAssistant, cloud: FakeCloud
) -> None:
    entry = old_entry(hass, None, {"device_id": AIR_1, "service": "air"})

    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.unique_id) == (3, EMAIL)
    # The washer was never selected, but belongs to the account.
    assert hass.states.get("sensor.washer_operation_state").state == "washing"


async def test_current_entries_are_left_alone(
    hass: HomeAssistant, cloud: FakeCloud, entry: MockConfigEntry
) -> None:
    data = dict(entry.data)

    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.data == data
