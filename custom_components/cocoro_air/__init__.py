"""COCORO AIR & WASH: Sharp air cleaners and washers through COCORO MEMBERS."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import CocoroAccountCoordinator, CocoroConfigEntry
from .migration import async_migrate_integration
from .services import async_setup_services

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.FAN,
    Platform.HUMIDIFIER,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions and bring older config entries up to date."""
    async_setup_services(hass)
    await async_migrate_integration(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CocoroConfigEntry) -> bool:
    """Discover the account's appliances and set up their entities."""
    coordinator = CocoroAccountCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CocoroConfigEntry) -> bool:
    """Unload the entities; the coordinators stop polling on unload."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: CocoroConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting a device only once the account no longer has it."""
    return not any(
        identifier in entry.runtime_data.data
        for domain, identifier in device.identifiers
        if domain == DOMAIN
    )
