"""Relecture des 7 derniers jours (v0.1.8), sans dépendance à Home Assistant.

À partir de l'historique enregistré par Home Assistant (brûleur, thermostats),
on reconstitue pour chaque pièce :
- les relances du brûleur qu'elle a déclenchées seule (une seule vanne ouverte
  au démarrage) ;
- le temps passé en confort, et la part passée dans une pièce vide d'après les
  habitudes (le préchauffage avant l'arrivée est toléré).

Les propositions sont ainsi disponibles tout de suite, et survivent aux
redémarrages de Home Assistant.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from .usage import Plage, occupee

MIN_RUN_S = 30
PAS_S = 60


@dataclass
class EtatPiece:
    t: float
    vanne: float | None
    preset: str | None


@dataclass
class BilanPiece:
    solo: int = 0
    solo_s: float = 0.0
    confort_s: float = 0.0
    inutile_s: float = 0.0
    jours: set[str] = field(default_factory=set)

    @property
    def confort_h(self) -> float:
        return round(self.confort_s / 3600, 1)

    @property
    def inutile_h(self) -> float:
        return round(self.inutile_s / 3600, 1)


def _dernier(etats: list[EtatPiece], t: float) -> EtatPiece | None:
    best = None
    for e in etats:
        if e.t <= t:
            best = e
        else:
            break
    return best


def analyse(
    debut: float,
    fin: float,
    bruleur: list[tuple[float, bool]],
    pieces: dict[str, list[EtatPiece]],
    habitudes: dict[str, list[Plage]],
    avance_min: dict[str, float],
    local: Callable[[float], datetime],
) -> dict[str, BilanPiece]:
    """Bilan par pièce sur [debut, fin] (horodatages UTC en secondes)."""
    out = {cid: BilanPiece() for cid in pieces}
    for etats in pieces.values():
        etats.sort(key=lambda e: e.t)

    # Relances déclenchées par une seule pièce
    bruleur = sorted(bruleur)
    depart: float | None = None
    for t, on in bruleur:
        if on and depart is None:
            depart = t
        elif not on and depart is not None:
            duree = t - depart
            if duree >= MIN_RUN_S and debut <= depart <= fin:
                demandes = [
                    cid
                    for cid, etats in pieces.items()
                    if (e := _dernier(etats, depart)) is not None and (e.vanne or 0) > 0
                ]
                if len(demandes) == 1:
                    b = out[demandes[0]]
                    b.solo += 1
                    b.solo_s += duree
            depart = None

    # Confort, et confort dans une pièce vide
    for cid, etats in pieces.items():
        plages = habitudes.get(cid)
        b = out[cid]
        for i, e in enumerate(etats):
            seg_debut = max(e.t, debut)
            seg_fin = min(etats[i + 1].t if i + 1 < len(etats) else fin, fin)
            if seg_fin <= seg_debut:
                continue
            t = seg_debut
            while t < seg_fin:
                pas = min(PAS_S, seg_fin - t)
                b.jours.add(local(t).date().isoformat())
                if e.preset == "comfort":
                    b.confort_s += pas
                    if plages and not occupee(plages, local(t), avance_min.get(cid, 60.0)):
                        b.inutile_s += pas
                t += pas
    return out
