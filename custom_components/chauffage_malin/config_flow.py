"""Configuration de Chauffage Malin depuis l'interface."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_BOILER_SWITCH,
    CONF_BURNER,
    CONF_CLIMATES,
    CONF_LEARNING_DAYS,
    CONF_LITRES_PER_HOUR,
    CONF_OUTDOOR,
    CONF_WATER,
    DEFAULT_BOILER_SWITCH,
    DEFAULT_BURNER,
    DEFAULT_CLIMATES,
    DEFAULT_LEARNING_DAYS,
    DEFAULT_LITRES_PER_HOUR,
    DEFAULT_OUTDOOR,
    DEFAULT_WATER,
    DOMAIN,
)


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_CLIMATES, default=defaults.get(CONF_CLIMATES, DEFAULT_CLIMATES)
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="climate", multiple=True)
            ),
            vol.Required(
                CONF_BURNER, default=defaults.get(CONF_BURNER, DEFAULT_BURNER)
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="binary_sensor")),
            vol.Required(
                CONF_BOILER_SWITCH,
                default=defaults.get(CONF_BOILER_SWITCH, DEFAULT_BOILER_SWITCH),
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="switch")),
            vol.Required(
                CONF_OUTDOOR, default=defaults.get(CONF_OUTDOOR, DEFAULT_OUTDOOR)
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            vol.Optional(
                CONF_WATER, default=defaults.get(CONF_WATER, DEFAULT_WATER)
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            vol.Required(
                CONF_LITRES_PER_HOUR,
                default=defaults.get(CONF_LITRES_PER_HOUR, DEFAULT_LITRES_PER_HOUR),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0.5, max=10, step=0.01, unit_of_measurement="L/h",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_LEARNING_DAYS,
                default=defaults.get(CONF_LEARNING_DAYS, DEFAULT_LEARNING_DAYS),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=3, max=60, step=1, mode=selector.NumberSelectorMode.BOX
                )
            ),
        }
    )


class ChauffageMalinConfigFlow(ConfigFlow, domain=DOMAIN):
    """Assistant d'ajout."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="Chauffage Malin", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ChauffageMalinOptionsFlow()


class ChauffageMalinOptionsFlow(OptionsFlow):
    """Modifier les entités suivies."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current))
