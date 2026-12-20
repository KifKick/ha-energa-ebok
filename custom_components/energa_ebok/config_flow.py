"""Config flow for the Energa Obrót eBOK integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from . import create_client
from .api import BASE_URL, EnergaAuthError, EnergaError
from .const import (
    CONF_CALENDAR,
    CONF_SHOW_PAID,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MAX_UPDATE_INTERVAL,
    MIN_UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
PASSWORD_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR})


class EnergaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Energa Obrót eBOK."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EnergaOptionsFlow:
        """Create the options flow."""
        return EnergaOptionsFlow()

    async def _validate(
        self, username: str, password: str
    ) -> tuple[dict[str, str], str | None]:
        """Sign in and list the accounts; return (errors, Keycloak user id)."""
        client = create_client(self.hass, username, password)
        try:
            accounts = await client.get_accounts()
        except EnergaAuthError as err:
            _LOGGER.debug("Login rejected: %s", err)
            return {"base": "invalid_auth"}, None
        except EnergaError as err:
            _LOGGER.debug("Cannot connect: %s", err)
            return {"base": "cannot_connect"}, None
        except Exception:
            _LOGGER.exception("Unexpected error")
            return {"base": "unknown"}, None
        if not accounts:
            return {"base": "no_accounts"}, None
        return {}, client.user_id

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the ENERGA24 login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            errors, user_id = await self._validate(username, user_input[CONF_PASSWORD])
            if user_id:
                await self.async_set_unique_id(user_id)
                data = {CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]}
                self._abort_if_unique_id_configured(updates=data)
                return self.async_create_entry(title=username, data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
            description_placeholders={"portal_url": BASE_URL},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The stored password stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password."""
        return await self._update_password("reauth_confirm", self._get_reauth_entry(), user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the password after changing it in the portal."""
        return await self._update_password(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _update_password(
        self, step_id: str, entry: ConfigEntry, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        username = entry.data[CONF_USERNAME]
        if user_input is not None:
            errors, user_id = await self._validate(username, user_input[CONF_PASSWORD])
            if user_id:
                await self.async_set_unique_id(user_id)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )

        return self.async_show_form(
            step_id=step_id,
            data_schema=PASSWORD_SCHEMA,
            description_placeholders={"username": username},
            errors=errors,
        )


class EnergaOptionsFlow(OptionsFlowWithReload):
    """Update interval and calendar; the entry reloads after saving."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            user_input[CONF_UPDATE_INTERVAL] = int(user_input[CONF_UPDATE_INTERVAL])
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_UPDATE_INTERVAL,
                    default=options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_UPDATE_INTERVAL,
                        max=MAX_UPDATE_INTERVAL,
                        step=15,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(CONF_CALENDAR, default=options.get(CONF_CALENDAR, True)): bool,
                vol.Required(CONF_SHOW_PAID, default=options.get(CONF_SHOW_PAID, False)): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
