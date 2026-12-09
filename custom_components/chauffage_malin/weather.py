"""Anticipation météo (v0.1.7) — simulation et conseils seulement, ne pilote RIEN.

Demande de Fred (9/12) : le chauffage doit anticiper la météo. À partir des
prévisions d'une entité weather.* de Home Assistant, on calcule sur l'horizon
choisi (6 à 24 h) la température extérieure moyenne, mini et maxi, et la
tendance par rapport à maintenant. On en tire :

- un AJUSTEMENT DU SEUIL DE RELANCE de la simulation : par temps doux ou
  redoux annoncé, la fonte et le soleil finissent le travail → on tolère un
  écart un peu plus grand avant de relancer ; par froid annoncé on relance un
  peu plus tôt (la maison perd vite, mieux vaut une longue chauffe tant que
  l'eau est chaude) ;
- des CONSEILS (préchauffage du matin, molette ☀️ de la chaudière).

Ce module ne dépend pas de Home Assistant (testable seul).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

MILD_MEAN = 10.0  # °C : au-dessus, temps doux
COLD_MEAN = 3.0  # °C : en dessous, froid
TREND_STEP = 3.0  # °C : écart prévu/actuel qui compte comme redoux ou refroidissement
ADJ_MILD = 0.3
ADJ_COLD = -0.2
ADJ_WARMING = 0.2
ADJ_COOLING = -0.2
ADJ_MIN = -0.3
ADJ_MAX = 0.5
MILD_NIGHT_MIN = 8.0  # °C : nuit douce → préchauffage plus court possible
FORECAST_MAX_AGE_S = 3 * 3600  # au-delà, prévisions trop vieilles : ignorées


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _f(x: float) -> str:
    """Nombre à la française : 1,5 et signe moins typographique."""
    return f"{x:.1f}".replace(".", ",").replace("-", "−")


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass
class Outlook:
    """Résumé des prévisions sur l'horizon."""

    mean: float | None = None
    tmin: float | None = None
    tmax: float | None = None
    points: int = 0
    kind: str | None = None  # "hourly" ou "daily"
    now_ext: float | None = None
    fetched_at: float | None = None

    @property
    def trend(self) -> float | None:
        if self.mean is None or self.now_ext is None:
            return None
        return round(self.mean - self.now_ext, 1)

    def fresh(self, now_ts: float) -> bool:
        return (
            self.mean is not None
            and self.fetched_at is not None
            and now_ts - self.fetched_at <= FORECAST_MAX_AGE_S
        )


def summarize(
    forecast: list[dict[str, Any]] | None,
    now: datetime,
    horizon_h: float,
    kind: str,
) -> Outlook:
    """Moyenne / mini / maxi des prévisions entre maintenant et maintenant + horizon."""
    out = Outlook(kind=kind)
    if not forecast:
        return out
    end = now + timedelta(hours=horizon_h)
    temps: list[float] = []
    lows: list[float] = []
    for item in forecast:
        when = _parse_dt(item.get("datetime"))
        if when is None:
            continue
        if when.tzinfo is None and now.tzinfo is not None:
            when = when.replace(tzinfo=now.tzinfo)
        if kind == "daily":
            # Une prévision par jour : on garde le jour en cours et ceux qui touchent l'horizon
            if when.date() < now.date() or when > end:
                continue
            hi = _num(item.get("temperature"))
            lo = _num(item.get("templow"))
            if hi is not None and lo is not None:
                temps.append((hi + lo) / 2)
                lows.append(lo)
                out.tmax = hi if out.tmax is None else max(out.tmax, hi)
            elif hi is not None:
                temps.append(hi)
                out.tmax = hi if out.tmax is None else max(out.tmax, hi)
            continue
        if when < now - timedelta(hours=1) or when > end:
            continue
        t = _num(item.get("temperature"))
        if t is not None:
            temps.append(t)
            lows.append(t)
            out.tmax = t if out.tmax is None else max(out.tmax, t)
    if not temps:
        return out
    out.points = len(temps)
    out.mean = round(sum(temps) / len(temps), 1)
    out.tmin = round(min(lows), 1) if lows else None
    out.tmax = round(out.tmax, 1) if out.tmax is not None else None
    return out


def threshold_adjust(outlook: Outlook | None) -> tuple[float, str]:
    """Ajustement (°C) du seuil de relance selon la météo annoncée, et pourquoi."""
    if outlook is None or outlook.mean is None:
        return 0.0, "Pas de prévision : seuil normal"
    delta = 0.0
    reasons: list[str] = []
    if outlook.mean >= MILD_MEAN:
        delta += ADJ_MILD
        reasons.append(f"temps doux annoncé (moy. {_f(outlook.mean)} °C)")
    elif outlook.mean < COLD_MEAN:
        delta += ADJ_COLD
        reasons.append(f"froid annoncé (moy. {_f(outlook.mean)} °C)")
    trend = outlook.trend
    if trend is not None and trend >= TREND_STEP:
        delta += ADJ_WARMING
        reasons.append(f"redoux (+{_f(trend)} °C)")
    elif trend is not None and trend <= -TREND_STEP:
        delta += ADJ_COOLING
        reasons.append(f"refroidissement ({_f(trend)} °C)")
    delta = round(min(max(delta, ADJ_MIN), ADJ_MAX), 2)
    if not reasons:
        return 0.0, "Météo stable : seuil normal"
    sign = "+" if delta >= 0 else "−"
    return delta, f"{', '.join(reasons)} → seuil {sign}{_f(abs(delta))} °C"


def advice(outlook: Outlook | None, knob: float | None) -> dict[str, str]:
    """Conseils lisibles (rien n'est appliqué)."""
    if outlook is None or outlook.mean is None:
        return {"prechauffage": "Pas de prévision", "molette": "Pas de prévision"}
    if outlook.tmin is not None and outlook.tmin >= MILD_NIGHT_MIN:
        pre = (
            f"Nuit/matinée douce (mini {_f(outlook.tmin)} °C) : le confort de 05:15 pourrait "
            "démarrer plus tard ou durer moins longtemps"
        )
    elif outlook.tmin is not None and outlook.tmin < 1.0:
        pre = (
            f"Gel possible (mini {_f(outlook.tmin)} °C) : garder le préchauffage de 05:15 "
            "(longue chauffe groupée)"
        )
    else:
        pre = "Préchauffage habituel"
    if outlook.mean >= MILD_MEAN:
        mol = (
            "Temps doux : la loi d'eau donne de l'eau tiède (pièces lentes, Mélina) ; "
            "si le confort du soir n'est pas atteint, molette ☀️ −2 → −1"
        )
    elif outlook.mean < COLD_MEAN:
        mol = "Froid : la loi d'eau chauffe plus l'eau, molette ☀️ −2 suffit"
    else:
        mol = "Molette ☀️ actuelle adaptée"
    if knob is not None:
        mol += f" (actuelle : {knob:+.0f})"
    return {"prechauffage": pre, "molette": mol}
