"""Coordinators: one for the account's appliance list, one per appliance."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.httpx_client import create_async_httpx_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .air import AirDevice
from .api import AuthenticationError, CocoroClient, CocoroError, Device
from .cloud import (
    JST,
    api_timestamp,
    decode_cost_records,
    decode_tariff,
    first_record,
    history_properties,
    notification_payload,
    parse_supplies,
    parse_weather,
)
from .const import (
    CLOUD_INTERVAL,
    DISCOVERY_INTERVAL,
    DOMAIN,
    STALE_AFTER_DISCOVERIES,
    STATE_INTERVAL,
    Service,
)
from .protocol import build_command, supported_modes
from .wash import (
    WashDevice,
    parse_dose,
    parse_report,
    parse_supplies as parse_wash_supplies,
)

_LOGGER = logging.getLogger(__name__)

FAILURES_BEFORE_UNAVAILABLE = 5

type CocoroConfigEntry = ConfigEntry[CocoroAccountCoordinator]


@contextmanager
def api_errors() -> Iterator[None]:
    """Report a failed action the way Home Assistant expects."""
    try:
        yield
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err
    except CocoroError as err:
        raise HomeAssistantError(str(err)) from err


class CocoroCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll one appliance on behalf of all its entities."""

    config_entry: CocoroConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: CocoroConfigEntry,
        api: AirDevice | WashDevice,
    ) -> None:
        self.api = api
        self.device = api.device
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"COCORO {self.device.service.upper()} {self.device.model_name}",
            update_interval=STATE_INTERVAL,
            always_update=False,
        )
        self._failures = 0

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self._async_fetch()
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except CocoroError as err:
            # The cloud fails a few percent of polls of every appliance (a 404
            # for a device it does list); only a run of failures is an outage.
            self._failures += 1
            if self.data is not None and self._failures < FAILURES_BEFORE_UNAVAILABLE:
                _LOGGER.debug("Keeping the last state of %s: %s", self.name, err)
                return self.data
            raise UpdateFailed(str(err)) from err
        self._failures = 0
        return data

    async def _async_fetch(self) -> dict[str, Any]:
        return await self.api.async_update()


class CocoroWashCoordinator(CocoroCoordinator):
    """A washer: its state, plus detergents and the last wash report."""

    api: WashDevice

    def __init__(
        self, hass: HomeAssistant, entry: CocoroConfigEntry, api: WashDevice
    ) -> None:
        super().__init__(hass, entry, api)
        self._supplies: dict[str, dict[str, Any]] = {}
        self._report: dict[str, Any] = parse_report({})
        self._cloud_due = 0.0
        self._running: bool | None = None

    async def _async_fetch(self) -> dict[str, Any]:
        state = await self.api.async_update()
        # A wash that just ended has a new report, and settings may have changed.
        ended = self._running is True and state["running"] is False
        self._running = state["running"]
        if ended or time.monotonic() >= self._cloud_due:
            await self._async_fetch_cloud()
            self._cloud_due = time.monotonic() + CLOUD_INTERVAL.total_seconds()
        return {
            **state,
            "detergent_dose": parse_dose(
                state["detergent_dose"], self._supplies.get("auto_detergent")
            ),
            "softener_dose": parse_dose(
                state["softener_dose"], self._supplies.get("auto_softener")
            ),
            **{
                name: self._supplies.get(name, {}).get("0x04")
                for name in (
                    "auto_detergent",
                    "auto_softener",
                    "detergent",
                    "delicate_detergent",
                )
            },
            **self._report,
        }

    async def _async_fetch_cloud(self) -> None:
        """Cloud extras may fail without making the washer unavailable."""
        try:
            self._supplies = parse_wash_supplies(
                first_record(await self.api.async_get_supplies())
            )
            self._report = parse_report(first_record(await self.api.async_get_report()))
        except AuthenticationError:
            raise
        except CocoroError as err:
            _LOGGER.debug("Unable to refresh cloud data of %s: %s", self.name, err)


class CocoroAirCoordinator(CocoroCoordinator):
    """An air cleaner: its state, plus slower-moving cloud information."""

    api: AirDevice

    def __init__(
        self, hass: HomeAssistant, entry: CocoroConfigEntry, api: AirDevice
    ) -> None:
        super().__init__(hass, entry, api)
        self.spec = {**self.device.spec, "model_name": self.device.model_name}
        # Commands are built from the latest state, so they must not interleave
        # with a refresh or with each other.
        self._lock = asyncio.Lock()
        self._cloud: dict[str, Any] = {}
        self._cloud_due = 0.0

    @property
    def modes(self) -> list[str]:
        """Operating presets the appliance accepts right now."""
        return supported_modes(self.spec, (self.data or {}).get("pets"), self.data)

    async def _async_fetch(self) -> dict[str, Any]:
        async with self._lock:
            state = await self.api.async_update()
            if time.monotonic() >= self._cloud_due:
                self._cloud = await self._async_fetch_cloud()
                self._cloud_due = time.monotonic() + CLOUD_INTERVAL.total_seconds()
        prices = decode_tariff(first_record(self._cloud.get("tariff")))
        return {
            **state,
            **self._cloud,
            "electricity_rate": prices[datetime.now(JST).hour] if prices else None,
            "supplies": parse_supplies(
                first_record(self._cloud.get("supplies_raw")),
                {**state, **state["properties"]},
                self.spec,
            ),
        }

    async def _async_fetch_cloud(self) -> dict[str, Any]:
        cloud: dict[str, Any] = {
            "supplies_raw": await self._async_optional(
                "supplies", self.api.async_get_supplies()
            ),
            "pets": (
                await self._async_optional("pets", self.api.async_get_pets()) or {}
            ).get("data", []),
            "notifications": await self._async_optional(
                "notifications", self.api.async_get_notifications()
            ),
            "tariff": await self._async_optional("tariff", self.api.async_get_tariff()),
        }
        if self.device.zip_code and (
            weather := await self._async_optional(
                "weather", self.api.async_get_weather()
            )
        ):
            cloud.update(parse_weather(weather, datetime.now(JST).hour))
        cloud.update(
            await self._async_optional("electricity costs", self._async_fetch_costs())
            or {"cost_today": None, "cost_month": None}
        )
        return cloud

    async def _async_optional[T](self, what: str, request: Awaitable[T]) -> T | None:
        """Cloud extras may fail without making the appliance unavailable."""
        try:
            return await request
        except AuthenticationError:
            raise
        except CocoroError as err:
            _LOGGER.debug("Unable to refresh %s of %s: %s", what, self.name, err)
            return None

    async def _async_fetch_costs(self) -> dict[str, float | None]:
        now = datetime.now(JST).replace(minute=0, second=0, microsecond=0)
        today = api_timestamp(now, wall_clock=True)
        daily = decode_cost_records(
            await self.api.async_get_history(
                history_properties("cost_daily"), today, today
            )
        )
        monthly = decode_cost_records(
            await self.api.async_get_history(
                history_properties("cost_monthly"),
                api_timestamp(now - timedelta(days=365), wall_clock=True),
                today,
            )
        )

        def cost(records: list[dict], period: str) -> float | None:
            return next(
                (row["cost"] for row in records if row["time"].startswith(period)),
                None,
            )

        return {
            "cost_today": cost(daily, now.strftime("%Y-%m-%d")),
            "cost_month": cost(monthly, now.strftime("%Y-%m")),
        }

    async def async_refresh_cloud(self) -> None:
        """Read the cloud information again without waiting for its interval."""
        self._cloud_due = 0.0
        await self.async_refresh()

    async def async_control(self, action: str, value: Any) -> None:
        """Change power, preset, humidification or the cloud service."""
        with api_errors():
            if action == "mode" and value not in self.modes:
                raise ValueError(f"Unsupported mode: {value}")
            async with self._lock:
                await self.api.async_control(
                    build_command(action, value, self.data or {}, self.spec)
                )
        await self.async_request_refresh()

    async def async_cloud_write[T](self, write: Callable[[], Awaitable[T]]) -> T:
        """Run a cloud change, then reread the information it affects."""
        with api_errors():
            async with self._lock:
                result = await write()
        self._cloud_due = 0.0
        await self.async_request_refresh()
        return result

    async def async_set_notifications(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Change some notification preferences, preserving the others."""

        async def write() -> dict[str, Any]:
            current = await self.api.async_get_notifications()
            payload = notification_payload(self.device.device_id, current, patch)
            return await self.api.async_set_notifications(payload["data"])

        return await self.async_cloud_write(write)


class CocoroAccountCoordinator(
    DataUpdateCoordinator[dict[str, CocoroAirCoordinator | CocoroWashCoordinator]]
):
    """Keep Home Assistant's appliances in step with the COCORO account.

    The data maps Sharp device IDs to appliance coordinators. Appliances
    registered after setup appear on the next discovery; those removed from
    the account are deleted once several consecutive listings omit them.
    """

    config_entry: CocoroConfigEntry

    def __init__(self, hass: HomeAssistant, entry: CocoroConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="COCORO account",
            update_interval=DISCOVERY_INTERVAL,
        )
        self.clients = {
            service: CocoroClient(
                create_async_httpx_client(hass),
                entry.data[CONF_EMAIL],
                entry.data[CONF_PASSWORD],
                service,
            )
            for service in Service
        }
        # Sessions live on Home Assistant's own HTTP clients, which it closes.
        self._missed: dict[str, int] = {}

    async def _async_update_data(
        self,
    ) -> dict[str, CocoroAirCoordinator | CocoroWashCoordinator]:
        try:
            devices = [
                device
                for client in self.clients.values()
                for device in await client.async_get_devices()
            ]
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except CocoroError as err:
            raise UpdateFailed(str(err)) from err
        appliances = dict(self.data or {})
        added = [
            self._create(device)
            for device in devices
            if device.device_id not in appliances
        ]
        # An appliance that is offline still gets its (unavailable) entities.
        await asyncio.gather(*(coordinator.async_refresh() for coordinator in added))
        appliances.update(
            (coordinator.device.device_id, coordinator) for coordinator in added
        )
        await self._async_remove_stale(
            appliances, {device.device_id for device in devices}
        )
        return appliances

    def _create(self, device: Device) -> CocoroAirCoordinator | CocoroWashCoordinator:
        client = self.clients[device.service]
        if device.service is Service.AIR:
            return CocoroAirCoordinator(
                self.hass, self.config_entry, AirDevice(client, device)
            )
        return CocoroWashCoordinator(
            self.hass, self.config_entry, WashDevice(client, device)
        )

    async def _async_remove_stale(
        self,
        appliances: dict[str, CocoroAirCoordinator | CocoroWashCoordinator],
        listed: set[str],
    ) -> None:
        registry = dr.async_get(self.hass)
        for entry in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            device_id = next(
                identifier
                for domain, identifier in entry.identifiers
                if domain == DOMAIN
            )
            if device_id in listed:
                self._missed.pop(device_id, None)
                continue
            self._missed[device_id] = self._missed.get(device_id, 0) + 1
            if self._missed[device_id] < STALE_AFTER_DISCOVERIES:
                continue
            del self._missed[device_id]
            if coordinator := appliances.pop(device_id, None):
                await coordinator.async_shutdown()
            registry.async_remove_device(entry.id)
