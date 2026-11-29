"""Chauffage Malin : apprentissage du comportement thermique de la maison.

Version 0.1 : mode observation uniquement (aucune commande envoyée).
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .manager import ChauffageMalinManager

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.NUMBER]

type ChauffageMalinConfigEntry = ConfigEntry[ChauffageMalinManager]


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
