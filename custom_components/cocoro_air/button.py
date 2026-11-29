"""A button to reread an air cleaner's cloud information right away."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CocoroAirCoordinator, CocoroConfigEntry
from .entity import CocoroEntity, async_add_appliance_entities

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CocoroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the refresh button of every air cleaner, present and future."""
    async_add_appliance_entities(
        entry,
        async_add_entities,
        air=lambda coordinator: [RefreshCloudButton(coordinator)],
    )


class RefreshCloudButton(CocoroEntity[CocoroAirCoordinator], ButtonEntity):
    """Supplies, costs and forecasts are otherwise read every 15 minutes."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: CocoroAirCoordinator) -> None:
        super().__init__(coordinator, "refresh")

    async def async_press(self) -> None:
        await self.coordinator.async_refresh_cloud()
