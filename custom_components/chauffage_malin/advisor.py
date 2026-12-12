"""Propositions d'économies (v0.1.8) — Chauffage Malin propose, Fred décide.

Sans dépendance à Home Assistant (testable seul). Rien n'est appliqué ici :
le gestionnaire applique une proposition seulement quand Fred l'accepte
(bouton de la notification ou service chauffage_malin.appliquer_proposition).

Quatre familles de propositions, toutes tirées de ce que l'intégration a mesuré :

1. confort_trop_haut — la fonte fait dépasser la consigne (pic − consigne
   appris). On propose la consigne qui donne un pic au niveau du confort
   souhaité : consigne = souhaité − dépassement + marge. Converge : on vise
   le confort souhaité, jamais en dessous, et jamais plus de 1 °C d'un coup.
2. confort_piece_vide — la pièce passe des heures en confort alors que
   personne n'y est (habitudes renseignées, préchauffage toléré).
3. relances_seule — la pièce relance seule le brûleur pour un petit écart
   (souvent en éco) : baisser son éco de 0,5 °C.
4. arret_plus_tot — dépassement modéré mais long à venir (pic tardif) :
   finir le confort plus tôt, la fonte termine le travail.

Gains en litres par semaine : estimations prudentes, affichées comme telles.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

KWH_UTILE_PAR_LITRE = 8.5  # 10 kWh PCI × 85 % de rendement (chaudière 2002)
PERTES_PAR_DEFAUT = 25.0  # W/K si la fiche de la pièce est absente
# La maison mesurée consomme ≈ 1,5 fois ce que donnent les fiches (salle de bain
# ouverte, tuyaux, pertes de la chaudière : bilan du 30/11) ; et une pièce plus
# chaude perd aussi plus pendant qu'elle refroidit après le confort (×1,5).
FACTEUR_MAISON = 1.5
FACTEUR_REFROIDISSEMENT = 1.5
MIN_MESURES = 3
MARGE_PIC = 0.3  # °C : on accepte un pic légèrement au-dessus du souhaité
PAS = 0.5
BAISSE_MAX = 1.0  # °C par proposition
CONFORT_MINI = 16.5
ECO_MINI = 14.0
DEPASSEMENT_MIN = 1.0  # °C au-dessus de la consigne pour proposer une baisse
INUTILE_MIN_H = 2.0  # heures de confort dans une pièce vide sur 7 jours
SOLO_MIN = 4  # relances seule sur 7 jours
GAIN_MIN_L = 0.1  # L/semaine : en dessous, on ne dérange pas Fred
BLOCAGE_REFUS_S = 14 * 86400
BLOCAGE_APPLIQUE_S = 10 * 86400  # le temps de mesurer l'effet avant de reproposer


@dataclass
class PieceEntree:
    """Ce que le conseiller sait d'une pièce."""

    cid: str
    nom: str
    confort: float | None = None
    eco: float | None = None
    confort_entite: str | None = None
    eco_entite: str | None = None
    commun: bool = False  # consignes communes à plusieurs pièces (config centrale)
    confort_souhaite: float | None = None
    depassement: float | None = None  # pic − consigne (°C)
    depassement_mesures: int = 0
    delai_pic_min: float | None = None
    pertes_w_k: float | None = None
    confort_h_7j: float = 0.0
    inutile_h_7j: float = 0.0
    jours_suivis: int = 0
    habitudes: bool = False
    solo_7j: int = 0
    solo_s_7j: float = 0.0


@dataclass
class Proposition:
    id: str
    type: str
    cid: str
    piece: str
    titre: str
    texte: str
    gain_l_semaine: float
    confiance: str
    entite: str | None = None  # entité number à régler si acceptée
    valeur: float | None = None
    avertissement: str | None = None

    @property
    def applicable(self) -> bool:
        return self.entite is not None and self.valeur is not None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["applicable"] = self.applicable
        return d


def _f(x: float) -> str:
    return f"{x:.1f}".replace(".", ",").replace(",0", "")


def _arrondi(x: float) -> float:
    return round(x / PAS) * PAS


def _litres(pertes_w_k: float | None, delta_c: float, heures: float) -> float:
    w_k = (pertes_w_k if pertes_w_k else PERTES_PAR_DEFAUT) * FACTEUR_MAISON
    kwh = w_k * delta_c * heures * FACTEUR_REFROIDISSEMENT / 1000
    return round(kwh / KWH_UTILE_PAR_LITRE, 2)


def _confiance(n: int) -> str:
    if n >= 8:
        return "bonne"
    if n >= 5:
        return "moyenne"
    return "faible"


def _avert_commun(p: PieceEntree) -> str | None:
    if p.commun:
        return (
            "Consigne commune à plusieurs pièces (configuration centrale de Versatile) : "
            "la changer touche aussi les autres pièces qui l'utilisent."
        )
    return None


def _confort_trop_haut(p: PieceEntree, litres_h: float) -> Proposition | None:
    if (
        p.confort is None
        or p.depassement is None
        or p.depassement_mesures < MIN_MESURES
        or p.depassement < DEPASSEMENT_MIN
    ):
        return None
    souhaite = p.confort_souhaite or p.confort
    plancher = max(CONFORT_MINI, (p.eco or 0) + PAS)
    cible = max(plancher, p.confort - BAISSE_MAX, _arrondi(souhaite - p.depassement + MARGE_PIC))
    if cible > p.confort - PAS:
        return None
    baisse = p.confort - cible
    heures = p.confort_h_7j if p.jours_suivis >= 3 else 20.0
    gain = _litres(p.pertes_w_k, baisse, heures)
    if gain < GAIN_MIN_L:
        return None
    pic = cible + p.depassement
    return Proposition(
        id=f"confort_trop_haut|{p.cid}|{cible}",
        type="confort_trop_haut",
        cid=p.cid,
        piece=p.nom,
        titre=f"{p.nom} : confort {_f(p.confort)} → {_f(cible)} °C",
        texte=(
            f"Après la fermeture de la vanne, la fonte fait monter la pièce de "
            f"+{_f(p.depassement)} °C au-dessus de la consigne ({p.depassement_mesures} mesures). "
            f"Avec {_f(cible)} °C, le pic sera vers {_f(pic)} °C, pour un confort "
            f"souhaité de {_f(souhaite)} °C."
        ),
        gain_l_semaine=gain,
        confiance=_confiance(p.depassement_mesures),
        entite=p.confort_entite,
        valeur=cible,
        avertissement=_avert_commun(p),
    )


def _arret_plus_tot(p: PieceEntree) -> Proposition | None:
    if (
        p.depassement is None
        or p.depassement_mesures < MIN_MESURES
        or not (0.6 <= p.depassement < DEPASSEMENT_MIN)
        or not p.delai_pic_min
        or p.delai_pic_min < 30
    ):
        return None
    avance = min(60, int(p.delai_pic_min / 15) * 15)
    gain = _litres(p.pertes_w_k, p.depassement, avance / 60 * 7)  # ≈ 1 fin de confort par jour
    if gain < GAIN_MIN_L:
        return None
    return Proposition(
        id=f"arret_plus_tot|{p.cid}|{avance}",
        type="arret_plus_tot",
        cid=p.cid,
        piece=p.nom,
        titre=f"{p.nom} : finir le confort {avance} min plus tôt",
        texte=(
            f"La pièce continue de monter {round(p.delai_pic_min)} min après la fermeture "
            f"de la vanne (+{_f(p.depassement)} °C). Finir le confort {avance} min plus tôt "
            "dans le planning : la fonte termine le travail."
        ),
        gain_l_semaine=gain,
        confiance=_confiance(p.depassement_mesures),
    )


def _confort_piece_vide(p: PieceEntree) -> Proposition | None:
    if not p.habitudes or p.jours_suivis < 3 or p.inutile_h_7j < INUTILE_MIN_H:
        return None
    if p.confort is None or p.eco is None or p.confort <= p.eco:
        return None
    heures = p.inutile_h_7j * 7 / max(p.jours_suivis, 1) if p.jours_suivis < 7 else p.inutile_h_7j
    gain = _litres(p.pertes_w_k, p.confort - p.eco, heures)
    if gain < GAIN_MIN_L:
        return None
    return Proposition(
        id=f"confort_piece_vide|{p.cid}|{round(heures)}",
        type="confort_piece_vide",
        cid=p.cid,
        piece=p.nom,
        titre=f"{p.nom} : {_f(round(heures, 1))} h de confort par semaine dans une pièce vide",
        texte=(
            f"D'après vos habitudes, personne n'est dans cette pièce pendant "
            f"{_f(round(heures, 1))} h de confort par semaine (préchauffage déjà compté). "
            "Raccourcir ces créneaux dans le planning, ou corriger les habitudes dans les options "
            "si elles ont changé."
        ),
        gain_l_semaine=gain,
        confiance="bonne" if p.jours_suivis >= 7 else "moyenne",
    )


def _relances_seule(p: PieceEntree, litres_h: float) -> Proposition | None:
    if p.solo_7j < SOLO_MIN or p.eco is None:
        return None
    cible = p.eco - PAS
    if cible < ECO_MINI:
        return None
    gain = round(p.solo_s_7j / 3600 * litres_h * 0.5, 2)  # moitié évitée : prudent
    if gain < GAIN_MIN_L:
        return None
    return Proposition(
        id=f"relances_seule|{p.cid}|{cible}",
        type="relances_seule",
        cid=p.cid,
        piece=p.nom,
        titre=f"{p.nom} : éco {_f(p.eco)} → {_f(cible)} °C",
        texte=(
            f"Cette pièce a relancé seule le brûleur {p.solo_7j} fois en 7 jours "
            f"({round(p.solo_s_7j / 60)} min de brûleur), souvent pour quelques dixièmes. "
            "Une éco un peu plus basse évite ces petites marches de 3 à 5 min."
        ),
        gain_l_semaine=gain,
        confiance=_confiance(p.solo_7j),
        entite=p.eco_entite,
        valeur=cible,
        avertissement=_avert_commun(p),
    )


@dataclass
class Memoire:
    """Ce que Fred a déjà dit des propositions."""

    refusees: dict[str, float] = field(default_factory=dict)  # id → horodatage
    appliquees: dict[str, float] = field(default_factory=dict)  # "type|cid" → horodatage
    notifiees: dict[str, float] = field(default_factory=dict)  # id → horodatage
    journal: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def load(cls, data: dict[str, Any] | None) -> Memoire:
        data = data or {}
        return cls(
            refusees=dict(data.get("refusees") or {}),
            appliquees=dict(data.get("appliquees") or {}),
            notifiees=dict(data.get("notifiees") or {}),
            journal=list(data.get("journal") or [])[-50:],
        )

    def bloquee(self, prop: Proposition, now: float) -> bool:
        t = self.refusees.get(prop.id)
        if t is not None and now - t < BLOCAGE_REFUS_S:
            return True
        t = self.appliquees.get(f"{prop.type}|{prop.cid}")
        return t is not None and now - t < BLOCAGE_APPLIQUE_S

    def note(self, now: float, prop: Proposition, decision: str) -> None:
        if decision == "refusee":
            self.refusees[prop.id] = now
        else:
            self.appliquees[f"{prop.type}|{prop.cid}"] = now
        self.journal.append(
            {"t": now, "id": prop.id, "titre": prop.titre, "decision": decision,
             "gain_l_semaine": prop.gain_l_semaine}
        )
        self.journal = self.journal[-50:]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def propose(
    pieces: list[PieceEntree], litres_h: float, memoire: Memoire, now: float
) -> list[Proposition]:
    """Toutes les propositions utiles, la plus rentable d'abord."""
    out: list[Proposition] = []
    for p in pieces:
        trop_haut = _confort_trop_haut(p, litres_h)
        candidats = [
            trop_haut,
            None if trop_haut else _arret_plus_tot(p),
            _confort_piece_vide(p),
            _relances_seule(p, litres_h),
        ]
        out.extend(c for c in candidats if c is not None and not memoire.bloquee(c, now))
    out.sort(key=lambda c: c.gain_l_semaine, reverse=True)
    return out
