from datetime import timedelta
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

DOMAIN = "chauffage_malin"


async def test_setup_and_proposals(recorder_mock, enable_custom_integrations, hass: HomeAssistant):
    # thermostats et entités de preset
    for obj in ("salon", "salle_a_manger"):
        hass.states.async_set(
            f"climate.{obj}", "heat",
            {"friendly_name": obj.title(), "current_temperature": 18.0, "temperature": 18.0,
             "valve_open_percent": 0, "preset_mode": "comfort",
             "preset_temperatures": {"comfort_temp": 18.0 if obj == "salon" else 19.0, "eco_temp": 15.5}},
        )
    hass.states.async_set("number.salon_preset_comfort_temp", "18.0")
    hass.states.async_set("number.salon_preset_eco_temp", "15.5")
    hass.states.async_set("number.central_configuration_preset_comfort_temp", "19.0")
    hass.states.async_set("number.central_configuration_preset_eco_temp", "16.0")
    hass.states.async_set("binary_sensor.bruleur_chaudiere", "off")
    hass.states.async_set("switch.commande_chaudiere", "on")
    hass.states.async_set("sensor.gw1100a_outdoor_temperature", "8")
    entry = MockConfigEntry(domain=DOMAIN, data={
        "climates": ["climate.salon", "climate.salle_a_manger"],
        "burner_entity": "binary_sensor.bruleur_chaudiere",
        "boiler_switch_entity": "switch.commande_chaudiere",
        "outdoor_entity": "sensor.gw1100a_outdoor_temperature",
        "litres_per_hour": 3.85, "learning_days": 10, "weather_anticipation": False,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    m = entry.runtime_data
    # Forcer un dépassement appris au salon
    m.rooms["climate.salon"].stats.overshoot_over_target = 3.0
    m.rooms["climate.salon"].stats.overshoot_samples = 9
    resp = await hass.services.async_call(DOMAIN, "envoyer_propositions", {}, blocking=True, return_response=True)
    print("RESP", resp)
    st = hass.states.get("sensor.chauffage_malin_propositions_d_economies")
    print("STATE", st.state if st else None)
    props = m.conseiller.propositions
    for p in props:
        print(p.id, p.titre, p.gain_l_semaine, p.entite, p.valeur)
    print("ATTR", {k: v for k, v in (st.attributes if st else {}).items() if k != "propositions"})
    # appliquer la première applicable
    app = [p for p in props if p.applicable]
    if app:
        r = await hass.services.async_call(DOMAIN, "appliquer_proposition", {"id": app[0].id}, blocking=True, return_response=True)
        print("APPLY", r)
    # bouton
    btn = hass.states.get("button.chauffage_malin_propositions_envoyer_maintenant")
    print("BTN", btn.state if btn else None)
    # notification action mobile
    hass.bus.async_fire("mobile_app_notification_action", {"action": "CHAUFFAGE_MALIN_NO|inexistant"})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
