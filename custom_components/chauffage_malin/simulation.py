"""Simulation de la règle d'anticipation (v0.1.5) — ne pilote RIEN.

Règle validée par Fred le 5/12 :
- brûleur en marche : toutes les pièces en demande profitent de l'eau chaude ;
- brûleur arrêté : on ne relancerait que si au moins une pièce en demande est
  plus loin de sa consigne que son seuil (0,7 °C minimum, ou l'inertie apprise
  de la pièce si elle est plus grande : la fonte finit le travail) ;
- une pièce sous 15 °C relance toujours (urgence) ;
- donnée manquante → on laisserait faire Versatile ;
- juste après un démarrage de Home Assistant → Versatile seul.

Chaleur résiduelle (v0.1.6) : le circulateur tourne même quand le Shelly est
coupé (constaté par Fred le 5/12). Si la relance n'est pas justifiée et que
l'eau de départ est encore chaude (≥ RESIDUAL_MIN_WATER), la règle ouvrirait
les vannes des pièces en demande SANS autoriser le brûleur : la pièce est
chauffée par l'eau déjà chaude, gratuitement.

Température de redémarrage (v0.1.6) : la sonde d'eau apprend à quelle
température l'aquastat relance le brûleur quand le Shelly est autorisé. Pendant
la chaleur résiduelle, si l'eau approche de cette température, le Shelly doit
rester coupé, sinon c'est un redémarrage intempestif. Chaque redémarrage réel
note l'eau au départ pour comparer.

À chaque redémarrage réel du brûleur (marche ≥ 30 s), la simulation dit si la
règle l'aurait évité, et compte les minutes et litres correspondants.
Anticipation météo (v0.1.7, demande de Fred le 9/12) : le seuil de chaque
pièce est ajusté selon les prévisions (temps doux / redoux → seuil plus grand,
froid annoncé → seuil plus petit, voir weather.py). Chaque redémarrage réel
note aussi ce qu'aurait décidé la règle SANS météo, pour mesurer ce que la
météo change (relances évitées en plus, ou relances avancées par froid).

Ce module ne dépend pas de Home Assistant (testable seul).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

GAP_MIN = 0.7  # °C : en dessous, on ne rallume pas pour une pièce
GAP_CAP = 2.0  # °C : plafond du seuil tiré de l'inertie apprise
GAP_FLOOR = 0.5  # °C : seuil minimal même par froid annoncé
URGENCY_TEMP = 15.0  # °C : sous cette température, on relance toujours
MIN_INERTIA_SAMPLES = 3  # mesures d'inertie nécessaires pour s'y fier
STARTUP_GRACE_S = 10 * 60  # après un démarrage de HA : Versatile seul
RESIDUAL_MIN_WATER = 50.0  # °C : eau de départ assez chaude pour chauffer sans brûleur (à affiner)
MIN_RUN_S = 30  # en dessous : préchauffage fioul, pas une vraie marche
HISTORY_DAYS = 30
MAX_EVENTS = 15

# Codes de décision
BURNER_ON = "bruleur_en_marche"
BOILER_OFF = "chaudiere_coupee"
STARTUP = "demarrage_ha"
NO_DEMAND = "aucune_demande"
MISSING = "donnee_manquante"
URGENCY = "urgence"
JUSTIFIED = "relance_justifiee"
AVOIDABLE = "relance_evitable"
RESIDUAL = "chaleur_residuelle"

AVOIDABLE_CODES = (AVOIDABLE, NO_DEMAND, RESIDUAL)
JUSTIFIED_CODES = (JUSTIFIED, URGENCY, MISSING)


@dataclass
class RoomView:
    """Ce que la simulation voit d'une pièce à un instant donné."""

    cid: str
    name: str
    temp: float | None
    target: float | None
    valve: float | None
    inertia: float | None = None
    inertia_samples: int = 0

    @property
    def demanding(self) -> bool:
        return (self.valve or 0) > 0

    @property
    def gap(self) -> float | None:
        if self.temp is None or self.target is None:
            return None
        return round(self.target - self.temp, 2)


def room_threshold(inertia: float | None, samples: int, weather_delta: float = 0.0) -> float:
    """Écart minimal pour qu'une pièce justifie une relance (météo comprise)."""
    if inertia is None or samples < MIN_INERTIA_SAMPLES:
        base = GAP_MIN
    else:
        base = min(max(GAP_MIN, inertia), GAP_CAP)
    return round(max(GAP_FLOOR, base + weather_delta), 2)


@dataclass
class Decision:
    code: str
    would_allow: bool | None  # None : la simulation ne décide pas (Versatile seul)
    reason: str


def _fmt(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def decide(
    rooms: list[RoomView],
    burner_on: bool,
    boiler_allowed: bool | None,
    startup: bool,
    water: float | None = None,
    restart_temp: float | None = None,
    weather_delta: float = 0.0,
) -> Decision:
    """Ce que ferait la règle d'anticipation à cet instant."""

    def th(r: RoomView) -> float:
        return room_threshold(r.inertia, r.inertia_samples, weather_delta)

    if startup:
        return Decision(STARTUP, None, "Démarrage de Home Assistant : Versatile seul")
    if burner_on:
        return Decision(BURNER_ON, True, "Brûleur en marche : les pièces en demande en profitent")
    if boiler_allowed is False:
        return Decision(BOILER_OFF, None, "Chaudière non autorisée : aucun redémarrage possible")

    cold = [r for r in rooms if r.temp is not None and r.temp < URGENCY_TEMP]
    if cold:
        names = ", ".join(f"{r.name} {_fmt(r.temp)} °C" for r in cold)
        return Decision(URGENCY, True, f"Urgence (< {_fmt(URGENCY_TEMP)} °C) : {names}")

    demanding = [r for r in rooms if r.demanding]
    if not demanding:
        return Decision(NO_DEMAND, False, "Aucune pièce en demande")

    if any(r.gap is None for r in demanding):
        return Decision(MISSING, True, "Température ou consigne inconnue : on laisserait Versatile")

    big = [r for r in demanding if r.gap > th(r)]
    if big:
        names = ", ".join(
            f"{r.name} −{_fmt(r.gap)} (seuil {_fmt(th(r))})"
            for r in big
        )
        return Decision(JUSTIFIED, True, f"Relance justifiée : {names}")

    names = ", ".join(
        f"{r.name} −{_fmt(max(r.gap, 0))} (seuil {_fmt(th(r))})"
        for r in demanding
    )
    if water is not None and water >= RESIDUAL_MIN_WATER:
        extra = ""
        if restart_temp is not None:
            extra = (
                f" ; l'aquastat relancerait le brûleur sous ≈ {_fmt(restart_temp)} °C"
                " si le Shelly restait autorisé : le garder coupé"
            )
        return Decision(
            RESIDUAL,
            False,
            f"Chaleur résiduelle (eau {_fmt(water)} °C) : vannes ouvertes sans brûleur : {names}{extra}",
        )
    return Decision(AVOIDABLE, False, f"Relance évitable : {names}")


@dataclass
class SimDay:
    date: str
    relances: int = 0
    justifiees: int = 0
    evitables: int = 0
    evitables_s: float = 0.0
    residuelle: int = 0  # relances évitées grâce à l'eau encore chaude
    residuel_s: float = 0.0  # temps où la chaleur résiduelle aurait servi
    ecart_max: dict[str, float] = field(default_factory=dict)
    meteo_evitees: int = 0  # relances évitées seulement grâce à la météo
    meteo_evitees_s: float = 0.0
    meteo_avancees: int = 0  # relances justifiées seulement à cause du froid annoncé
    solo: dict[str, int] = field(default_factory=dict)  # relances par une seule pièce (v0.1.8)
    solo_s: dict[str, float] = field(default_factory=dict)

    @classmethod
    def load(cls, data: dict[str, Any] | None, date: str) -> SimDay:
        data = data or {}
        if data.get("date") != date:
            return cls(date=date)
        return cls(
            date=date,
            relances=int(data.get("relances", 0)),
            justifiees=int(data.get("justifiees", 0)),
            evitables=int(data.get("evitables", 0)),
            evitables_s=float(data.get("evitables_s", 0.0)),
            residuelle=int(data.get("residuelle", 0)),
            residuel_s=float(data.get("residuel_s", 0.0)),
            ecart_max=dict(data.get("ecart_max") or {}),
            meteo_evitees=int(data.get("meteo_evitees", 0)),
            meteo_evitees_s=float(data.get("meteo_evitees_s", 0.0)),
            meteo_avancees=int(data.get("meteo_avancees", 0)),
            solo={k: int(v) for k, v in (data.get("solo") or {}).items()},
            solo_s={k: float(v) for k, v in (data.get("solo_s") or {}).items()},
        )


class Simulator:
    """Compare chaque redémarrage réel du brûleur à la règle d'anticipation."""

    def __init__(
        self,
        today: SimDay,
        history: list[dict[str, Any]] | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        self.today = today
        self.history: list[dict[str, Any]] = list(history or [])
        self.events: list[dict[str, Any]] = list(events or [])
        self.decision: Decision | None = None
        self.base_decision: Decision | None = None  # même règle, sans la météo
        self.weather_delta: float = 0.0
        self.weather_reason: str = ""
        self._run_base: Decision | None = None
        self.thresholds: dict[str, float] = {}
        self._run_start: float | None = None
        self._run_decision: Decision | None = None
        self._run_time: str = ""
        self._run_water: float | None = None
        self.water: float | None = None
        self.restart_temp: float | None = None
        self.demanding: list[str] = []  # pièces en demande au dernier tick
        self._run_rooms: list[str] = []

    # -- jours ----------------------------------------------------------------
    def roll_day(self, date: str) -> None:
        if self.today.date == date:
            return
        self.history.append(asdict(self.today))
        self.history = self.history[-HISTORY_DAYS:]
        self.today = SimDay(date=date)

    # -- entrées --------------------------------------------------------------
    def tick(
        self,
        rooms: list[RoomView],
        burner_on: bool,
        boiler_allowed: bool | None,
        startup: bool,
        date: str,
        water: float | None = None,
        dt: float = 0.0,
        restart_temp: float | None = None,
        weather_delta: float = 0.0,
        weather_reason: str = "",
    ) -> Decision:
        self.roll_day(date)
        self.weather_delta = weather_delta
        self.weather_reason = weather_reason
        self.water = water
        self.restart_temp = restart_temp
        self.demanding = [r.cid for r in rooms if r.demanding]
        self.thresholds = {
            r.name: room_threshold(r.inertia, r.inertia_samples, weather_delta) for r in rooms
        }
        self.decision = decide(
            rooms, burner_on, boiler_allowed, startup, water, restart_temp, weather_delta
        )
        self.base_decision = (
            decide(rooms, burner_on, boiler_allowed, startup, water, restart_temp, 0.0)
            if weather_delta
            else self.decision
        )
        if self.decision.code == RESIDUAL:
            self.today.residuel_s += dt
        if self.decision.code in (AVOIDABLE, RESIDUAL):
            # Écart que la pièce garderait si la relance était bloquée maintenant
            for r in rooms:
                if r.demanding and r.gap is not None and r.gap > 0:
                    old = self.today.ecart_max.get(r.name, 0.0)
                    self.today.ecart_max[r.name] = round(max(old, r.gap), 2)
        return self.decision

    def burner_changed(self, now: float, on: bool, date: str, local_time: str = "") -> None:
        self.roll_day(date)
        if on:
            if self._run_start is None:
                self._run_start = now
                self._run_decision = self.decision
                self._run_time = local_time
                self._run_water = self.water
                self._run_base = self.base_decision
                self._run_rooms = list(self.demanding)
            return
        if self._run_start is None:
            return
        dur = now - self._run_start
        decision = self._run_decision
        base = self._run_base
        self._run_start = None
        self._run_decision = None
        self._run_base = None
        if dur < MIN_RUN_S:
            return
        self.today.relances += 1
        if len(self._run_rooms) == 1:
            cid = self._run_rooms[0]
            self.today.solo[cid] = self.today.solo.get(cid, 0) + 1
            self.today.solo_s[cid] = round(self.today.solo_s.get(cid, 0.0) + dur, 1)
        code = decision.code if decision else None
        if code in AVOIDABLE_CODES:
            self.today.evitables += 1
            self.today.evitables_s += dur
            verdict = "évitable"
            if code == RESIDUAL:
                self.today.residuelle += 1
                verdict = "évitable (chaleur résiduelle)"
        elif code in JUSTIFIED_CODES:
            self.today.justifiees += 1
            verdict = "justifiée"
        else:
            verdict = "non classée"
        base_code = base.code if base else code
        meteo = None
        if code in AVOIDABLE_CODES and base_code in JUSTIFIED_CODES:
            self.today.meteo_evitees += 1
            self.today.meteo_evitees_s += dur
            meteo = "évitée grâce à la météo"
        elif code in JUSTIFIED_CODES and base_code in AVOIDABLE_CODES:
            self.today.meteo_avancees += 1
            meteo = "justifiée à cause du froid annoncé"
        self.events.append(
            {
                "heure": self._run_time,
                "duree_min": round(dur / 60, 1),
                "verdict": verdict,
                "eau_au_depart": self._run_water,
                "redemarrage_appris": self.restart_temp,
                "raison": decision.reason if decision else "aucune décision encore",
                "meteo": meteo,
                "ajustement_meteo": self.weather_delta,
            }
        )
        self.events = self.events[-MAX_EVENTS:]

    def solo_7j(self, cid: str) -> tuple[int, float]:
        """Relances déclenchées par cette pièce seule sur 7 jours (nombre, secondes)."""
        jours = [*self.history[-6:], asdict(self.today)]
        n = sum(int((d.get("solo") or {}).get(cid, 0)) for d in jours)
        s = sum(float((d.get("solo_s") or {}).get(cid, 0.0)) for d in jours)
        return n, s

    # -- sauvegarde -----------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {"today": asdict(self.today), "history": self.history, "events": self.events}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, date: str) -> Simulator:
        data = data or {}
        today_data = data.get("today")
        sim = cls(
            SimDay.load(today_data, date),
            history=data.get("history"),
            events=data.get("events"),
        )
        # Journée sauvegardée d'une autre date : on l'archive au lieu de la perdre
        if today_data and today_data.get("date") and today_data.get("date") != date:
            sim.history.append(asdict(SimDay.load(today_data, today_data["date"])))
            sim.history = sim.history[-HISTORY_DAYS:]
        return sim
