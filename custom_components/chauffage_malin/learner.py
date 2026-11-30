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


def outdoor_bucket(outdoor: float | None) -> str:
    """Tranche de température extérieure utilisée pour classer les mesures."""
    if outdoor is None:
        return "inconnue"
    if outdoor < 3:
        return "<3°C"
    if outdoor < 8:
        return "3-8°C"
    if outdoor < 13:
        return "8-13°C"
    return ">=13°C"


def condition_key(outdoor: float | None, knob: float | None) -> str:
    """Clé de conditions : tranche extérieure + position de la molette chaudière."""
    k = "?" if knob is None else f"{knob:+g}"
    return f"ext {outdoor_bucket(outdoor)} | molette {k}"


@dataclass
class RoomStats:
    """Ce qu'une pièce a appris (globalement ou pour des conditions données)."""

    heat_rate: float | None = None  # °C/h vanne ouverte
    heat_samples: int = 0
    overshoot: float | None = None  # °C gagnés après fermeture
    overshoot_over_target: float | None = None  # pic - consigne
    time_to_peak_min: float | None = None
    overshoot_samples: int = 0
    loss_k: float | None = None  # 1/h
    loss_samples: int = 0
    avg_open_heating: float | None = None  # ouverture moyenne en chauffe (%)
    reach_min_per_deg: float | None = None  # minutes par °C pour atteindre une hausse de consigne
    reach_samples: int = 0
    anomalies: int = 0
    last_anomaly: float | None = None

    @classmethod
    def load(cls, data: dict[str, Any] | None) -> RoomStats:
        known = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


@dataclass
class RoomRuntime:
    """État en cours (non persisté)."""

    last_t: float | None = None
    last_temp: float | None = None
    last_target: float | None = None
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
    pc_key: str | None = None
    cool_start_t: float | None = None
    cool_start_temp: float | None = None
    cool_in_sum: float = 0.0
    cool_out_sum: float = 0.0
    cool_n: int = 0
    cr_start_t: float | None = None
    cr_start_temp: float | None = None
    cr_target: float | None = None


REACH_MIN_GAP = 0.3  # °C d'écart minimum pour mesurer une montée en consigne
REACH_MAX_S = 6 * 3600
REACH_DONE_MARGIN = 0.1


class RoomLearner:
    """Observe une pièce et met à jour ses statistiques, globales et par conditions."""

    def __init__(
        self, stats: RoomStats | None = None, bins: dict[str, RoomStats] | None = None
    ) -> None:
        self.stats = stats or RoomStats()
        self.bins: dict[str, RoomStats] = bins or {}
        self.rt = RoomRuntime()

    # -- outils -----------------------------------------------------------
    def _targets(self, key: str | None) -> list[RoomStats]:
        if key is None:
            return [self.stats]
        return [self.stats, self.bins.setdefault(key, RoomStats())]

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
        rt.cr_start_t = None
        self._reset_cool()

    def _finish_post_close(self) -> None:
        rt = self.rt
        if rt.pc_close_t is None or rt.pc_peak is None:
            rt.pc_close_t = None
            return
        overshoot = max(0.0, rt.pc_peak - (rt.pc_close_temp or rt.pc_peak))
        ttp = ((rt.pc_peak_t or rt.pc_close_t) - rt.pc_close_t) / 60
        for st in self._targets(rt.pc_key):
            st.overshoot = round(ewma(st.overshoot, overshoot), 3)
            if rt.pc_target is not None:
                st.overshoot_over_target = round(
                    ewma(st.overshoot_over_target, rt.pc_peak - rt.pc_target), 3
                )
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
        key: str | None = None,
    ) -> None:
        """Intègre une mesure (appelée environ une fois par minute).

        key : conditions du moment (tranche extérieure + molette chaudière).
        """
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
            rt.last_t, rt.last_temp, rt.last_target = now, temp, target
            return

        # Montée de consigne (passage en confort) : temps réel pour l'atteindre
        if target is not None and rt.last_target is not None:
            if target - rt.last_target >= 0.5 and target - temp >= REACH_MIN_GAP:
                rt.cr_start_t, rt.cr_start_temp, rt.cr_target = now, temp, target
            elif rt.cr_start_t is not None and abs(target - (rt.cr_target or target)) > 0.01:
                rt.cr_start_t = None  # consigne changée en route : mesure abandonnée
        if rt.cr_start_t is not None and rt.cr_target is not None:
            if temp >= rt.cr_target - REACH_DONE_MARGIN:
                gap = rt.cr_target - (rt.cr_start_temp or temp)
                if gap >= REACH_MIN_GAP:
                    mpd = (now - rt.cr_start_t) / 60 / gap
                    for s in self._targets(key):
                        s.reach_min_per_deg = round(ewma(s.reach_min_per_deg, mpd), 1)
                        s.reach_samples += 1
                rt.cr_start_t = None
            elif now - rt.cr_start_t > REACH_MAX_S:
                rt.cr_start_t = None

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
                for s in self._targets(key):
                    if dur >= MIN_EPISODE_S and rise >= MIN_RISE:
                        s.heat_rate = round(ewma(s.heat_rate, rise / (dur / 3600)), 3)
                        s.heat_samples += 1
                    if rt.ep_open_n:
                        s.avg_open_heating = round(
                            ewma(s.avg_open_heating, rt.ep_open_sum / rt.ep_open_n), 1
                        )
            rt.ep_start_t = None
            if target is not None and temp >= target - REACHED_MARGIN:
                rt.pc_close_t, rt.pc_close_temp, rt.pc_target = now, temp, target
                rt.pc_peak, rt.pc_peak_t, rt.pc_key = temp, now, key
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
                    for s in self._targets(key):
                        s.loss_k = round(ewma(s.loss_k, k), 4)
                        s.loss_samples += 1
                self._reset_cool()

        rt.heating = heating
        rt.last_t, rt.last_temp, rt.last_target = now, temp, target

    # -- valeurs dérivées -------------------------------------------------
    def best(self, key: str | None, field_samples: str, min_samples: int = 3) -> RoomStats:
        """Stats des conditions actuelles si assez de mesures, sinon globales."""
        b = self.bins.get(key) if key else None
        if b is not None and getattr(b, field_samples) >= min_samples:
            return b
        return self.stats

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

    def preheat_minutes(self, gap: float, key: str | None) -> float | None:
        """Estimation du temps pour gagner `gap` °C dans les conditions données."""
        if gap <= 0:
            return 0
        reach = self.best(key, "reach_samples")
        if reach.reach_min_per_deg:
            return round(reach.reach_min_per_deg * gap)
        heat = self.best(key, "heat_samples")
        if heat.heat_rate and heat.heat_rate > 0:
            return round(gap / heat.heat_rate * 60)
        return None

    def bins_summary(self) -> dict[str, dict[str, Any]]:
        out = {}
        for k, s in sorted(self.bins.items()):
            out[k] = {
                "vitesse_c_h": s.heat_rate,
                "inertie_c": s.overshoot,
                "min_par_degre_montee": s.reach_min_per_deg,
                "pertes_k": s.loss_k,
                "mesures": s.heat_samples + s.overshoot_samples + s.loss_samples + s.reach_samples,
            }
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"global": asdict(self.stats), "bins": {k: asdict(v) for k, v in self.bins.items()}}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> RoomLearner:
        data = data or {}
        if "global" in data:
            return cls(
                RoomStats.load(data.get("global")),
                {k: RoomStats.load(v) for k, v in (data.get("bins") or {}).items()},
            )
        return cls(RoomStats.load(data))  # format v0.1.0/v0.1.1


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


# -- eau de départ chaudière (sonde sur le tuyau, v0.1.3) -------------------
WATER_PEAK_AFTER_STOP_S = 6 * 60  # la sonde du tuyau suit avec retard : pic après l'arrêt
WATER_MIN_VALID = 5.0
WATER_MAX_VALID = 100.0


@dataclass
class WaterStats:
    """Températures d'eau apprises pour une condition (ext. + molette)."""

    start_temp: float | None = None  # eau au démarrage du brûleur
    stop_temp: float | None = None  # eau à l'arrêt du brûleur (coupure aquastat)
    peak_temp: float | None = None  # pic d'eau juste après l'arrêt
    rise_c_min: float | None = None  # montée de l'eau pendant la marche (°C/min)
    cycles: int = 0

    @property
    def differential(self) -> float | None:
        if self.peak_temp is None or self.start_temp is None:
            return None
        return round(self.peak_temp - self.start_temp, 1)

    @classmethod
    def load(cls, data: dict[str, Any] | None) -> WaterStats:
        known = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


@dataclass
class WaterLearner:
    """Apprend à quelle température l'eau sort de la chaudière."""

    stats: WaterStats = field(default_factory=WaterStats)
    bins: dict[str, WaterStats] = field(default_factory=dict)
    today_date: str | None = None
    today_max: float | None = None
    today_min_start: float | None = None
    # cycle en cours (non sauvegardé)
    run_start_ts: float | None = None
    run_start_temp: float | None = None
    stop_ts: float | None = None
    stop_temp: float | None = None
    stop_key: str | None = None
    run_rise: float | None = None
    peak_after_stop: float | None = None
    last_temp: float | None = None

    @staticmethod
    def _valid(t: float | None) -> bool:
        return t is not None and WATER_MIN_VALID <= t <= WATER_MAX_VALID

    def roll_day(self, date: str) -> None:
        if self.today_date != date:
            self.today_date = date
            self.today_max = None
            self.today_min_start = None

    def water_changed(self, now: float, temp: float | None, date: str) -> None:
        if not self._valid(temp):
            return
        self.roll_day(date)
        self.last_temp = temp
        self.today_max = temp if self.today_max is None else max(self.today_max, temp)
        if self.stop_ts is not None:
            if now - self.stop_ts <= WATER_PEAK_AFTER_STOP_S:
                self.peak_after_stop = max(self.peak_after_stop or temp, temp)
            else:
                self._close_cycle()

    def burner_changed(self, now: float, on: bool, key: str | None, date: str) -> None:
        self.roll_day(date)
        temp = self.last_temp if self._valid(self.last_temp) else None
        if on:
            if self.stop_ts is not None:
                self._close_cycle()
            self.run_start_ts = now
            self.run_start_temp = temp
            if temp is not None:
                self.today_min_start = (
                    temp if self.today_min_start is None else min(self.today_min_start, temp)
                )
        elif self.run_start_ts is not None:
            dur_min = (now - self.run_start_ts) / 60
            if temp is not None and self.run_start_temp is not None and dur_min >= 1:
                self.run_rise = (temp - self.run_start_temp) / dur_min
            self.stop_ts = now
            self.stop_temp = temp
            self.stop_key = key
            self.peak_after_stop = temp
            self.run_start_ts = None

    def tick(self, now: float) -> None:
        if self.stop_ts is not None and now - self.stop_ts > WATER_PEAK_AFTER_STOP_S:
            self._close_cycle()

    def _close_cycle(self) -> None:
        if self.stop_ts is None:
            return
        targets = [self.stats]
        if self.stop_key:
            targets.append(self.bins.setdefault(self.stop_key, WaterStats()))
        for s in targets:
            if self.run_start_temp is not None:
                s.start_temp = round(ewma(s.start_temp, self.run_start_temp), 1)
            if self.stop_temp is not None:
                s.stop_temp = round(ewma(s.stop_temp, self.stop_temp), 1)
            if self.peak_after_stop is not None:
                s.peak_temp = round(ewma(s.peak_temp, self.peak_after_stop), 1)
            if self.run_rise is not None and self.run_rise > 0:
                s.rise_c_min = round(ewma(s.rise_c_min, self.run_rise), 2)
            s.cycles += 1
        self.stop_ts = None
        self.stop_temp = None
        self.peak_after_stop = None
        self.run_rise = None
        self.run_start_temp = None

    def bins_summary(self) -> dict[str, dict[str, Any]]:
        return {
            k: {
                "eau_au_demarrage": s.start_temp,
                "eau_a_l_arret": s.stop_temp,
                "pic_eau": s.peak_temp,
                "ecart_aquastat": s.differential,
                "montee_c_min": s.rise_c_min,
                "cycles": s.cycles,
            }
            for k, s in sorted(self.bins.items())
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "global": asdict(self.stats),
            "bins": {k: asdict(v) for k, v in self.bins.items()},
            "today_date": self.today_date,
            "today_max": self.today_max,
            "today_min_start": self.today_min_start,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> WaterLearner:
        data = data or {}
        return cls(
            stats=WaterStats.load(data.get("global")),
            bins={k: WaterStats.load(v) for k, v in (data.get("bins") or {}).items()},
            today_date=data.get("today_date"),
            today_max=data.get("today_max"),
            today_min_start=data.get("today_min_start"),
        )
