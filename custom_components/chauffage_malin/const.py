"""Constantes de Chauffage Malin."""

DOMAIN = "chauffage_malin"
VERSION = "0.1.8.1"

CONF_CLIMATES = "climates"
CONF_BURNER = "burner_entity"
CONF_BOILER_SWITCH = "boiler_switch_entity"
CONF_OUTDOOR = "outdoor_entity"
CONF_LITRES_PER_HOUR = "litres_per_hour"
CONF_LEARNING_DAYS = "learning_days"
CONF_WATER = "water_entity"
CONF_ROOM_SPECS = "room_specs"
CONF_WEATHER = "weather_entity"
CONF_WEATHER_ON = "weather_anticipation"
CONF_WEATHER_HORIZON = "weather_horizon_h"
CONF_USAGE = "usage"
CONF_NOTIFY = "notify_service"
CONF_NOTIFY_HOUR = "notify_hour"

DEFAULT_CLIMATES = [
    "climate.salon",
    "climate.salle_a_manger",
    "climate.cuisine",
    "climate.chambre_fred_et_sara",
    "climate.chambre_esteban",
    "climate.chambre_melina",
]
DEFAULT_BURNER = "binary_sensor.bruleur_chaudiere"
DEFAULT_BOILER_SWITCH = "switch.commande_chaudiere"
DEFAULT_OUTDOOR = "sensor.gw1100a_outdoor_temperature"
DEFAULT_WATER = "sensor.capteur_eau_chaudiere"
DEFAULT_LITRES_PER_HOUR = 3.85
DEFAULT_LEARNING_DAYS = 10
DEFAULT_KNOB = -2.0
DEFAULT_WEATHER = "weather.forecast_maison"
DEFAULT_WEATHER_ON = True
DEFAULT_WEATHER_HORIZON = 12
WEATHER_REFRESH_S = 30 * 60
DEFAULT_NOTIFY = ""
DEFAULT_NOTIFY_HOUR = 18
PROPOSALS_REFRESH_S = 6 * 3600
PROPOSALS_DAYS = 7
MAX_NOTIFIED = 5
ACTION_OK = "CHAUFFAGE_MALIN_OK|"
ACTION_NO = "CHAUFFAGE_MALIN_NO|"
SERVICE_APPLY = "appliquer_proposition"
SERVICE_REFUSE = "refuser_proposition"
SERVICE_SEND = "envoyer_propositions"

TICK_SECONDS = 60
SAVE_DELAY_S = 600
STORAGE_VERSION = 1

SIGNAL_UPDATED = f"{DOMAIN}_updated"
