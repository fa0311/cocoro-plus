"""Bring config entries from before version 3 up to date.

Older entries stored a chosen list of appliances, and one account could be
split over several entries. An entry now stands for a whole account and
follows its appliances, so the entries of an account are merged into one.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN

VERSION = 3

# Aliases that only existed to keep the entity IDs of much older releases.
_RETIRED = (
    ("sensor", "water_tank"),
    ("sensor", "air_quality"),
    ("switch", "humidification"),
)


def _account(entry: ConfigEntry) -> str:
    return entry.data[CONF_EMAIL].strip().casefold()


async def async_migrate_integration(hass: HomeAssistant) -> None:
    """Migrate every older entry, merging those that share an account."""
    entries = hass.config_entries.async_entries(DOMAIN)
    # The entry already identified by the account keeps it; otherwise the first.
    keepers: dict[str, ConfigEntry] = {}
    for entry in sorted(entries, key=lambda entry: entry.unique_id != _account(entry)):
        keepers.setdefault(_account(entry), entry)
    for entry in entries:
        if entry.version >= VERSION:
            continue
        _async_migrate_registries(hass, entry)
        keeper = keepers[_account(entry)]
        if entry is not keeper:
            _async_move_registries(hass, entry, keeper)
            await hass.config_entries.async_remove(entry.entry_id)
            continue
        email = entry.data[CONF_EMAIL].strip()
        hass.config_entries.async_update_entry(
            entry,
            data={CONF_EMAIL: email, CONF_PASSWORD: entry.data[CONF_PASSWORD]},
            options={},
            title=email,
            unique_id=_account(entry),
            version=VERSION,
        )


@callback
def _async_migrate_registries(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Keep what users see stable while dropping the old bookkeeping."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        # Device names now follow the cloud; pin the name shown until now.
        if device.name_by_user is None and device.name:
            devices.async_update_device(device.id, name_by_user=device.name)
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        # Some releases prefixed unique IDs with the domain.
        unique_id = entity.unique_id.removeprefix(f"{DOMAIN}_")
        if any(
            entity.domain == domain and unique_id.endswith(f"_{key}")
            for domain, key in _RETIRED
        ) or (
            unique_id != entity.unique_id
            and entities.async_get_entity_id(entity.domain, DOMAIN, unique_id)
        ):
            entities.async_remove(entity.entity_id)
        elif unique_id != entity.unique_id:
            entities.async_update_entity(entity.entity_id, new_unique_id=unique_id)


@callback
def _async_move_registries(
    hass: HomeAssistant, entry: ConfigEntry, target: ConfigEntry
) -> None:
    """Hand an entry's devices and entities over to the account's entry."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    # Entities first: moving a device removes those left on its old entry.
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        entities.async_update_entity(entity.entity_id, config_entry_id=target.entry_id)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        devices.async_update_device(device.id, new_config_entry_id=target.entry_id)
