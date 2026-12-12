"""Chauffage Malin : apprentissage du comportement thermique de la maison.

Observation, simulation de la règle d'anticipation et, depuis la v0.1.8,
propositions d'économies. Rien n'est piloté sans l'accord de l'utilisateur :
la seule action possible est de régler une consigne de preset quand une
proposition est acceptée.
"""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
import homeassistant.helpers.config_validation as cv

from .const import DOMAIN, SERVICE_APPLY, SERVICE_REFUSE, SERVICE_SEND
from .manager import ChauffageMalinManager

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.NUMBER, Platform.BUTTON]

type ChauffageMalinConfigEntry = ConfigEntry[ChauffageMalinManager]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ID_SCHEMA = vol.Schema({vol.Required("id"): cv.string})
SEND_SCHEMA = vol.Schema({vol.Optional("seulement_nouvelles", default=False): cv.boolean})


def _manager(hass: HomeAssistant) -> ChauffageMalinManager:
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        return entry.runtime_data
    raise ServiceValidationError("Chauffage Malin n'est pas chargé.")


async def async_setup(hass: HomeAssistant, _config: dict) -> bool:
    """Services : appliquer / refuser une proposition, envoyer les propositions."""

    async def apply(call: ServiceCall) -> ServiceResponse:
        msg = await _manager(hass).conseiller.async_appliquer(call.data["id"])
        return {"resultat": msg}

    async def refuse(call: ServiceCall) -> ServiceResponse:
        msg = await _manager(hass).conseiller.async_refuser(call.data["id"])
        return {"resultat": msg}

    async def send(call: ServiceCall) -> ServiceResponse:
        c = _manager(hass).conseiller
        await c.async_rafraichir()
        n = await c.async_envoyer(seulement_nouvelles=call.data["seulement_nouvelles"])
        return {"envoyees": n, "propositions": len(c.propositions)}

    hass.services.async_register(
        DOMAIN, SERVICE_APPLY, apply, ID_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REFUSE, refuse, ID_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SEND, send, SEND_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ChauffageMalinConfigEntry) -> bool:
    """Démarre l'observation."""
    manager = ChauffageMalinManager(hass, entry.entry_id, {**entry.data, **entry.options})
    await manager.async_start()
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ChauffageMalinConfigEntry) -> bool:
    """Arrête proprement et sauvegarde ce qui a été appris."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: ChauffageMalinConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
