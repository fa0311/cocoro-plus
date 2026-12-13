"""Sensors for air cleaners and washers."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfDensity,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import Device
from .cloud import supply_has_life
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
from .wash import DOSE_OPTIONS, LEVEL_OPTIONS, STATE_OPTIONS

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class CocoroSensorDescription(SensorEntityDescription):
    """A sensor read from one key of the appliance state."""

    state_key: str | None = None
    exists_fn: Callable[[Device], bool] = lambda device: True
    # Explains a missing reading: low, high, measuring, unsupported or unknown.
    has_measurement_status: bool = False
    # Attribute names and the state keys they show.
    attributes: dict[str, str] | None = None


def _has_forecast(device: Device) -> bool:
    return bool(device.zip_code)


AIR_SENSORS = (
    CocoroSensorDescription(
        key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        has_measurement_status=True,
    ),
    CocoroSensorDescription(
        key="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        has_measurement_status=True,
    ),
    CocoroSensorDescription(
        key="pm25",
        device_class=SensorDeviceClass.PM25,
        native_unit_of_measurement=UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda device: device.has_pm25,
        has_measurement_status=True,
    ),
    CocoroSensorDescription(
        key="cleaned_air_volume", state_class=SensorStateClass.MEASUREMENT
    ),
    CocoroSensorDescription(key="odor_level", state_class=SensorStateClass.MEASUREMENT),
    CocoroSensorDescription(
        key="dust_level",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda device: device.has_dust,
    ),
    CocoroSensorDescription(
        key="cleanliness_level", state_class=SensorStateClass.MEASUREMENT
    ),
    CocoroSensorDescription(key="operating_status", state_key="current_mode"),
    CocoroSensorDescription(
        key="brightness",
        exists_fn=lambda device: bool(device.spec.get("hasLightSensor")),
    ),
    CocoroSensorDescription(
        key="cost_today",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="JPY",
    ),
    CocoroSensorDescription(
        key="cost_month",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="JPY",
    ),
    CocoroSensorDescription(
        key="electricity_rate",
        native_unit_of_measurement="JPY/kWh",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    CocoroSensorDescription(
        key="outdoor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=_has_forecast,
    ),
    CocoroSensorDescription(
        key="outdoor_humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=_has_forecast,
    ),
    CocoroSensorDescription(key="pollen", exists_fn=_has_forecast),
    CocoroSensorDescription(key="pm25_forecast", exists_fn=_has_forecast),
    CocoroSensorDescription(key="yellow_sand", exists_fn=_has_forecast),
    CocoroSensorDescription(key="laundry", exists_fn=_has_forecast),
    CocoroSensorDescription(key="weather_code", exists_fn=_has_forecast),
)
WASH_SENSORS = (
    CocoroSensorDescription(
        key="operation_state",
        device_class=SensorDeviceClass.ENUM,
        options=STATE_OPTIONS,
    ),
    CocoroSensorDescription(
        key="remaining_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    CocoroSensorDescription(
        key="detergent_level",
        device_class=SensorDeviceClass.ENUM,
        options=LEVEL_OPTIONS,
        attributes={"raw_level": "detergent_raw_level"},
    ),
    CocoroSensorDescription(
        key="softener_level",
        device_class=SensorDeviceClass.ENUM,
        options=LEVEL_OPTIONS,
        attributes={"raw_level": "softener_raw_level"},
    ),
    CocoroSensorDescription(key="course"),
    CocoroSensorDescription(
        key="reservation_time", device_class=SensorDeviceClass.TIMESTAMP
    ),
    CocoroSensorDescription(
        key="detergent_dose", device_class=SensorDeviceClass.ENUM, options=DOSE_OPTIONS
    ),
    CocoroSensorDescription(
        key="softener_dose", device_class=SensorDeviceClass.ENUM, options=DOSE_OPTIONS
    ),
    CocoroSensorDescription(key="auto_detergent"),
    CocoroSensorDescription(key="auto_softener"),
    CocoroSensorDescription(key="detergent"),
    CocoroSensorDescription(key="delicate_detergent"),
    CocoroSensorDescription(key="last_wash", device_class=SensorDeviceClass.TIMESTAMP),
    CocoroSensorDescription(key="last_wash_course"),
    CocoroSensorDescription(key="last_wash_report"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CocoroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of every appliance, present and future."""

    def sensors(
        coordinator: CocoroCoordinator,
        descriptions: Iterable[CocoroSensorDescription],
    ) -> list[CocoroSensor]:
        return [
            CocoroSensor(coordinator, description)
            for description in descriptions
            if description.exists_fn(coordinator.device)
        ]

    def air(coordinator: CocoroAirCoordinator) -> list[CocoroSensor]:
        def supply(name: str) -> list[SensorEntity]:
            entities: list[SensorEntity] = [SupplyLastCleanedSensor(coordinator, name)]
            if supply_has_life(name, coordinator.spec):
                entities.append(SupplyRemainingSensor(coordinator, name))
            return entities

        async_add_supply_entities(entry, coordinator, async_add_entities, supply)
        return sensors(coordinator, AIR_SENSORS)

    def wash(coordinator: CocoroWashCoordinator) -> list[CocoroSensor]:
        return sensors(coordinator, WASH_SENSORS)

    async_add_appliance_entities(entry, async_add_entities, air=air, wash=wash)


class CocoroSensor(CocoroEntity[CocoroCoordinator], SensorEntity):
    """A reading from the appliance state."""

    entity_description: CocoroSensorDescription

    def __init__(
        self, coordinator: CocoroCoordinator, description: CocoroSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        description = self.entity_description
        return self.state_data.get(description.state_key or description.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        description = self.entity_description
        if description.attributes:
            return {
                name: self.state_data.get(key)
                for name, key in description.attributes.items()
            }
        if not description.has_measurement_status:
            return None
        key = f"{description.key}_status"
        return {"measurement_status": self.state_data.get(key)}


class SupplySensor(CocoroEntity[CocoroAirCoordinator], SensorEntity):
    """Something the cloud tracks about a filter or other consumable."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _field: str

    def __init__(self, coordinator: CocoroAirCoordinator, name: str) -> None:
        super().__init__(coordinator, f"{name}_{self._field}")
        self._name = name

    @property
    def supply(self) -> dict[str, Any]:
        return self.state_data.get("supplies", {}).get(self._name, {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "part_model": self.supply.get("model"),
            "cleaning_interval_hours": self.supply.get("cleaning_interval_hours"),
        }


class SupplyRemainingSensor(SupplySensor):
    """Remaining life, from the appliance's own usage counters."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _field = "remaining"

    @property
    def native_value(self) -> int | None:
        return self.supply.get("remaining")


class SupplyLastCleanedSensor(SupplySensor):
    """When care was last recorded in the cloud."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _field = "last_cleaned"

    @property
    def native_value(self) -> datetime | None:
        value = self.supply.get("last_cleaned")
        return dt_util.parse_datetime(value) if value else None
