"""Habitudes de vie : quand chaque pièce est réellement occupée (v0.1.8).

Sans dépendance à Home Assistant (testable seul).

Format d'une pièce, en français, une plage par élément séparé par « ; » :

    "mer 13:00-19:00; sam 13:00-22:00; dim 13:00-19:00"
    "lun-jeu,dim 21:00-06:30; ven,sam 22:00-06:30"   (une plage peut passer minuit)

Jours : lun mar mer jeu ven sam dim, plages « lun-jeu », et les raccourcis
« tous », « semaine » (lun→ven) et « weekend ». Une pièce sans habitude
renseignée n'est pas jugée (aucune proposition « confort inutile » pour elle).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

JOURS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
RACCOURCIS = {"tous": JOURS, "semaine": JOURS[:5], "weekend": JOURS[5:]}

# Habitudes de la maison de Fred (12/12/2026, données par Fred).
DEFAULT_USAGE: dict[str, str] = {
    "climate.salon": "mer 13:00-19:00; sam 13:00-22:00; dim 13:00-19:00",
    "climate.salle_a_manger": "sam 18:00-22:00; dim 11:30-14:00",
    "climate.cuisine": (
        "lun,ven 06:30-07:45; lun,ven 17:25-21:00; mar-jeu 06:30-21:00; "
        "sam,dim 06:30-22:00"
    ),
    "climate.chambre_fred_et_sara": "dim-jeu 21:00-06:30; ven,sam 22:00-06:30",
    "climate.chambre_esteban": "dim-jeu 21:00-06:30; ven,sam 22:00-06:30",
    "climate.chambre_melina": "dim-jeu 21:00-06:30; ven,sam 22:00-06:30",
}


@dataclass(frozen=True)
class Plage:
    jour: int  # 0 = lundi
    debut: int  # minutes depuis minuit
    fin: int  # minutes depuis minuit ; fin <= debut : la plage passe minuit


def _minutes(hhmm: str) -> int:
    h, m = hhmm.strip().split(":")[:2]
    h_i, m_i = int(h), int(m)
    if not (0 <= h_i <= 24 and 0 <= m_i < 60):
        raise ValueError(hhmm)
    return h_i * 60 + m_i


def _jours(texte: str) -> list[int]:
    out: list[int] = []
    for part in texte.lower().split(","):
        part = part.strip()
        if not part:
            continue
        if part in RACCOURCIS:
            out.extend(JOURS.index(j) for j in RACCOURCIS[part])
        elif "-" in part:
            a, b = (p.strip() for p in part.split("-", 1))
            ia, ib = JOURS.index(a), JOURS.index(b)
            i = ia
            while True:
                out.append(i)
                if i == ib:
                    break
                i = (i + 1) % 7
        else:
            out.append(JOURS.index(part))
    if not out:
        raise ValueError(texte)
    return sorted(set(out))


def parse(texte: str | None) -> list[Plage]:
    """Texte d'habitudes → plages. Lève ValueError si le texte est invalide."""
    plages: list[Plage] = []
    for bloc in (texte or "").split(";"):
        bloc = bloc.strip()
        if not bloc:
            continue
        jours_txt, _, heures = bloc.rpartition(" ")
        if not jours_txt or "-" not in heures:
            raise ValueError(bloc)
        debut_txt, fin_txt = heures.split("-", 1)
        debut, fin = _minutes(debut_txt), _minutes(fin_txt)
        for j in _jours(jours_txt):
            plages.append(Plage(j, debut, fin))
    return plages


def validate(usage: dict[str, Any] | None) -> None:
    for texte in (usage or {}).values():
        parse(str(texte))


def _dans(plages: list[Plage], jour: int, minute: int) -> bool:
    for p in plages:
        if p.fin > p.debut:
            if p.jour == jour and p.debut <= minute < p.fin:
                return True
        else:  # la plage passe minuit
            if p.jour == jour and minute >= p.debut:
                return True
            if (p.jour + 1) % 7 == jour and minute < p.fin:
                return True
    return False


def occupee(plages: list[Plage], quand: datetime, avance_min: float = 0.0) -> bool:
    """La pièce est-elle occupée à `quand`, ou le sera-t-elle dans `avance_min` minutes ?

    L'avance couvre le préchauffage : chauffer 1 h avant l'arrivée n'est pas
    du gaspillage.
    """
    jour, minute = quand.weekday(), quand.hour * 60 + quand.minute
    if _dans(plages, jour, minute):
        return True
    if avance_min <= 0:
        return False
    for p in plages:
        for d in (0, 1):
            if p.jour == (jour + d) % 7:
                debut = d * 1440 + p.debut
                if minute < debut <= minute + avance_min:
                    return True
    return False


def load_usage(overrides: dict[str, Any] | None) -> dict[str, list[Plage]]:
    merged = {**DEFAULT_USAGE, **(overrides or {})}
    out: dict[str, list[Plage]] = {}
    for cid, texte in merged.items():
        try:
            out[cid] = parse(str(texte))
        except (ValueError, IndexError):
            if cid in DEFAULT_USAGE:
                out[cid] = parse(DEFAULT_USAGE[cid])
    return out
