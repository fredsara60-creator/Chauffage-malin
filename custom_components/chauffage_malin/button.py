"""Bouton : recalculer et envoyer les propositions maintenant."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChauffageMalinConfigEntry
from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChauffageMalinConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([SendProposals(entry)])


class SendProposals(ButtonEntity):
    _attr_has_entity_name = True
    _attr_name = "Propositions : envoyer maintenant"
    _attr_icon = "mdi:lightbulb-on-outline"

    def __init__(self, entry: ChauffageMalinConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_envoyer_propositions"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_press(self) -> None:
        c = self._entry.runtime_data.conseiller
        await c.async_rafraichir()
        await c.async_envoyer(seulement_nouvelles=False)
