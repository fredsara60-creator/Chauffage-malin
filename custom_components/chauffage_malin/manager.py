"""Gestionnaire : relie Home Assistant au module d'apprentissage.

Mode observation : ce gestionnaire lit des états, il n'appelle aucun service.
La simulation de la règle d'anticipation (v0.1.5) et de la chaleur résiduelle
(v0.1.6) ne pilote rien non plus, pas plus que l'anticipation météo (v0.1.7).
"""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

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
    PROPOSALS_REFRESH_S,
    DEFAULT_LEARNING_DAYS,
    DEFAULT_KNOB,
    DEFAULT_LITRES_PER_HOUR,
    DEFAULT_WATER,
    DEFAULT_WEATHER,
    DEFAULT_WEATHER_HORIZON,
    DEFAULT_WEATHER_ON,
    DOMAIN,
    SAVE_DELAY_S,
    SIGNAL_UPDATED,
    STORAGE_VERSION,
    TICK_SECONDS,
    WEATHER_REFRESH_S,
)
from .conseiller import Conseiller
from .learner import BoilerLearner, RoomLearner, WaterLearner, condition_key
from .planning import next_comfort
from .rooms import EAU_PAR_DEFAUT, RoomSpec, load_specs
from .simulation import STARTUP_GRACE_S, RoomView, SimDay, Simulator
from .usage import load_usage
from .weather import Outlook, advice, summarize, threshold_adjust

_LOGGER = logging.getLogger(__name__)


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class ChauffageMalinManager:
    """Observe les VTherm et la chaudière, et apprend."""

    def __init__(self, hass: HomeAssistant, entry_id: str, config: dict[str, Any]) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.climates: list[str] = list(config.get(CONF_CLIMATES, []))
        self.burner: str | None = config.get(CONF_BURNER)
        self.boiler_switch: str | None = config.get(CONF_BOILER_SWITCH)
        self.outdoor: str | None = config.get(CONF_OUTDOOR)
        self.water: str | None = config.get(CONF_WATER, DEFAULT_WATER) or None
        self.water_learner = WaterLearner()
        self.litres_per_hour = float(config.get(CONF_LITRES_PER_HOUR, DEFAULT_LITRES_PER_HOUR))
        self.learning_days = int(config.get(CONF_LEARNING_DAYS, DEFAULT_LEARNING_DAYS))
        self.rooms: dict[str, RoomLearner] = {}
        self.specs: dict[str, RoomSpec] = load_specs(config.get(CONF_ROOM_SPECS))
        self.boiler: BoilerLearner | None = None
        self.first_seen: float | None = None
        self.knob: float | None = DEFAULT_KNOB
        self.room_plan: dict[str, dict[str, Any]] = {}
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}"
        )
        self._unsubs: list = []
        self.current_key: str | None = None
        self.sim = Simulator(SimDay(date=""))
        self.started_at: float = dt_util.utcnow().timestamp()
        self.weather_on: bool = bool(config.get(CONF_WEATHER_ON, DEFAULT_WEATHER_ON))
        self.weather_entity: str | None = config.get(CONF_WEATHER, DEFAULT_WEATHER) or None
        self.weather_horizon: float = float(
            config.get(CONF_WEATHER_HORIZON, DEFAULT_WEATHER_HORIZON)
        )
        self.outlook: Outlook = Outlook()
        self.weather_error: str | None = None
        self.usage = load_usage(config.get(CONF_USAGE))
        self.notify_service: str = str(config.get(CONF_NOTIFY, DEFAULT_NOTIFY) or "")
        self.notify_hour: int = int(config.get(CONF_NOTIFY_HOUR, DEFAULT_NOTIFY_HOUR))
        self.conseiller = Conseiller(self, None)

    # -- cycle de vie ------------------------------------------------------
    async def async_start(self) -> None:
        data = await self._store.async_load() or {}
        today = dt_util.now().date().isoformat()
        rooms_data = data.get("rooms", {})
        self.rooms = {cid: RoomLearner.from_dict(rooms_data.get(cid)) for cid in self.climates}
        self.boiler = BoilerLearner.from_dict(data.get("boiler"), today)
        self.first_seen = data.get("first_seen") or dt_util.utcnow().timestamp()
        if "knob" in data:
            self.knob = data.get("knob")
        if self.boiler.today.date != today:
            self.boiler.roll_day(today)
        self.water_learner = WaterLearner.from_dict(data.get("water"))
        self.sim = Simulator.from_dict(data.get("simulation"), today)
        self.conseiller = Conseiller(self, data.get("conseiller"))
        self.started_at = dt_util.utcnow().timestamp()
        self.water_learner.roll_day(today)
        if self.water:
            self.water_learner.last_temp = self._state_float(self.water)
            self._unsubs.append(
                async_track_state_change_event(self.hass, [self.water], self._water_event)
            )

        if self.burner:
            state = self.hass.states.get(self.burner)
            if state is not None and state.state == STATE_ON:
                self.boiler.burner_on_since = dt_util.utcnow().timestamp()
            self._unsubs.append(
                async_track_state_change_event(self.hass, [self.burner], self._burner_event)
            )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._tick, timedelta(seconds=TICK_SECONDS))
        )
        if self.weather_on and self.weather_entity:
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._weather_tick, timedelta(seconds=WEATHER_REFRESH_S)
                )
            )
            self.hass.async_create_task(self.async_refresh_weather())
        # Propositions d'économies (v0.1.8)
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._proposals_tick, timedelta(seconds=PROPOSALS_REFRESH_S)
            )
        )
        self._unsubs.append(
            async_track_time_change(
                self.hass, self._daily_proposals, hour=self.notify_hour, minute=0, second=0
            )
        )
        self._unsubs.append(
            self.hass.bus.async_listen(
                "mobile_app_notification_action", self.conseiller.action_mobile
            )
        )
        self._unsubs.append(
            self.hass.bus.async_listen("telegram_callback", self.conseiller.action_telegram)
        )
        self._unsubs.append(async_call_later(self.hass, 120, self._proposals_tick))
        self._schedule_save()
        _LOGGER.info(
            "Chauffage Malin démarré en mode observation (%d pièces)", len(self.rooms)
        )

    @callback
    def _proposals_tick(self, _now: Any = None) -> None:
        self.hass.async_create_task(self.conseiller.async_rafraichir())

    @callback
    def _daily_proposals(self, _now: Any = None) -> None:
        async def _run() -> None:
            await self.conseiller.async_rafraichir()
            await self.conseiller.async_envoyer(seulement_nouvelles=True)

        self.hass.async_create_task(_run())

    def save_soon(self) -> None:
        self._schedule_save()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data_to_save())

    # -- météo (anticipation, simulation seulement) --------------------------
    @callback
    def _weather_tick(self, _now: Any = None) -> None:
        self.hass.async_create_task(self.async_refresh_weather())

    async def async_refresh_weather(self) -> None:
        """Lit les prévisions (horaires si possible, sinon journalières)."""
        if not (self.weather_on and self.weather_entity):
            return
        now = dt_util.now()
        for kind in ("hourly", "daily"):
            try:
                resp = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": self.weather_entity, "type": kind},
                    blocking=True,
                    return_response=True,
                )
            except Exception as err:  # noqa: BLE001 - type non pris en charge, entité absente…
                self.weather_error = f"{kind} : {err}"
                continue
            forecast = ((resp or {}).get(self.weather_entity) or {}).get("forecast")
            outlook = summarize(forecast, now, self.weather_horizon, kind)
            if outlook.mean is None:
                self.weather_error = f"{kind} : aucune prévision exploitable"
                continue
            outlook.now_ext = self._state_float(self.outdoor)
            outlook.fetched_at = dt_util.utcnow().timestamp()
            self.outlook = outlook
            self.weather_error = None
            break
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    def weather_adjust(self) -> tuple[float, str]:
        if not self.weather_on:
            return 0.0, "Anticipation météo désactivée dans les options"
        if not self.outlook.fresh(dt_util.utcnow().timestamp()):
            return 0.0, "Prévisions indisponibles ou trop anciennes : seuil normal"
        self.outlook.now_ext = self._state_float(self.outdoor)
        return threshold_adjust(self.outlook)

    def weather_advice(self) -> dict[str, str]:
        fresh = self.weather_on and self.outlook.fresh(dt_util.utcnow().timestamp())
        return advice(self.outlook if fresh else None, self.knob)

    # -- événements --------------------------------------------------------
    @callback
    def _burner_event(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        if new is None or new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) or self.boiler is None:
            return
        try:
            ts = new.last_changed.timestamp()
            on = new.state == STATE_ON
            self.boiler.burner_changed(ts, on)
            self.sim.burner_changed(
                ts,
                on,
                dt_util.now().date().isoformat(),
                dt_util.as_local(new.last_changed).strftime("%H:%M"),
            )
            if self.water:
                today = dt_util.now().date().isoformat()
                key = condition_key(self._state_float(self.outdoor), self.knob)
                self.water_learner.burner_changed(ts, on, key, today)
        except Exception:  # noqa: BLE001 - ne jamais casser HA pour une statistique
            _LOGGER.exception("Erreur pendant le suivi du brûleur")
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    @callback
    def _water_event(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        if new is None or new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        try:
            self.water_learner.water_changed(
                new.last_updated.timestamp(), _float(new.state), dt_util.now().date().isoformat()
            )
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Erreur pendant le suivi de l'eau")

    @callback
    def _tick(self, _now: Any = None) -> None:
        try:
            self._do_tick()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Erreur pendant l'apprentissage")
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    def _do_tick(self) -> None:
        now = dt_util.utcnow().timestamp()
        today = dt_util.now().date().isoformat()
        outdoor = self._state_float(self.outdoor)

        if self.boiler is not None:
            if self.boiler.today.date != today:
                self.boiler.roll_day(today)
            allowed = None
            if self.boiler_switch:
                st = self.hass.states.get(self.boiler_switch)
                if st is not None and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    allowed = st.state == STATE_ON
            self.boiler.tick(TICK_SECONDS, allowed, outdoor)
        if self.water:
            self.water_learner.roll_day(today)
            self.water_learner.tick(now)

        key = condition_key(outdoor, self.knob)
        self.current_key = key
        schedules = self._schedules()
        local_now = dt_util.now()

        views: list[RoomView] = []
        for cid, learner in self.rooms.items():
            st = self.hass.states.get(cid)
            if st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                views.append(RoomView(cid, cid, None, None, None))
                continue
            attrs = st.attributes
            valve = _float(attrs.get("valve_open_percent"))
            if valve is None:
                on_percent = _float(attrs.get("on_percent"))
                valve = on_percent * 100 if on_percent is not None else None
            if st.state == "off":
                valve = 0.0
            learner.update(
                now,
                _float(attrs.get("current_temperature")),
                _float(attrs.get("temperature")),
                valve,
                outdoor,
                key,
            )
            self._update_plan(cid, learner, attrs, schedules, local_now, key)
            views.append(
                RoomView(
                    cid=cid,
                    name=attrs.get("friendly_name") or cid,
                    temp=_float(attrs.get("current_temperature")),
                    target=_float(attrs.get("temperature")),
                    valve=valve,
                    inertia=learner.stats.overshoot,
                    inertia_samples=learner.stats.overshoot_samples,
                )
            )
        self._simulate(views, now, today)
        self._schedule_save()

    # -- simulation de la règle d'anticipation (ne pilote rien) -----------------
    def _simulate(self, views: list[RoomView], now: float, today: str) -> None:
        burner_on = False
        if self.burner:
            st = self.hass.states.get(self.burner)
            burner_on = st is not None and st.state == STATE_ON
        allowed: bool | None = None
        if self.boiler_switch:
            st = self.hass.states.get(self.boiler_switch)
            if st is not None and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                allowed = st.state == STATE_ON
        startup = now - self.started_at < STARTUP_GRACE_S
        delta, reason = self.weather_adjust()
        self.sim.tick(
            views,
            burner_on,
            allowed,
            startup,
            today,
            water=self.water_now(),
            dt=TICK_SECONDS,
            restart_temp=self.water_restart_temp(),
            weather_delta=delta,
            weather_reason=reason,
        )

    def water_restart_temp(self) -> float | None:
        """Température d'eau apprise à laquelle l'aquastat relance le brûleur."""
        w = self.water_learner
        b = w.bins.get(self.current_key or "")
        stats = b if b is not None and b.cycles else w.stats
        return stats.start_temp if stats.cycles else None

    def sim_litres(self, seconds: float) -> float:
        return round(seconds / 3600 * self.litres_per_hour, 2)

    # -- plannings ---------------------------------------------------------
    def _schedules(self) -> list[dict[str, Any]]:
        """Plannings Scheduler actifs (lecture seule)."""
        out = []
        for st in self.hass.states.async_all("switch"):
            a = st.attributes
            if st.state == STATE_ON and "timeslots" in a and "actions" in a and "entities" in a:
                out.append(
                    {
                        "weekdays": a.get("weekdays"),
                        "timeslots": a.get("timeslots"),
                        "actions": a.get("actions"),
                        "entities": a.get("entities"),
                    }
                )
        return out

    def _update_plan(self, cid, learner, attrs, schedules, local_now, key) -> None:
        nxt = next_comfort(schedules, cid, local_now)
        presets = attrs.get("preset_temperatures") or {}
        comfort = _float(presets.get("comfort_temp"))
        temp = _float(attrs.get("current_temperature"))
        preheat = None
        ideal = None
        if comfort is not None and temp is not None:
            preheat = learner.preheat_minutes(comfort - temp, key)
            if nxt is not None and preheat is not None:
                ideal = nxt - timedelta(minutes=preheat)
        self.room_plan[cid] = {
            "next_comfort": nxt,
            "comfort_temp": comfort,
            "preheat_min": preheat,
            "ideal_start": ideal,
        }

    def set_knob(self, value: float | None) -> None:
        """Position de la molette ☀️ de la chaudière (saisie par Fred)."""
        self.knob = value
        self._schedule_save()
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)


    # -- fiches pièces (physique) -------------------------------------------
    def spec(self, cid: str) -> RoomSpec | None:
        return self.specs.get(cid)

    def radiator_water(self) -> float:
        """Eau moyenne dans les radiateurs (°C).

        Avec la sonde de départ chaudière : lecture − 5 °C (le retour est plus
        froid et la sonde est collée au tuyau) ; sans sonde ou hors plage : 60 °C.
        """
        w = self.water_now()
        if w is not None and 30 <= w <= 95:
            return round(w - 5.0, 1)
        return EAU_PAR_DEFAUT

    def room_calc(self, cid: str) -> dict[str, Any] | None:
        """Calculs physiques d'une pièce à l'instant présent (aucune commande)."""
        spec = self.specs.get(cid)
        st = self.hass.states.get(cid)
        if spec is None or st is None:
            return None
        attrs = st.attributes
        temp = _float(attrs.get("current_temperature"))
        target = _float(attrs.get("temperature"))
        presets = attrs.get("preset_temperatures") or {}
        comfort = _float(presets.get("comfort_temp")) or target
        outdoor = self._state_float(self.outdoor)
        closed = spec.volets_fermes_maintenant(dt_util.now().hour)
        water = self.radiator_water()
        out: dict[str, Any] = {
            "spec": spec,
            "volets_fermes": closed,
            "eau_radiateur": water,
            "pertes": spec.pertes_w_k(closed),
        }
        if target is not None and outdoor is not None:
            out["besoin_w"] = spec.besoin_w(target, outdoor, closed)
        if temp is not None:
            out["puissance_w"] = spec.puissance_radiateurs(water, temp)
        if comfort is not None:
            out["surdimensionnement"] = spec.surdimensionnement(comfort)
            out["ouverture_utile_max"] = spec.ouverture_utile_max(comfort)
        return out

    # -- outils ------------------------------------------------------------
    def _state_float(self, entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        st = self.hass.states.get(entity_id)
        return _float(st.state) if st is not None else None

    def _schedule_save(self) -> None:
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY_S)

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "first_seen": self.first_seen,
            "knob": self.knob,
            "rooms": {cid: r.to_dict() for cid, r in self.rooms.items()},
            "boiler": self.boiler.to_dict() if self.boiler else None,
            "water": self.water_learner.to_dict(),
            "simulation": self.sim.to_dict(),
            "conseiller": self.conseiller.to_dict(),
        }

    # -- valeurs exposées --------------------------------------------------
    @property
    def learning_day(self) -> int:
        if self.first_seen is None:
            return 0
        return int((dt_util.utcnow().timestamp() - self.first_seen) // 86400) + 1

    @property
    def status(self) -> str:
        day = self.learning_day
        if day <= self.learning_days:
            return f"Observation – jour {day}/{self.learning_days}"
        return "Apprentissage terminé – observation continue"

    def water_now(self) -> float | None:
        return self._state_float(self.water) if self.water else None

    def litres_today(self) -> float | None:
        if self.boiler is None:
            return None
        run_s = self.boiler.today.run_s
        if self.boiler.burner_on_since is not None:
            run_s += max(0.0, dt_util.utcnow().timestamp() - self.boiler.burner_on_since)
        return round(run_s / 3600 * self.litres_per_hour, 2)
