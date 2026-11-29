"""Base entity, and helpers that add entities as appliances and supplies appear."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import (
    CocoroAirCoordinator,
    CocoroConfigEntry,
    CocoroCoordinator,
    CocoroWashCoordinator,
)


class CocoroEntity[CoordinatorT: CocoroCoordinator](CoordinatorEntity[CoordinatorT]):
    """An entity of one appliance, named by its translation key."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: CoordinatorT, key: str) -> None:
        super().__init__(coordinator)
        device = coordinator.device
        self._attr_unique_id = f"{device.device_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.device_id)},
            name=device.name,
            manufacturer=MANUFACTURER,
            model=device.model_name,
            sw_version=device.firmware_version or None,
            suggested_area=device.place or None,
        )

    @property
    def state_data(self) -> dict[str, Any]:
        """The appliance's latest state; empty until the first successful poll."""
        return self.coordinator.data or {}


@callback
def async_add_appliance_entities(
    entry: CocoroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    *,
    air: Callable[[CocoroAirCoordinator], Iterable[Entity]] | None = None,
    wash: Callable[[CocoroWashCoordinator], Iterable[Entity]] | None = None,
) -> None:
    """Create a platform's entities for current and future appliances."""
    account = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        # Forget removed appliances so that they can be added again.
        known.intersection_update(account.data)
        entities: list[Entity] = []
        for device_id in account.data.keys() - known:
            known.add(device_id)
            coordinator = account.data[device_id]
            if isinstance(coordinator, CocoroAirCoordinator):
                entities.extend(air(coordinator) if air else ())
            else:
                entities.extend(wash(coordinator) if wash else ())
        if entities:
            async_add_entities(entities)

    add_new()
    entry.async_on_unload(account.async_add_listener(add_new))


@callback
def async_add_supply_entities(
    entry: CocoroConfigEntry,
    coordinator: CocoroAirCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    create: Callable[[str], Iterable[Entity]],
) -> None:
    """Create entities per supply, known only once the cloud has listed them."""
    known: set[str] = set()

    @callback
    def add_new() -> None:
        supplies = (coordinator.data or {}).get("supplies", {})
        if new := supplies.keys() - known:
            known.update(new)
            async_add_entities(
                entity for name in sorted(new) for entity in create(name)
            )

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
