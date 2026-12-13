"""Diagnostics must describe the appliances without identifying the account."""

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cocoro_air.diagnostics import async_get_config_entry_diagnostics

from .conftest import AIR_1, EMAIL, WASH_1


async def test_diagnostics(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    diagnostics = await async_get_config_entry_diagnostics(hass, loaded_entry)

    assert {appliance["model"] for appliance in diagnostics["appliances"]} == {
        "KISX70",
        "ES-12X1",
    }
    washer = next(
        appliance
        for appliance in diagnostics["appliances"]
        if appliance["model"] == "ES-12X1"
    )
    assert washer["properties"]["0XF9"] == "0x0A0164010A640000"
    dumped = json.dumps(diagnostics, default=str)
    for secret in (EMAIL, "secret", AIR_1, WASH_1, "1000001"):
        assert secret not in dumped
