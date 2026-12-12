"""Tests de Chauffage Malin dans un Home Assistant de test."""

from pathlib import Path

import custom_components

pytest_plugins = ["pytest_homeassistant_custom_component"]

# Le paquet custom_components du greffon de test est importé en premier :
# on y ajoute le dossier du dépôt pour que l'intégration soit trouvée.
_REPO = str(Path(__file__).resolve().parents[1] / "custom_components")
if _REPO not in custom_components.__path__:
    custom_components.__path__.insert(0, _REPO)
