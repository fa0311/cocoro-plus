"""Actions for cloud records and settings that have no entity."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
import voluptuous as vol

from .cloud import (
    SUPPLY_TYPES,
    api_timestamp,
    decode_cost_records,
    decode_tariff,
    first_record,
    history_properties,
    pet_payload,
    supplies_action_commands,
    supplies_reset_payload,
    tariff_payload,
)
from .const import DOMAIN
from .coordinator import (
    CocoroAirCoordinator,
    CocoroCoordinator,
    CocoroWashCoordinator,
    api_errors,
)
from .protocol import parse_status

COURSE_ID = vol.Match(r"^0x[0-9a-fA-F]{8}$")
PREFILTERS = ["prefilter", "humidifying_prefilter"]
REPLACEABLE = (
    "dust_filter",
    "deodorizing_filter",
    "humidifying_filter",
    "ion_cartridge",
)
NOTIFICATIONS = {"air_cleaner", "temperature", "temperature_lower", "temperature_upper"}


def _pet_id(pet: dict) -> str | None:
    return pet.get("0x00", {}).get("0x00")


def _parse_time(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("Include a timezone in the date and time")
    return moment


async def _async_get_cloud_info(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    await coordinator.async_refresh_cloud()
    state = coordinator.data or {}
    return {
        "model": coordinator.device.model_name,
        "capabilities": coordinator.spec,
        "modes": coordinator.modes,
        "supplies": state.get("supplies", {}),
        "pets": state.get("pets", []),
        "notifications": state.get("notifications"),
        "hourly_tariff": decode_tariff(first_record(state.get("tariff"))),
    }


async def _async_get_weather(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    return await coordinator.api.async_get_weather(data.get("date"))


async def _async_get_history(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    costs = data["kind"] != "air"
    start = api_timestamp(_parse_time(data["from_time"]), wall_clock=costs)
    end = api_timestamp(_parse_time(data["to_time"]), wall_clock=costs)
    if start > end:
        raise ValueError("from_time must precede to_time")
    body = await coordinator.api.async_get_history(
        history_properties(data["kind"]), start, end, data["count"], data["offset"]
    )
    if costs:
        return {"records": decode_cost_records(body), "count": body.get("count")}
    rows_by_time: dict[str, list[dict]] = defaultdict(list)
    for row in body.get("data", []):
        rows_by_time[row.get("time") or ""].append(row)
    records = []
    for moment, rows in sorted(rows_by_time.items()):
        status = parse_status({"data": rows}, coordinator.spec)
        del status["properties"]
        records.append({"time": moment or None, **status})
    return {"records": records, "count": body.get("count")}


async def _async_set_pet(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    if not coordinator.spec.get("hasPetMode"):
        raise ValueError("Pet mode is unsupported")
    pet_id = data.get("pet_id")
    pets = (await coordinator.api.async_get_pets()).get("data", [])
    existing = next((pet["0x00"] for pet in pets if _pet_id(pet) == pet_id), None)
    if pet_id and existing is None:
        raise ValueError("Pet ID does not belong to this device")
    if not pet_id and len(pets) >= 10:
        raise ValueError("Sharp supports at most ten pets")
    fields = {key: data[key] for key in ("name", "species", "sex", "breed")}
    payload = pet_payload(fields, pet_id)
    if existing is not None:
        # The web application sends every field; keep those it does not show.
        pet = payload[0]["code"]["0x00"]
        pet.update(
            {
                key: existing[key]
                for key in ("0x10", "0x11", "0x12", "0x13")
                if key in existing
            }
        )
        age = existing.get("0x05")
        if age is not None and (data["species"] == "dog" or age in ("0x00", "0x02")):
            pet["0x05"] = age
    return await coordinator.async_cloud_write(
        lambda: coordinator.api.async_set_pet(payload)
    )


async def _async_delete_pet(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    pets = (await coordinator.api.async_get_pets()).get("data", [])
    if not any(_pet_id(pet) == data["pet_id"] for pet in pets):
        raise ValueError("Pet ID does not belong to this device")
    return await coordinator.async_cloud_write(
        lambda: coordinator.api.async_delete_pet(data["pet_id"])
    )


async def _async_set_notifications(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    supported = set(NOTIFICATIONS)
    if coordinator.spec.get("hasHumanSensor"):
        supported.add("human")
    if coordinator.spec.get("canSpeek"):
        supported.add("advertising")
    if set(data["preferences"]) - supported:
        raise ValueError("Notification is not supported by this device")
    return await coordinator.async_set_notifications(data["preferences"])


async def _async_set_electricity_tariff(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    current = first_record(await coordinator.api.async_get_tariff())
    payload = tariff_payload(data["hourly_prices"], current)
    return await coordinator.async_cloud_write(
        lambda: coordinator.api.async_set_tariff(payload)
    )


async def _async_record_care(
    coordinator: CocoroAirCoordinator, name: str, active: bool
) -> ServiceResponse:
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    payload = supplies_reset_payload(name, timestamp, active)
    return await coordinator.async_cloud_write(
        lambda: coordinator.api.async_set_supplies(payload)
    )


def _supply(coordinator: CocoroAirCoordinator, name: str) -> dict[str, Any]:
    supplies = (coordinator.data or {}).get("supplies", {})
    if name not in supplies:
        raise ValueError("Supply does not exist on this device")
    return supplies[name]


async def _async_maintain_supply(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    name, action = data["supply"], data["action"]
    supply = _supply(coordinator, name)
    if action == "replace" and name not in REPLACEABLE:
        raise ValueError("Replacement is not remotely available for this supply")
    commands = supplies_action_commands(name, action, coordinator.device.model_name)
    if commands:
        await coordinator.async_cloud_write(
            lambda: coordinator.api.async_control(commands)
        )
    if name == "ion_cartridge" and action == "replace":
        return {"completed": True}
    return await _async_record_care(coordinator, name, supply.get("active", False))


async def _async_set_prefilter(
    coordinator: CocoroAirCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    _supply(coordinator, data["supply"])
    return await _async_record_care(coordinator, data["supply"], data["active"])


async def _async_get_wash_course(
    coordinator: CocoroWashCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    course = await coordinator.api.async_get_course(data["course_id"])
    return {
        "course_id": course["0x01"],
        "name": course["0x02"],
        "description": course.get("0x04"),
        "downloadable": course["0x07"] == "0x01",
        "drying_options": [row["0x00"] == "0x01" for row in course["0x08"]],
    }


async def _async_send_wash_course(
    coordinator: CocoroWashCoordinator, data: Mapping[str, Any]
) -> ServiceResponse:
    result = await coordinator.api.async_send_course(
        data["course_id"], data["slot"], data["drying"]
    )
    await coordinator.async_request_refresh()
    return result


type _Handler[T: CocoroCoordinator] = Callable[
    [T, Mapping[str, Any]], Awaitable[ServiceResponse]
]

# Action name: appliance kind, handler, fields besides the device.
SERVICES: dict[str, tuple[type[CocoroCoordinator], _Handler[Any], dict]] = {
    "get_cloud_info": (CocoroAirCoordinator, _async_get_cloud_info, {}),
    "get_weather": (
        CocoroAirCoordinator,
        _async_get_weather,
        {vol.Optional("date"): cv.string},
    ),
    "get_history": (
        CocoroAirCoordinator,
        _async_get_history,
        {
            vol.Required("kind"): vol.In(["air", "cost_daily", "cost_monthly"]),
            vol.Required("from_time"): cv.string,
            vol.Required("to_time"): cv.string,
            vol.Optional("count", default=1000): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=1000)
            ),
            vol.Optional("offset", default=0): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=100000)
            ),
        },
    ),
    "set_pet": (
        CocoroAirCoordinator,
        _async_set_pet,
        {
            vol.Optional("pet_id"): cv.string,
            vol.Required("name"): cv.string,
            vol.Required("species"): vol.In(["dog", "cat"]),
            vol.Required("sex"): vol.In(["male", "female"]),
            vol.Optional("breed", default=""): cv.string,
        },
    ),
    "delete_pet": (
        CocoroAirCoordinator,
        _async_delete_pet,
        {vol.Required("pet_id"): cv.string},
    ),
    "set_notifications": (
        CocoroAirCoordinator,
        _async_set_notifications,
        {vol.Required("preferences"): dict},
    ),
    "set_electricity_tariff": (
        CocoroAirCoordinator,
        _async_set_electricity_tariff,
        {vol.Required("hourly_prices"): [vol.Coerce(float)]},
    ),
    "maintain_supply": (
        CocoroAirCoordinator,
        _async_maintain_supply,
        {
            vol.Required("supply"): vol.In(list(SUPPLY_TYPES)),
            vol.Required("action"): vol.In(["clean", "replace"]),
        },
    ),
    "set_prefilter": (
        CocoroAirCoordinator,
        _async_set_prefilter,
        {
            vol.Required("supply"): vol.In(PREFILTERS),
            vol.Required("active"): cv.boolean,
        },
    ),
    "get_wash_course": (
        CocoroWashCoordinator,
        _async_get_wash_course,
        {vol.Required("course_id"): COURSE_ID},
    ),
    "send_wash_course": (
        CocoroWashCoordinator,
        _async_send_wash_course,
        {
            vol.Required("course_id"): COURSE_ID,
            vol.Optional("slot", default=1): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=255)
            ),
            vol.Optional("drying", default=False): cv.boolean,
        },
    ),
}


@callback
def _async_get_coordinator[T: CocoroCoordinator](call: ServiceCall, kind: type[T]) -> T:
    """Find the appliance behind the Home Assistant device the action targets."""
    device = dr.async_get(call.hass).async_get(call.data[ATTR_DEVICE_ID])
    entry = device and call.hass.config_entries.async_get_entry(device.config_entry_id)
    if (
        device is None
        or entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="device_not_found"
        )
    coordinator = next(
        (
            entry.runtime_data.data.get(identifier)
            for domain, identifier in device.identifiers
            if domain == DOMAIN
        ),
        None,
    )
    if not isinstance(coordinator, kind):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="unsupported_appliance"
        )
    return coordinator


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's actions."""

    async def handle(call: ServiceCall) -> ServiceResponse:
        kind, handler, _ = SERVICES[call.service]
        coordinator = _async_get_coordinator(call, kind)
        with api_errors():
            return await handler(coordinator, call.data)

    for name, (_, _, fields) in SERVICES.items():
        hass.services.async_register(
            DOMAIN,
            name,
            handle,
            schema=vol.Schema({vol.Required(ATTR_DEVICE_ID): cv.string, **fields}),
            supports_response=(
                SupportsResponse.ONLY
                if name.startswith("get_")
                else SupportsResponse.OPTIONAL
            ),
        )
