"""The air cleaner itself, with Sharp's operating modes as presets."""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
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
    """Set up the fan of every air cleaner, present and future."""
    async_add_appliance_entities(
        entry, async_add_entities, air=lambda coordinator: [CocoroFan(coordinator)]
    )


class CocoroFan(CocoroEntity[CocoroAirCoordinator], FanEntity):
    """Power and operating mode; Sharp offers no speed percentage."""

    _attr_supported_features = (
        FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: CocoroAirCoordinator) -> None:
        super().__init__(coordinator, "fan")

    @property
    def is_on(self) -> bool | None:
        return self.state_data.get("power")

    @property
    def preset_modes(self) -> list[str]:
        return self.coordinator.modes

    @property
    def preset_mode(self) -> str | None:
        mode = self.state_data.get("current_mode")
        return mode if mode in self.preset_modes else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Report states that are not selectable presets, such as cleaning."""
        return {"operating_status": self.state_data.get("current_mode")}

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self.coordinator.async_control("mode", preset_mode)

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        # The official API only accepts presets while the appliance is running.
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
        else:
            await self.coordinator.async_control("power", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_control("power", False)
