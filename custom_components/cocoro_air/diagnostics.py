"""Diagnostics: what the cloud reports, without anything identifying."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import CocoroConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, "title", "unique_id", "pets"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CocoroConfigEntry
) -> dict[str, Any]:
    """Describe the account's appliances and their latest state."""
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "appliances": [
            {
                "service": coordinator.device.service,
                "model": coordinator.device.model_name,
                "firmware": coordinator.device.firmware_version,
                "capabilities": coordinator.device.spec,
                "last_update_success": coordinator.last_update_success,
                "state": async_redact_data(coordinator.data or {}, TO_REDACT),
            }
            for coordinator in entry.runtime_data.data.values()
        ],
    }
