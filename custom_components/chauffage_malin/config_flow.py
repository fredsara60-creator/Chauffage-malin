"""Configuration de Chauffage Malin depuis l'interface."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .rooms import DEFAULT_ROOMS, RoomSpec
from .usage import DEFAULT_USAGE, validate as validate_usage
from .const import (
    CONF_BOILER_SWITCH,
    CONF_BURNER,
    CONF_CLIMATES,
    CONF_LEARNING_DAYS,
    CONF_LITRES_PER_HOUR,
    CONF_OUTDOOR,
    CONF_ROOM_SPECS,
    CONF_WATER,
    CONF_WEATHER,
    CONF_WEATHER_HORIZON,
    CONF_WEATHER_ON,
    CONF_NOTIFY,
    CONF_NOTIFY_HOUR,
    CONF_USAGE,
    DEFAULT_NOTIFY,
    DEFAULT_NOTIFY_HOUR,
    DEFAULT_BOILER_SWITCH,
    DEFAULT_BURNER,
    DEFAULT_CLIMATES,
    DEFAULT_LEARNING_DAYS,
    DEFAULT_LITRES_PER_HOUR,
    DEFAULT_OUTDOOR,
    DEFAULT_WATER,
    DEFAULT_WEATHER,
    DEFAULT_WEATHER_HORIZON,
    DEFAULT_WEATHER_ON,
    DOMAIN,
)


def _schema(defaults: dict[str, Any], with_rooms: bool = False) -> vol.Schema:
    fields: dict[Any, Any] = (
        {
            vol.Optional(
                CONF_USAGE, default=defaults.get(CONF_USAGE) or DEFAULT_USAGE
            ): selector.ObjectSelector(),
            vol.Optional(
                CONF_NOTIFY, default=defaults.get(CONF_NOTIFY, DEFAULT_NOTIFY)
            ): selector.TextSelector(),
            vol.Optional(
                CONF_NOTIFY_HOUR, default=defaults.get(CONF_NOTIFY_HOUR, DEFAULT_NOTIFY_HOUR)
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=6, max=22, step=1, unit_of_measurement="h",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_ROOM_SPECS, default=defaults.get(CONF_ROOM_SPECS) or DEFAULT_ROOMS
            ): selector.ObjectSelector(),
        }
        if with_rooms
        else {}
    )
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
            vol.Optional(
                CONF_WEATHER_ON, default=defaults.get(CONF_WEATHER_ON, DEFAULT_WEATHER_ON)
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_WEATHER, default=defaults.get(CONF_WEATHER, DEFAULT_WEATHER)
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="weather")),
            vol.Optional(
                CONF_WEATHER_HORIZON,
                default=defaults.get(CONF_WEATHER_HORIZON, DEFAULT_WEATHER_HORIZON),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=3, max=48, step=1, unit_of_measurement="h",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            **fields,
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
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                for data in (user_input.get(CONF_ROOM_SPECS) or {}).values():
                    RoomSpec.from_dict(data)
            except (TypeError, ValueError, KeyError, AttributeError):
                errors[CONF_ROOM_SPECS] = "fiche_invalide"
            try:
                validate_usage(user_input.get(CONF_USAGE))
            except (TypeError, ValueError, IndexError, AttributeError):
                errors[CONF_USAGE] = "habitudes_invalides"
            if not errors:
                return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            current = {**current, **user_input}
        return self.async_show_form(
            step_id="init", data_schema=_schema(current, with_rooms=True), errors=errors
        )
