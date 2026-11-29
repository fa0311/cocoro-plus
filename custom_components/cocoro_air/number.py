"""Temperature thresholds of Sharp's cloud notifications."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CocoroAirCoordinator, CocoroConfigEntry
from .entity import CocoroEntity, async_add_appliance_entities

PARALLEL_UPDATES = 1

THRESHOLDS = ("temperature_lower", "temperature_upper")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CocoroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the thresholds of every air cleaner, present and future."""
    async_add_appliance_entities(
        entry,
        async_add_entities,
        air=lambda coordinator: [
            NotificationThreshold(coordinator, threshold) for threshold in THRESHOLDS
        ],
    )


class NotificationThreshold(CocoroEntity[CocoroAirCoordinator], NumberEntity):
    """The room temperature beyond which Sharp's cloud notifies."""

    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 40
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: CocoroAirCoordinator, threshold: str) -> None:
        super().__init__(coordinator, f"notify_{threshold}")
        self._threshold = threshold

    @property
    def native_value(self) -> int | None:
        notifications = self.state_data.get("notifications") or {}
        return (notifications.get("temperature_detail") or {}).get(self._threshold)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_notifications({self._threshold: int(value)})
