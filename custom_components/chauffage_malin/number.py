"""Molette ☀️ de la chaudière : saisie manuelle, pour classer les mesures."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChauffageMalinConfigEntry
from .const import DEFAULT_KNOB, DOMAIN
from .manager import ChauffageMalinManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChauffageMalinConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([BoilerKnob(entry.runtime_data, entry.entry_id)])


class BoilerKnob(RestoreNumber):
    """Position de la molette de correction jour de la chaudière (−8 à +8).

    Home Assistant ne peut pas la lire : Fred la recopie ici quand il la change.
    Elle ne commande rien ; elle sert à classer ce que l'appli apprend.
    """

    _attr_has_entity_name = True
    _attr_name = "Molette chaudière (☀️)"
    _attr_icon = "mdi:knob"
    _attr_native_min_value = -8
    _attr_native_max_value = 8
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX
    _attr_should_poll = False

    def __init__(self, manager: ChauffageMalinManager, entry_id: str) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry_id}_molette_chaudiere"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._manager.knob = last.native_value
        elif self._manager.knob is None:
            self._manager.knob = DEFAULT_KNOB

    @property
    def native_value(self) -> float | None:
        return self._manager.knob

    async def async_set_native_value(self, value: float) -> None:
        self._manager.set_knob(value)
        self.async_write_ha_state()
