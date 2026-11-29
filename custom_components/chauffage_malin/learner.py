"""Apprentissage thermique (sans dépendance à Home Assistant).

Chaque pièce apprend, à partir de mesures prises toutes les minutes :
- la vitesse de chauffe (°C/h) pendant que la vanne est ouverte ;
- l'inertie : combien la pièce monte encore après la fermeture de la vanne
  (dépassement en °C et délai jusqu'au pic) ;
- la déperdition : vitesse de refroidissement rapportée à l'écart
  intérieur/extérieur (1/h).

La chaudière apprend ses démarrages, durées de marche et temps de coupure.
Rien ici ne pilote quoi que ce soit : ce module ne fait qu'observer.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

ALPHA = 0.25  # poids d'une nouvelle mesure dans la moyenne glissante

MIN_EPISODE_S = 15 * 60  # chauffe d'au moins 15 min pour mesurer une vitesse
MIN_RISE = 0.1  # °C
POST_CLOSE_MAX_S = 180 * 60  # on suit l'inertie jusqu'à 3 h après fermeture
POST_CLOSE_DROP = 0.3  # fin du suivi quand on redescend de 0,3 °C sous le pic
REACHED_MARGIN = 0.3  # vanne fermée « consigne atteinte » si T >= consigne - 0,3
COOL_WINDOW_S = 120 * 60  # fenêtre de mesure du refroidissement
COOL_MIN_DELTA = 4.0  # écart intérieur/extérieur minimum (°C)
JUMP_MAX_GAP_S = 6 * 60
JUMP_THRESHOLD = 0.8  # °C en moins de 6 min = mesure anormale
MIN_BURNER_RUN_S = 30  # en dessous : préchauffage fioul, pas un démarrage
HISTORY_DAYS = 30


def ewma(old: float | None, new: float) -> float:
    """Moyenne glissante exponentielle."""
    if old is None:
        return new
    return old + ALPHA * (new - old)


@dataclass
class RoomStats:
    """Ce qu'une pièce a appris."""

    heat_rate: float | None = None  # °C/h vanne ouverte
    heat_samples: int = 0
    overshoot: float | None = None  # °C gagnés après fermeture
    overshoot_over_target: float | None = None  # pic - consigne
    time_to_peak_min: float | None = None
    overshoot_samples: int = 0
    loss_k: float | None = None  # 1/h
    loss_samples: int = 0
    avg_open_heating: float | None = None  # ouverture moyenne en chauffe (%)
    anomalies: int = 0
    last_anomaly: float | None = None


@dataclass
class RoomRuntime:
    """État en cours (non persisté)."""

    last_t: float | None = None
    last_temp: float | None = None
    heating: bool = False
    ep_start_t: float | None = None
    ep_start_temp: float | None = None
    ep_open_sum: float = 0.0
    ep_open_n: int = 0
    pc_close_t: float | None = None
    pc_close_temp: float | None = None
    pc_target: float | None = None
    pc_peak: float | None = None
    pc_peak_t: float | None = None
    cool_start_t: float | None = None
    cool_start_temp: float | None = None
    cool_in_sum: float = 0.0
    cool_out_sum: float = 0.0
    cool_n: int = 0


class RoomLearner:
    """Observe une pièce et met à jour ses statistiques."""

    def __init__(self, stats: RoomStats | None = None) -> None:
        self.stats = stats or RoomStats()
        self.rt = RoomRuntime()

    # -- outils -----------------------------------------------------------
    def _reset_cool(self) -> None:
        rt = self.rt
        rt.cool_start_t = None
        rt.cool_start_temp = None
        rt.cool_in_sum = 0.0
        rt.cool_out_sum = 0.0
        rt.cool_n = 0

    def _reset_all(self) -> None:
        rt = self.rt
        rt.ep_start_t = None
        rt.ep_start_temp = None
        rt.ep_open_sum = 0.0
        rt.ep_open_n = 0
        rt.pc_close_t = None
        self._reset_cool()

    def _finish_post_close(self) -> None:
        rt, st = self.rt, self.stats
        if rt.pc_close_t is None or rt.pc_peak is None:
            rt.pc_close_t = None
            return
        overshoot = max(0.0, rt.pc_peak - (rt.pc_close_temp or rt.pc_peak))
        st.overshoot = round(ewma(st.overshoot, overshoot), 3)
        if rt.pc_target is not None:
            st.overshoot_over_target = round(
                ewma(st.overshoot_over_target, rt.pc_peak - rt.pc_target), 3
            )
        ttp = ((rt.pc_peak_t or rt.pc_close_t) - rt.pc_close_t) / 60
        st.time_to_peak_min = round(ewma(st.time_to_peak_min, ttp), 1)
        st.overshoot_samples += 1
        rt.pc_close_t = None

    # -- point d'entrée ---------------------------------------------------
    def update(
        self,
        now: float,
        temp: float | None,
        target: float | None,
        valve: float | None,
        outdoor: float | None,
    ) -> None:
        """Intègre une mesure (appelée environ une fois par minute)."""
        rt, st = self.rt, self.stats
        if temp is None:
            return

        # Mesure anormale (objet posé sur le capteur, fenêtre…) : on oublie
        # les mesures en cours pour ne pas apprendre n'importe quoi.
        if (
            rt.last_t is not None
            and rt.last_temp is not None
            and now - rt.last_t <= JUMP_MAX_GAP_S
            and abs(temp - rt.last_temp) >= JUMP_THRESHOLD
        ):
            st.anomalies += 1
            st.last_anomaly = now
            self._reset_all()
            rt.heating = (valve or 0) > 0
            if rt.heating:
                rt.ep_start_t, rt.ep_start_temp = now, temp
            rt.last_t, rt.last_temp = now, temp
            return

        heating = (valve or 0) > 0

        # Début de chauffe
        if heating and not rt.heating:
            if rt.pc_close_t is not None:
                self._finish_post_close()
            self._reset_cool()
            rt.ep_start_t, rt.ep_start_temp = now, temp
            rt.ep_open_sum, rt.ep_open_n = 0.0, 0

        if heating:
            rt.ep_open_sum += valve or 0
            rt.ep_open_n += 1

        # Fin de chauffe
        if not heating and rt.heating:
            if rt.ep_start_t is not None and rt.ep_start_temp is not None:
                dur = now - rt.ep_start_t
                rise = temp - rt.ep_start_temp
                if dur >= MIN_EPISODE_S and rise >= MIN_RISE:
                    st.heat_rate = round(ewma(st.heat_rate, rise / (dur / 3600)), 3)
                    st.heat_samples += 1
                if rt.ep_open_n:
                    st.avg_open_heating = round(
                        ewma(st.avg_open_heating, rt.ep_open_sum / rt.ep_open_n), 1
                    )
            rt.ep_start_t = None
            if target is not None and temp >= target - REACHED_MARGIN:
                rt.pc_close_t, rt.pc_close_temp, rt.pc_target = now, temp, target
                rt.pc_peak, rt.pc_peak_t = temp, now
            self._reset_cool()

        # Suivi de l'inertie après fermeture
        if not heating and rt.pc_close_t is not None:
            if rt.pc_peak is None or temp > rt.pc_peak:
                rt.pc_peak, rt.pc_peak_t = temp, now
            if (
                now - rt.pc_close_t >= POST_CLOSE_MAX_S
                or temp <= (rt.pc_peak or temp) - POST_CLOSE_DROP
            ):
                self._finish_post_close()

        # Refroidissement libre (vanne fermée, inertie terminée)
        if not heating and rt.pc_close_t is None and outdoor is not None:
            if rt.cool_start_t is None:
                rt.cool_start_t, rt.cool_start_temp = now, temp
            rt.cool_in_sum += temp
            rt.cool_out_sum += outdoor
            rt.cool_n += 1
            if now - rt.cool_start_t >= COOL_WINDOW_S and rt.cool_n:
                hours = (now - rt.cool_start_t) / 3600
                rate = ((rt.cool_start_temp or temp) - temp) / hours
                delta = rt.cool_in_sum / rt.cool_n - rt.cool_out_sum / rt.cool_n
                if delta >= COOL_MIN_DELTA and rate >= 0:
                    k = min(rate / delta, 0.2)
                    st.loss_k = round(ewma(st.loss_k, k), 4)
                    st.loss_samples += 1
                self._reset_cool()

        rt.heating = heating
        rt.last_t, rt.last_temp = now, temp

    # -- valeurs dérivées -------------------------------------------------
    @property
    def minutes_per_degree(self) -> float | None:
        """Minutes de chauffe pour gagner 1 °C."""
        if not self.stats.heat_rate or self.stats.heat_rate <= 0:
            return None
        return round(60 / self.stats.heat_rate)

    def loss_per_hour(self, delta: float = 10.0) -> float | None:
        """°C perdus par heure pour un écart intérieur/extérieur donné."""
        if self.stats.loss_k is None:
            return None
        return round(self.stats.loss_k * delta, 2)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.stats)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> RoomLearner:
        known = RoomStats.__dataclass_fields__.keys()
        return cls(RoomStats(**{k: v for k, v in (data or {}).items() if k in known}))


@dataclass
class DayRecord:
    """Bilan d'une journée de chaudière."""

    date: str
    starts: int = 0
    run_s: float = 0.0
    boiler_off_s: float = 0.0
    outdoor_sum: float = 0.0
    outdoor_n: int = 0

    @property
    def avg_outdoor(self) -> float | None:
        return round(self.outdoor_sum / self.outdoor_n, 1) if self.outdoor_n else None


@dataclass
class BoilerLearner:
    """Observe le brûleur et l'autorisation chaudière (Shelly)."""

    today: DayRecord
    history: list[dict[str, Any]] = field(default_factory=list)
    avg_run_min: float | None = None
    burner_on_since: float | None = None

    def burner_changed(self, now: float, on: bool) -> None:
        if on and self.burner_on_since is None:
            self.burner_on_since = now
        elif not on and self.burner_on_since is not None:
            dur = now - self.burner_on_since
            self.burner_on_since = None
            if dur >= MIN_BURNER_RUN_S:
                self.today.starts += 1
                self.today.run_s += dur
                self.avg_run_min = round(ewma(self.avg_run_min, dur / 60), 2)

    def tick(self, seconds: float, boiler_allowed: bool | None, outdoor: float | None) -> None:
        if boiler_allowed is False:
            self.today.boiler_off_s += seconds
        if outdoor is not None:
            self.today.outdoor_sum += outdoor
            self.today.outdoor_n += 1

    def roll_day(self, new_date: str) -> None:
        rec = asdict(self.today)
        rec["avg_outdoor"] = self.today.avg_outdoor
        rec.pop("outdoor_sum", None)
        rec.pop("outdoor_n", None)
        self.history.append(rec)
        self.history = self.history[-HISTORY_DAYS:]
        self.today = DayRecord(date=new_date)

    def to_dict(self) -> dict[str, Any]:
        return {
            "today": asdict(self.today),
            "history": self.history,
            "avg_run_min": self.avg_run_min,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, date: str) -> BoilerLearner:
        data = data or {}
        today = data.get("today")
        known = DayRecord.__dataclass_fields__.keys()
        rec = (
            DayRecord(**{k: v for k, v in today.items() if k in known})
            if today
            else DayRecord(date=date)
        )
        return cls(
            today=rec,
            history=list(data.get("history", [])),
            avg_run_min=data.get("avg_run_min"),
        )
