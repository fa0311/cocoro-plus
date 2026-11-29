"""Switches for an air cleaner's power, cloud service and notifications."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Device
from .coordinator import CocoroAirCoordinator, CocoroConfigEntry
from .entity import CocoroEntity, async_add_appliance_entities

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class CocoroSwitchDescription(SwitchEntityDescription):
    """A switch for an appliance setting or a cloud notification."""

    exists_fn: Callable[[Device], bool] = lambda device: True


CONTROL_SWITCHES = (
    CocoroSwitchDescription(key="power"),
    CocoroSwitchDescription(
        key="cloud",
        entity_category=EntityCategory.CONFIG,
        exists_fn=lambda device: bool(device.spec.get("hasCloudService")),
    ),
)
# Keys are "notify_" followed by the preference's name in the cloud.
NOTIFICATION_SWITCHES = (
    CocoroSwitchDescription(
        key="notify_air_cleaner", entity_category=EntityCategory.CONFIG
    ),
    CocoroSwitchDescription(
        key="notify_temperature", entity_category=EntityCategory.CONFIG
    ),
    CocoroSwitchDescription(
        key="notify_human",
        entity_category=EntityCategory.CONFIG,
        exists_fn=lambda device: bool(device.spec.get("hasHumanSensor")),
    ),
)
_STATE_KEYS = {"power": "power", "cloud": "cloud_enabled"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CocoroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches of every air cleaner, present and future."""

    def air(coordinator: CocoroAirCoordinator) -> list[SwitchEntity]:
        return [
            entity_class(coordinator, description)
            for entity_class, descriptions in (
                (ControlSwitch, CONTROL_SWITCHES),
                (NotificationSwitch, NOTIFICATION_SWITCHES),
            )
            for description in descriptions
            if description.exists_fn(coordinator.device)
        ]

    async_add_appliance_entities(entry, async_add_entities, air=air)


class CocoroSwitch(CocoroEntity[CocoroAirCoordinator], SwitchEntity):
    """Shared plumbing: both kinds of switch only differ in how they are set."""

    entity_description: CocoroSwitchDescription

    def __init__(
        self, coordinator: CocoroAirCoordinator, description: CocoroSwitchDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def _async_set(self, enabled: bool) -> None:
        raise NotImplementedError

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)


class ControlSwitch(CocoroSwitch):
    """A setting of the appliance itself."""

    @property
    def is_on(self) -> bool | None:
        return self.state_data.get(_STATE_KEYS[self.entity_description.key])

    async def _async_set(self, enabled: bool) -> None:
        await self.coordinator.async_control(self.entity_description.key, enabled)


class NotificationSwitch(CocoroSwitch):
    """Whether Sharp's cloud sends a kind of notification."""

    @property
    def _preference(self) -> str:
        return self.entity_description.key.removeprefix("notify_")

    @property
    def is_on(self) -> bool | None:
        return (self.state_data.get("notifications") or {}).get(self._preference)

    async def _async_set(self, enabled: bool) -> None:
        await self.coordinator.async_set_notifications({self._preference: enabled})
