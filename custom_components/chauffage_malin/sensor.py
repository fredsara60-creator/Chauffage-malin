"""Capteurs de Chauffage Malin."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfPower, UnitOfTemperature, UnitOfTime, UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ChauffageMalinConfigEntry
from .const import DOMAIN, SIGNAL_UPDATED, VERSION
from .learner import RoomLearner
from .manager import ChauffageMalinManager
from .simulation import RESIDUAL_MIN_WATER

UNIT_RATE = "°C/h"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChauffageMalinConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    manager = entry.runtime_data
    main_device = DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Chauffage Malin",
        manufacturer="Fred & Claude",
        model="Apprentissage thermique et propositions",
        sw_version=VERSION,
        entry_type=DeviceEntryType.SERVICE,
    )
    entities: list[SensorEntity] = [
        GlobalSensor(manager, entry.entry_id, main_device, desc) for desc in GLOBAL_SENSORS
    ]
    for climate_id in manager.rooms:
        state = hass.states.get(climate_id)
        room_name = (
            state.attributes.get("friendly_name") if state is not None else None
        ) or climate_id.split(".", 1)[1].replace("_", " ").title()
        room_device = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{climate_id}")},
            name=f"Chauffage Malin · {room_name}",
            manufacturer="Fred & Claude",
            model="Pièce observée",
            sw_version=VERSION,
            entry_type=DeviceEntryType.SERVICE,
        )
        entities.extend(
            RoomSensor(manager, entry.entry_id, climate_id, room_device, desc)
            for desc in ROOM_SENSORS
        )
    async_add_entities(entities)


# -- descriptions -----------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class RoomDesc:
    key: str
    name: str
    icon: str
    unit: str | None
    value: Callable[[RoomLearner, ChauffageMalinManager, str], Any]
    attrs: Callable[[RoomLearner, ChauffageMalinManager, str], dict[str, Any]]
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT
    precision: int | None = 2


def _calc(m: ChauffageMalinManager, cid: str, key: str) -> Any:
    calc = m.room_calc(cid)
    return calc.get(key) if calc else None


def _fiche_attrs(r: RoomLearner, m: ChauffageMalinManager, c: str) -> dict[str, Any]:
    calc = m.room_calc(c)
    if not calc:
        return {}
    out = calc["spec"].to_dict()
    out["volets_fermes_maintenant"] = calc["volets_fermes"]
    out["eau_radiateur_utilisee_c"] = calc["eau_radiateur"]
    out["note"] = (
        "Estimations de bureau (parois, EN 442) : à corriger dans les options "
        "de l'intégration avec la fiche constructeur."
    )
    return out


ROOM_SENSORS: tuple[RoomDesc, ...] = (
    RoomDesc(
        key="vitesse_chauffe",
        name="Vitesse de chauffe",
        icon="mdi:thermometer-chevron-up",
        unit=UNIT_RATE,
        value=lambda r, m, c: r.stats.heat_rate,
        attrs=lambda r, m, c: {
            "minutes_pour_1_degre": r.minutes_per_degree,
            "ouverture_moyenne_vanne": r.stats.avg_open_heating,
            "echantillons": r.stats.heat_samples,
            "minutes_par_degre_montee_confort": r.stats.reach_min_per_deg,
            "montees_confort_mesurees": r.stats.reach_samples,
            "conditions_actuelles": m.current_key,
            "par_conditions": r.bins_summary(),
        },
    ),
    RoomDesc(
        key="inertie",
        name="Inertie après fermeture",
        icon="mdi:radiator",
        unit=UnitOfTemperature.CELSIUS,
        value=lambda r, m, c: r.stats.overshoot,
        attrs=lambda r, m, c: {
            "delai_jusqu_au_pic_min": r.stats.time_to_peak_min,
            "pic_au_dessus_consigne": r.stats.overshoot_over_target,
            "echantillons": r.stats.overshoot_samples,
            "mesures_anormales": r.stats.anomalies,
            "derniere_mesure_anormale": (
                dt_util.as_local(dt_util.utc_from_timestamp(r.stats.last_anomaly)).isoformat()
                if r.stats.last_anomaly
                else None
            ),
        },
    ),
    RoomDesc(
        key="deperdition",
        name="Déperdition (10 °C d'écart)",
        icon="mdi:home-thermometer-outline",
        unit=UNIT_RATE,
        value=lambda r, m, c: r.loss_per_hour(10.0),
        attrs=lambda r, m, c: {"coefficient_k": r.stats.loss_k, "echantillons": r.stats.loss_samples},
    ),
    RoomDesc(
        key="fiche_piece",
        name="Fiche pièce (volume)",
        icon="mdi:floor-plan",
        unit="m³",
        state_class=None,
        precision=1,
        value=lambda r, m, c: round(m.spec(c).volume_m3, 1) if m.spec(c) else None,
        attrs=_fiche_attrs,
    ),
    RoomDesc(
        key="pertes_modele",
        name="Pertes calculées",
        icon="mdi:home-export-outline",
        unit="W/°C",
        precision=1,
        value=lambda r, m, c: _calc(m, c, "pertes"),
        attrs=lambda r, m, c: {
            "repartition_pct": (
                m.spec(c).pertes_repartition((m.room_calc(c) or {}).get("volets_fermes", False))
                if m.spec(c)
                else None
            ),
            "pertes_apprises_k_par_h": r.stats.loss_k,
        },
    ),
    RoomDesc(
        key="besoin_chauffage",
        name="Besoin de chauffage",
        icon="mdi:fire-circle",
        unit=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        precision=0,
        value=lambda r, m, c: _calc(m, c, "besoin_w"),
        attrs=lambda r, m, c: {"note": "pertes × (consigne − extérieur), volets pris en compte"},
    ),
    RoomDesc(
        key="puissance_radiateur",
        name="Puissance du radiateur",
        icon="mdi:radiator",
        unit=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        precision=0,
        value=lambda r, m, c: _calc(m, c, "puissance_w"),
        attrs=lambda r, m, c: {
            "eau_moyenne_utilisee_c": m.radiator_water(),
            "note": "Puissance possible vanne grande ouverte, pas la chaleur donnée en ce moment.",
        },
    ),
    RoomDesc(
        key="surdimensionnement",
        name="Radiateur / besoin à −5 °C",
        icon="mdi:scale-balance",
        unit="×",
        precision=1,
        value=lambda r, m, c: _calc(m, c, "surdimensionnement"),
        attrs=lambda r, m, c: {"lecture": "< 1 : insuffisant par grand froid ; 1 à 1,5 : juste ; > 2 : surdimensionné"},
    ),
    RoomDesc(
        key="ouverture_utile_max",
        name="Ouverture de vanne utile maximale",
        icon="mdi:valve",
        unit=PERCENTAGE,
        precision=0,
        value=lambda r, m, c: _calc(m, c, "ouverture_utile_max"),
        attrs=lambda r, m, c: {
            "note": "Indicatif (observation seule) : au-delà, la vanne apporte plus que le besoin à −5 °C ; "
            "sert au futur mode actif."
        },
    ),
    RoomDesc(
        key="capacite_thermique",
        name="Capacité thermique effective",
        icon="mdi:weight",
        unit="kWh/K",
        precision=2,
        value=lambda r, m, c: (
            m.spec(c).capacite_thermique_kwh_k(r.stats.loss_k) if m.spec(c) else None
        ),
        attrs=lambda r, m, c: {
            "methode": "pertes calculées ÷ coefficient de refroidissement mesuré",
            "masse_radiateurs_kwh_par_degre": (
                round(m.spec(c).masse_radiateurs_wh_k / 1000, 3) if m.spec(c) else None
            ),
            "echantillons_refroidissement": r.stats.loss_samples,
        },
    ),
    RoomDesc(
        key="prochain_confort",
        name="Prochain confort",
        icon="mdi:calendar-clock",
        unit=None,
        device_class=SensorDeviceClass.TIMESTAMP,
        state_class=None,
        precision=None,
        value=lambda r, m, c: (m.room_plan.get(c) or {}).get("next_comfort"),
        attrs=lambda r, m, c: {
            "consigne_confort": (m.room_plan.get(c) or {}).get("comfort_temp"),
            "prechauffage_estime_min": (m.room_plan.get(c) or {}).get("preheat_min"),
            "demarrage_ideal": (
                (m.room_plan.get(c) or {}).get("ideal_start").isoformat()
                if (m.room_plan.get(c) or {}).get("ideal_start")
                else None
            ),
            "conditions_actuelles": m.current_key,
            "note": "Estimation seulement (mode observation) : rien n'est piloté.",
        },
    ),
)


@dataclass(frozen=True, kw_only=True)
class GlobalDesc:
    key: str
    name: str
    icon: str
    unit: str | None
    value: Callable[[ChauffageMalinManager], Any]
    attrs: Callable[[ChauffageMalinManager], dict[str, Any]] | None = None
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = None


def _history(m: ChauffageMalinManager) -> list[dict[str, Any]]:
    if m.boiler is None:
        return []
    out = []
    for d in m.boiler.history[-10:]:
        out.append(
            {
                "date": d.get("date"),
                "demarrages": d.get("starts"),
                "bruleur_min": round((d.get("run_s") or 0) / 60),
                "fioul_l": round((d.get("run_s") or 0) / 3600 * m.litres_per_hour, 1),
                "chaudiere_coupee_min": round((d.get("boiler_off_s") or 0) / 60),
                "ext_moy": d.get("avg_outdoor"),
            }
        )
    return out


def _water_attrs(m: ChauffageMalinManager) -> dict[str, Any]:
    w = m.water_learner
    return {
        "sonde": m.water,
        "eau_actuelle": m.water_now(),
        "eau_max_aujourd_hui": w.today_max,
        "eau_min_au_demarrage_aujourd_hui": w.today_min_start,
        "eau_au_demarrage": w.stats.start_temp,
        "eau_a_l_arret": w.stats.stop_temp,
        "pic_eau": w.stats.peak_temp,
        "ecart_aquastat": w.stats.differential,
        "montee_c_min": w.stats.rise_c_min,
        "cycles_mesures": w.stats.cycles,
        "conditions_actuelles": m.current_key,
        "par_condition": w.bins_summary(),
    }


def _sim_history(m: ChauffageMalinManager) -> list[dict[str, Any]]:
    out = []
    for d in m.sim.history[-10:]:
        out.append(
            {
                "date": d.get("date"),
                "relances": d.get("relances"),
                "evitables": d.get("evitables"),
                "justifiees": d.get("justifiees"),
                "fioul_evitable_l": m.sim_litres(d.get("evitables_s") or 0),
                "chaleur_residuelle": d.get("residuelle", 0),
                "minutes_chaleur_residuelle": round((d.get("residuel_s") or 0) / 60, 1),
                "ecart_max": d.get("ecart_max"),
            }
        )
    return out


def _sim_attrs(m: ChauffageMalinManager) -> dict[str, Any]:
    d = m.sim.today
    dec = m.sim.decision
    return {
        "decision_actuelle": dec.reason if dec else None,
        "code": dec.code if dec else None,
        "relances_aujourd_hui": d.relances,
        "relances_justifiees": d.justifiees,
        "relances_evitables": d.evitables,
        "minutes_evitables": round(d.evitables_s / 60, 1),
        "fioul_evitable_l": m.sim_litres(d.evitables_s),
        "ecart_max_si_bloque": d.ecart_max,
        "relances_evitees_chaleur_residuelle": d.residuelle,
        "minutes_chaleur_residuelle": round(d.residuel_s / 60, 1),
        "eau_min_chaleur_residuelle": RESIDUAL_MIN_WATER,
        "seuil_par_piece": m.sim.thresholds,
        "ajustement_meteo": m.sim.weather_delta,
        "raison_meteo": m.sim.weather_reason,
        "decision_sans_meteo": m.sim.base_decision.reason if m.sim.base_decision else None,
        "relances_evitees_grace_a_la_meteo": d.meteo_evitees,
        "minutes_evitees_grace_a_la_meteo": round(d.meteo_evitees_s / 60, 1),
        "fioul_evite_grace_a_la_meteo_l": m.sim_litres(d.meteo_evitees_s),
        "relances_justifiees_par_le_froid_annonce": d.meteo_avancees,
        "derniers_redemarrages": list(reversed(m.sim.events)),
        "historique": _sim_history(m),
        "note": "Simulation seulement : rien n'est piloté. Règle : brûleur arrêté, on ne relance "
        "que si une pièce en demande est plus loin de sa consigne que son seuil "
        "(0,7 °C minimum, ou son inertie apprise, plafonnée à 2 °C), ajusté selon la météo annoncée "
        "(+0,3 temps doux, +0,2 redoux, −0,2 froid ou refroidissement, seuil jamais sous 0,5) ; "
        "pièce < 15 °C : relance toujours. "
        "Si la relance n'est pas justifiée et que l'eau est encore chaude, les vannes s'ouvriraient sans "
        "brûleur (le circulateur tourne même Shelly coupé).",
    }


def _water_bin(m: ChauffageMalinManager):
    w = m.water_learner
    b = w.bins.get(m.current_key or "")
    return b if b is not None and b.cycles else w.stats


GLOBAL_SENSORS: tuple[GlobalDesc, ...] = (
    GlobalDesc(
        key="statut",
        name="Statut",
        icon="mdi:brain",
        unit=None,
        value=lambda m: m.status,
        attrs=lambda m: {
            "mode": "observation + simulation (rien n'est piloté)",
            "jour": m.learning_day,
            "jours_apprentissage": m.learning_days,
            "pieces_observees": len(m.rooms),
            "historique": _history(m),
            "conditions_actuelles": m.current_key,
            "molette_chaudiere": m.knob,
        },
    ),
    GlobalDesc(
        key="demarrages_aujourdhui",
        name="Démarrages brûleur aujourd'hui",
        icon="mdi:fire",
        unit=None,
        value=lambda m: m.boiler.today.starts if m.boiler else None,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="duree_moyenne_marche",
        name="Durée moyenne d'une marche",
        icon="mdi:timer-outline",
        unit=UnitOfTime.MINUTES,
        value=lambda m: m.boiler.avg_run_min if m.boiler else None,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="fioul_aujourdhui",
        name="Fioul aujourd'hui",
        icon="mdi:barrel",
        unit=UnitOfVolume.LITERS,
        value=lambda m: m.litres_today(),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="chaudiere_coupee_aujourdhui",
        name="Chaudière coupée aujourd'hui",
        icon="mdi:power-plug-off-outline",
        unit=UnitOfTime.MINUTES,
        value=lambda m: round(m.boiler.today.boiler_off_s / 60) if m.boiler else None,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="eau_pic_apres_chauffe",
        name="Eau : pic après chauffe",
        icon="mdi:thermometer-water",
        unit=UnitOfTemperature.CELSIUS,
        value=lambda m: _water_bin(m).peak_temp,
        attrs=_water_attrs,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="eau_au_redemarrage",
        name="Eau : au redémarrage du brûleur",
        icon="mdi:thermometer-chevron-down",
        unit=UnitOfTemperature.CELSIUS,
        value=lambda m: _water_bin(m).start_temp,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="eau_ecart_aquastat",
        name="Eau : écart de l'aquastat",
        icon="mdi:arrow-expand-vertical",
        unit=UnitOfTemperature.CELSIUS,
        value=lambda m: _water_bin(m).differential,
        device_class=SensorDeviceClass.TEMPERATURE_DELTA
        if hasattr(SensorDeviceClass, "TEMPERATURE_DELTA")
        else None,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="sim_relances_evitables",
        name="Simulation : relances évitables aujourd'hui",
        icon="mdi:fire-off",
        unit=None,
        value=lambda m: m.sim.today.evitables,
        attrs=_sim_attrs,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="sim_fioul_evitable",
        name="Simulation : fioul évitable aujourd'hui",
        icon="mdi:barrel",
        unit=UnitOfVolume.LITERS,
        value=lambda m: m.sim_litres(m.sim.today.evitables_s),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="sim_chaleur_residuelle",
        name="Simulation : chaleur résiduelle aujourd'hui",
        icon="mdi:radiator",
        unit=UnitOfTime.MINUTES,
        value=lambda m: round(m.sim.today.residuel_s / 60, 1),
        attrs=lambda m: {
            "relances_evitees": m.sim.today.residuelle,
            "eau_min": RESIDUAL_MIN_WATER,
            "eau_actuelle": m.water_now(),
            "redemarrage_aquastat_appris": m.water_restart_temp(),
            "note": "Minutes où l'eau encore chaude aurait suffi à chauffer les pièces en demande, "
            "brûleur arrêté (le circulateur tourne même Shelly coupé).",
        },
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="sim_decision",
        name="Simulation : décision",
        icon="mdi:head-cog-outline",
        unit=None,
        value=lambda m: (m.sim.decision.reason[:250] if m.sim.decision else None),
    ),
    GlobalDesc(
        key="meteo_anticipation",
        name="Météo : anticipation",
        icon="mdi:weather-partly-cloudy",
        unit=UnitOfTemperature.CELSIUS,
        value=lambda m: m.outlook.mean if m.weather_on else None,
        attrs=lambda m: {
            "active": m.weather_on,
            "entite_meteo": m.weather_entity,
            "horizon_h": m.weather_horizon,
            "type_prevision": m.outlook.kind,
            "moyenne_prevue": m.outlook.mean,
            "mini_prevu": m.outlook.tmin,
            "maxi_prevu": m.outlook.tmax,
            "exterieur_actuel": m.outlook.now_ext,
            "tendance": m.outlook.trend,
            "ajustement_seuil": m.weather_adjust()[0],
            "raison": m.weather_adjust()[1],
            "conseil_prechauffage": m.weather_advice()["prechauffage"],
            "conseil_molette": m.weather_advice()["molette"],
            "mise_a_jour": dt_util.as_local(dt_util.utc_from_timestamp(m.outlook.fetched_at)).isoformat()
            if m.outlook.fetched_at
            else None,
            "erreur": m.weather_error,
            "note": "Simulation et conseils seulement : rien n'est piloté. Le seuil de relance "
            "de la simulation est ajusté selon la météo annoncée.",
        },
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GlobalDesc(
        key="propositions",
        name="Propositions d'économies",
        icon="mdi:lightbulb-on-outline",
        unit=None,
        value=lambda m: len(m.conseiller.propositions) if m.conseiller.analyse_at else None,
        attrs=lambda m: m.conseiller.attributs(),
    ),
    GlobalDesc(
        key="eau_max_aujourdhui",
        name="Eau : maximum aujourd'hui",
        icon="mdi:thermometer-high",
        unit=UnitOfTemperature.CELSIUS,
        value=lambda m: m.water_learner.today_max,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
)


# -- entités ----------------------------------------------------------------
class _BaseSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: ChauffageMalinManager) -> None:
        self._manager = manager

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATED, self._handle_update)
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()


class GlobalSensor(_BaseSensor):
    def __init__(
        self, manager: ChauffageMalinManager, entry_id: str, device: DeviceInfo, desc: GlobalDesc
    ) -> None:
        super().__init__(manager)
        self._desc = desc
        self._attr_unique_id = f"{entry_id}_{desc.key}"
        self._attr_name = desc.name
        self._attr_icon = desc.icon
        self._attr_native_unit_of_measurement = desc.unit
        self._attr_device_class = desc.device_class
        self._attr_state_class = desc.state_class
        self._attr_device_info = device

    @property
    def native_value(self) -> Any:
        return self._desc.value(self._manager)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self._desc.attrs(self._manager) if self._desc.attrs else None


class RoomSensor(_BaseSensor):

    def __init__(
        self,
        manager: ChauffageMalinManager,
        entry_id: str,
        climate_id: str,
        device: DeviceInfo,
        desc: RoomDesc,
    ) -> None:
        super().__init__(manager)
        self._desc = desc
        self._climate_id = climate_id
        self._attr_unique_id = f"{entry_id}_{climate_id}_{desc.key}"
        self._attr_name = desc.name
        self._attr_icon = desc.icon
        self._attr_native_unit_of_measurement = desc.unit
        self._attr_device_class = desc.device_class
        self._attr_device_info = device
        self._attr_state_class = desc.state_class
        if desc.precision is not None:
            self._attr_suggested_display_precision = desc.precision

    @property
    def _learner(self) -> RoomLearner | None:
        return self._manager.rooms.get(self._climate_id)

    @property
    def native_value(self) -> Any:
        learner = self._learner
        return self._desc.value(learner, self._manager, self._climate_id) if learner else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        learner = self._learner
        if learner is None:
            return None
        return {"thermostat": self._climate_id, **self._desc.attrs(learner, self._manager, self._climate_id)}
