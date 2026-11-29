"""Signing in, and replacing the password later."""

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cocoro_air.api import AuthenticationError, CocoroError
from custom_components.cocoro_air.const import DOMAIN

from .conftest import EMAIL, FakeCloud

USER_INPUT = {CONF_EMAIL: f" {EMAIL.upper()} ", CONF_PASSWORD: "secret"}


async def test_user_flow(hass: HomeAssistant, cloud: FakeCloud) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == EMAIL.upper()
    assert result["data"] == {CONF_EMAIL: EMAIL.upper(), CONF_PASSWORD: "secret"}
    assert result["result"].unique_id == EMAIL
    assert cloud.logins == 2  # AIR and WASH


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (AuthenticationError("rejected"), "invalid_auth"),
        (CocoroError("unreachable"), "cannot_connect"),
    ],
)
async def test_user_flow_recovers_from_errors(
    hass: HomeAssistant, cloud: FakeCloud, error: Exception, reason: str
) -> None:
    cloud.login_error = error
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": reason}

    cloud.login_error = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_account_can_only_be_added_once(
    hass: HomeAssistant, cloud: FakeCloud, entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("flow", ["reauth", "reconfigure"])
async def test_password_can_be_replaced(
    hass: HomeAssistant, cloud: FakeCloud, loaded_entry: MockConfigEntry, flow: str
) -> None:
    start = getattr(loaded_entry, f"start_{flow}_flow")
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["email"] == EMAIL

    cloud.login_error = AuthenticationError("rejected")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    cloud.login_error = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == f"{flow}_successful"
    assert loaded_entry.data == {CONF_EMAIL: EMAIL, CONF_PASSWORD: "new"}
