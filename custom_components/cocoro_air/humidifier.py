"""Humidification of humidifying air cleaners."""

from __future__ import annotations

from typing import Any

from homeassistant.components.humidifier import (
    HumidifierDeviceClass,
    HumidifierEntity,
)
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
    """Set up the humidifier of every air cleaner that can be told to humidify."""
    async_add_appliance_entities(
        entry,
        async_add_entities,
        air=lambda coordinator: (
            [CocoroHumidifier(coordinator)]
            if coordinator.device.can_control_humidifier
            else []
        ),
    )


class CocoroHumidifier(CocoroEntity[CocoroAirCoordinator], HumidifierEntity):
    """Whether humidification is enabled; Sharp offers no target humidity."""

    _attr_device_class = HumidifierDeviceClass.HUMIDIFIER

    def __init__(self, coordinator: CocoroAirCoordinator) -> None:
        super().__init__(coordinator, "humidity_mode")

    @property
    def is_on(self) -> bool | None:
        return self.state_data.get("humidity_mode")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_control("humidification", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_control("humidification", False)
