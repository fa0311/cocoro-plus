"""Binary sensors for air cleaners and washers."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Device
from .coordinator import (
    CocoroAirCoordinator,
    CocoroConfigEntry,
    CocoroCoordinator,
    CocoroWashCoordinator,
)
from .entity import (
    CocoroEntity,
    async_add_appliance_entities,
    async_add_supply_entities,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class CocoroBinarySensorDescription(BinarySensorEntityDescription):
    """A binary sensor read from one key of the appliance state."""

    exists_fn: Callable[[Device], bool] = lambda device: True


def _has_humidifier(device: Device) -> bool:
    return device.has_humidifier


AIR_BINARY_SENSORS = (
    CocoroBinarySensorDescription(
        key="water_tank",
        device_class=BinarySensorDeviceClass.MOISTURE,
        exists_fn=_has_humidifier,
    ),
    CocoroBinarySensorDescription(key="humidifying", exists_fn=_has_humidifier),
    CocoroBinarySensorDescription(
        key="water_empty",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=_has_humidifier,
    ),
    CocoroBinarySensorDescription(key="plasma_enabled"),
    CocoroBinarySensorDescription(
        key="child_lock",
        exists_fn=lambda device: bool(
            device.spec.get("hasChildLock") or device.spec.get("hasPetMode")
        ),
    ),
    CocoroBinarySensorDescription(
        key="light_sensor_bright",
        exists_fn=lambda device: bool(device.spec.get("hasLightSensor")),
    ),
    CocoroBinarySensorDescription(
        key="care_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    CocoroBinarySensorDescription(
        key="unit_date_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    CocoroBinarySensorDescription(
        key="unit_out_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)
WASH_BINARY_SENSORS = (
    CocoroBinarySensorDescription(
        key="running", device_class=BinarySensorDeviceClass.RUNNING
    ),
    CocoroBinarySensorDescription(key="reserved"),
    CocoroBinarySensorDescription(
        key="fault", device_class=BinarySensorDeviceClass.PROBLEM
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CocoroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors of every appliance, present and future."""

    def binary_sensors(
        coordinator: CocoroCoordinator,
        descriptions: Iterable[CocoroBinarySensorDescription],
    ) -> list[CocoroBinarySensor]:
        return [
            CocoroBinarySensor(coordinator, description)
            for description in descriptions
            if description.exists_fn(coordinator.device)
        ]

    def air(coordinator: CocoroAirCoordinator) -> list[CocoroBinarySensor]:
        async_add_supply_entities(
            entry,
            coordinator,
            async_add_entities,
            lambda name: [SupplyCareBinarySensor(coordinator, name)],
        )
        return binary_sensors(coordinator, AIR_BINARY_SENSORS)

    def wash(coordinator: CocoroWashCoordinator) -> list[CocoroBinarySensor]:
        return binary_sensors(coordinator, WASH_BINARY_SENSORS)

    async_add_appliance_entities(entry, async_add_entities, air=air, wash=wash)


class CocoroBinarySensor(CocoroEntity[CocoroCoordinator], BinarySensorEntity):
    """A flag from the appliance state; unknown while the appliance omits it."""

    entity_description: CocoroBinarySensorDescription

    def __init__(
        self,
        coordinator: CocoroCoordinator,
        description: CocoroBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        return self.state_data.get(self.entity_description.key)


class SupplyCareBinarySensor(CocoroEntity[CocoroAirCoordinator], BinarySensorEntity):
    """Whether a filter or other consumable is due for care."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: CocoroAirCoordinator, name: str) -> None:
        super().__init__(coordinator, f"care_{name}")
        self._name = name

    @property
    def is_on(self) -> bool | None:
        supply = self.state_data.get("supplies", {}).get(self._name, {})
        return supply.get("needs_cleaning")
