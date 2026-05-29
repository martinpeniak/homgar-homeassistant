"""Config flow for HomGar integration."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError

from .api import HomgarApi, HomgarApiException
from .const import (
    APP_CODE_OPTIONS,
    CONF_AREA_CODE,
    CONF_APP_CODE,
    CONF_EMAIL,
    CONF_PASSWORD,
    DEFAULT_APP_CODE,
    DEFAULT_AREA_CODE,
    DOMAIN,
    CONF_DURATION,
    DEFAULT_IRRIGATION_DURATION,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Optional(CONF_AREA_CODE, default=DEFAULT_AREA_CODE): str,
        vol.Optional(CONF_APP_CODE, default=DEFAULT_APP_CODE): vol.In(
            list(APP_CODE_OPTIONS)
        ),
    }
)


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Validate the user input allows us to connect."""
    api = HomgarApi(app_code=data.get(CONF_APP_CODE, DEFAULT_APP_CODE))
    
    try:
        await hass.async_add_executor_job(
            api.login, data[CONF_EMAIL], data[CONF_PASSWORD], data[CONF_AREA_CODE]
        )
    except HomgarApiException as err:
        if err.code in (1005, 2001, 2002):  # Invalid credentials/account/app partition
            raise InvalidAuth from err
        raise CannotConnect from err
    except Exception as err:
        raise CannotConnect from err

    # Try to get homes to verify the connection works
    try:
        homes = await hass.async_add_executor_job(api.get_homes)
        if not homes:
            raise NoHomes
    except Exception as err:
        raise CannotConnect from err

    return {"title": data[CONF_EMAIL]}


class HomgarConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for HomGar."""

    VERSION = 1
    _reauth_entry: config_entries.ConfigEntry | None = None

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Create the options flow."""
        return HomgarOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""
        if user_input is None:
            return self.async_show_form(
                step_id="user", data_schema=STEP_USER_DATA_SCHEMA
            )

        errors = {}

        try:
            info = await validate_input(self.hass, user_input)
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except NoHomes:
            errors["base"] = "no_homes"
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        else:
            await self.async_set_unique_id(user_input[CONF_EMAIL])
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=info["title"], data=user_input)

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        """Handle reauthentication."""
        entry_id = self.context.get("entry_id")
        if entry_id:
            self._reauth_entry = self.hass.config_entries.async_get_entry(entry_id)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm reauthentication details."""
        data_schema = STEP_USER_DATA_SCHEMA
        if self._reauth_entry is not None:
            entry_data = self._reauth_entry.data
            data_schema = vol.Schema(
                {
                    vol.Required(CONF_EMAIL, default=entry_data.get(CONF_EMAIL, "")): str,
                    vol.Required(CONF_PASSWORD): str,
                    vol.Optional(
                        CONF_AREA_CODE,
                        default=entry_data.get(CONF_AREA_CODE, DEFAULT_AREA_CODE),
                    ): str,
                    vol.Optional(
                        CONF_APP_CODE,
                        default=entry_data.get(CONF_APP_CODE, DEFAULT_APP_CODE),
                    ): vol.In(list(APP_CODE_OPTIONS)),
                }
            )

        if user_input is None:
            return self.async_show_form(
                step_id="reauth_confirm", data_schema=data_schema
            )

        errors = {}
        try:
            await validate_input(self.hass, user_input)
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except NoHomes:
            errors["base"] = "no_homes"
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        else:
            if self._reauth_entry is None:
                return self.async_abort(reason="unknown")
            data = {**self._reauth_entry.data, **user_input}
            self.hass.config_entries.async_update_entry(
                self._reauth_entry, data=data, title="HomGar"
            )
            await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
            return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm", data_schema=data_schema, errors=errors
        )


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""


class NoHomes(HomeAssistantError):
    """Error to indicate no homes were found."""


class HomgarOptionsFlow(config_entries.OptionsFlow):
    """HomGar config flow options handler."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_DURATION,
                        default=self.config_entry.options.get(
                            CONF_DURATION, DEFAULT_IRRIGATION_DURATION
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=7200)),
                }
            ),
        )
