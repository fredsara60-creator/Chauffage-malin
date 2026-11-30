"""Fiche physique d'une pièce (sans dépendance à Home Assistant).

Dimensions, parois, fenêtres, volets et radiateurs : de quoi calculer, avant
même d'avoir mesuré quoi que ce soit,
- le volume d'air et les pertes de la pièce (W par °C d'écart avec l'extérieur) ;
- le besoin de chauffage à une température extérieure donnée ;
- la puissance du radiateur à une température d'eau donnée (loi EN 442) ;
- ce que valent les mesures apprises (capacité thermique effective).

Toutes les valeurs sont des estimations de bureau, volontairement prudentes ;
elles se corrigent dans les options de l'intégration (fiche constructeur,
mesures réelles). Elles ne pilotent rien.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# -- hypothèses de calcul (documentées, modifiables ici) ---------------------
U_FENETRE = {"simple": 5.0, "double": 2.7, "triple": 1.5}  # W/(m².K), cadre compris
U_MUR = {True: 0.5, False: 1.8}  # mur extérieur isolé / non isolé
U_PLAFOND_COMBLES = 0.25  # plafond sous combles, laine de verre
RESISTANCE_VOLET = {  # résistance thermique ajoutée, volet fermé (m².K/W)
    "aucun": 0.0,
    "battants_bois": 0.15,
    "persienne_metal": 0.10,
    "roulant": 0.15,
}
PONTS_THERMIQUES = 1.10  # +10 % sur les pertes par les parois
RENOUVELLEMENT_AIR = 0.5  # volumes d'air par heure (VMC, hotte, infiltrations)
CAPACITE_AIR = 0.34  # W/(m³.K) : chaleur de l'air
W_PAR_CM_PROFONDEUR = 4.5  # W par élément et par cm de profondeur à ΔT 50, prudent
HAUTEUR_REF_CM = 65.0
EXPOSANT_EN442 = 1.3
VOLETS_FERMES_DE = 19  # heure de fermeture (hiver)
VOLETS_FERMES_JUSQUA = 8
EAU_PAR_DEFAUT = 60.0  # °C, eau moyenne dans le radiateur si pas de sonde
T_EXT_DIMENSIONNEMENT = -5.0


@dataclass
class Fenetre:
    largeur_m: float
    hauteur_m: float
    vitrage: str = "double"

    @property
    def surface(self) -> float:
        return self.largeur_m * self.hauteur_m


@dataclass
class Radiateur:
    largeur_cm: float
    hauteur_cm: float
    profondeur_cm: float
    elements: int
    puissance_w_dt50: float | None = None  # fiche constructeur, si connue

    @property
    def p50(self) -> float:
        """Puissance à ΔT 50 (eau 75/65 °C, air 20 °C), en W."""
        if self.puissance_w_dt50:
            return float(self.puissance_w_dt50)
        par_element = (
            W_PAR_CM_PROFONDEUR * self.profondeur_cm * (self.hauteur_cm / HAUTEUR_REF_CM) ** 0.9
        )
        return par_element * self.elements

    def puissance(self, eau_c: float, piece_c: float) -> float:
        """Puissance (W) pour une eau moyenne et une température de pièce données."""
        dt = eau_c - piece_c
        if dt <= 0:
            return 0.0
        return self.p50 * (dt / 50.0) ** EXPOSANT_EN442

    @property
    def masse_thermique_wh_k(self) -> float:
        """Fonte + eau, en Wh/K (≈ 7,5 kg de fonte et 1,3 L d'eau par élément à 6 colonnes)."""
        par_element_kg = 7.5 * (self.profondeur_cm / 22.0)
        eau_l = 1.3 * (self.profondeur_cm / 22.0)
        joules_k = par_element_kg * 460 + eau_l * 4186
        return self.elements * joules_k / 3600


@dataclass
class RoomSpec:
    longueur_m: float
    largeur_m: float
    hauteur_m: float
    longueur_murs_ext_m: float = 0.0  # longueur cumulée des murs donnant dehors
    murs_ext_isoles: bool = True
    fenetres: list[Fenetre] = field(default_factory=list)
    volets: str = "aucun"  # clé de RESISTANCE_VOLET
    volets_fermes_la_nuit: bool = True
    plafond: str = "etage_chauffe"  # ou "combles_laine_de_verre"
    etage: int = 0
    radiateurs: list[Radiateur] = field(default_factory=list)
    renouvellement_air: float = RENOUVELLEMENT_AIR
    notes: str = ""

    # -- lecture / écriture ------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RoomSpec:
        d = dict(data)
        d["fenetres"] = [Fenetre(**f) for f in d.get("fenetres", [])]
        d["radiateurs"] = [Radiateur(**r) for r in d.get("radiateurs", [])]
        known = cls.__dataclass_fields__.keys()
        spec = cls(**{k: v for k, v in d.items() if k in known})
        spec.validate()
        return spec

    def validate(self) -> None:
        for name in ("longueur_m", "largeur_m", "hauteur_m"):
            if not 0.5 <= float(getattr(self, name)) <= 20:
                raise ValueError(f"{name} hors limites")
        if self.volets not in RESISTANCE_VOLET:
            raise ValueError(f"volets inconnu : {self.volets}")
        for f in self.fenetres:
            if f.vitrage not in U_FENETRE:
                raise ValueError(f"vitrage inconnu : {f.vitrage}")
        if not self.radiateurs:
            raise ValueError("au moins un radiateur")

    # -- géométrie ---------------------------------------------------------
    @property
    def surface_m2(self) -> float:
        return self.longueur_m * self.largeur_m

    @property
    def volume_m3(self) -> float:
        return self.surface_m2 * self.hauteur_m

    @property
    def surface_fenetres_m2(self) -> float:
        return sum(f.surface for f in self.fenetres)

    @property
    def surface_murs_ext_m2(self) -> float:
        return max(0.0, self.longueur_murs_ext_m * self.hauteur_m - self.surface_fenetres_m2)

    # -- pertes (W/K) ------------------------------------------------------
    def _u_fenetre(self, f: Fenetre, volets_fermes: bool) -> float:
        u = U_FENETRE[f.vitrage]
        if volets_fermes:
            u = 1.0 / (1.0 / u + RESISTANCE_VOLET[self.volets])
        return u

    def pertes_parois(self, volets_fermes: bool = False) -> dict[str, float]:
        """Pertes par les parois (W/K), détaillées."""
        fen = sum(f.surface * self._u_fenetre(f, volets_fermes) for f in self.fenetres)
        mur = self.surface_murs_ext_m2 * U_MUR[self.murs_ext_isoles]
        plafond = self.surface_m2 * U_PLAFOND_COMBLES if self.plafond == "combles_laine_de_verre" else 0.0
        return {
            "fenetres": round(fen * PONTS_THERMIQUES, 2),
            "murs": round(mur * PONTS_THERMIQUES, 2),
            "plafond": round(plafond * PONTS_THERMIQUES, 2),
        }

    def pertes_air(self) -> float:
        return round(self.volume_m3 * self.renouvellement_air * CAPACITE_AIR, 2)

    def pertes_w_k(self, volets_fermes: bool = False) -> float:
        """Pertes totales (W par °C d'écart intérieur/extérieur)."""
        return round(sum(self.pertes_parois(volets_fermes).values()) + self.pertes_air(), 2)

    def pertes_repartition(self, volets_fermes: bool = False) -> dict[str, float]:
        """Part de chaque poste dans les pertes (%)."""
        p = {**self.pertes_parois(volets_fermes), "aeration": self.pertes_air()}
        total = sum(p.values()) or 1.0
        return {k: round(100 * v / total) for k, v in p.items()}

    # -- besoin et radiateurs ----------------------------------------------
    def besoin_w(self, consigne: float, exterieur: float, volets_fermes: bool = False) -> float:
        return round(max(0.0, consigne - exterieur) * self.pertes_w_k(volets_fermes), 0)

    def puissance_radiateurs(self, eau_c: float, piece_c: float) -> float:
        return round(sum(r.puissance(eau_c, piece_c) for r in self.radiateurs), 0)

    @property
    def masse_radiateurs_wh_k(self) -> float:
        return sum(r.masse_thermique_wh_k for r in self.radiateurs)

    def surdimensionnement(self, consigne: float, eau_c: float = EAU_PAR_DEFAUT) -> float | None:
        """Puissance des radiateurs / besoin à −5 °C dehors (nuit, volets fermés)."""
        besoin = self.besoin_w(consigne, T_EXT_DIMENSIONNEMENT, self.volets_fermes_la_nuit)
        if besoin <= 0:
            return None
        return round(self.puissance_radiateurs(eau_c, consigne) / besoin, 1)

    def ouverture_utile_max(self, consigne: float, eau_c: float = EAU_PAR_DEFAUT) -> int:
        """Ouverture de vanne au-delà de laquelle on n'apporte plus rien d'utile (%).

        Besoin à −5 °C avec 25 % de marge, rapporté à la puissance du radiateur.
        Indicatif : sur une vanne, le % est une course de moteur, pas un débit.
        """
        puissance = self.puissance_radiateurs(eau_c, consigne)
        besoin = self.besoin_w(consigne, T_EXT_DIMENSIONNEMENT, self.volets_fermes_la_nuit) * 1.25
        if puissance <= 0:
            return 100
        pct = 100 * besoin / puissance
        return int(min(100, max(10, round(pct / 5) * 5)))

    def capacite_thermique_kwh_k(self, loss_k_par_h: float | None) -> float | None:
        """Capacité thermique effective de la pièce, tirée du refroidissement mesuré.

        dT/dt = −k (T_int − T_ext) avec k = pertes / capacité  →  capacité = pertes / k.
        """
        if not loss_k_par_h or loss_k_par_h <= 0:
            return None
        return round(self.pertes_w_k(False) / loss_k_par_h / 1000, 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "surface_m2": round(self.surface_m2, 1),
            "volume_m3": round(self.volume_m3, 1),
            "etage": self.etage,
            "murs_exterieurs_isoles": self.murs_ext_isoles,
            "surface_fenetres_m2": round(self.surface_fenetres_m2, 1),
            "volets": self.volets,
            "plafond": self.plafond,
            "radiateurs": [
                {
                    "dimensions_cm": f"{r.largeur_cm:g} x {r.hauteur_cm:g} x {r.profondeur_cm:g}",
                    "elements": r.elements,
                    "puissance_dt50_w": round(r.p50),
                }
                for r in self.radiateurs
            ],
            "pertes_w_par_degre": self.pertes_w_k(False),
            "pertes_w_par_degre_volets_fermes": self.pertes_w_k(True),
            "repartition_pertes_pct": self.pertes_repartition(False),
            "masse_radiateurs_kwh_par_degre": round(self.masse_radiateurs_wh_k / 1000, 3),
            "notes": self.notes,
        }

    def volets_fermes_maintenant(self, heure: int) -> bool:
        if not self.volets_fermes_la_nuit or self.volets == "aucun":
            return False
        return heure >= VOLETS_FERMES_DE or heure < VOLETS_FERMES_JUSQUA


def _r(l: float, h: float, p: float, n: int) -> dict[str, Any]:
    return {"largeur_cm": l, "hauteur_cm": h, "profondeur_cm": p, "elements": n}


def _f(l: float, h: float, vitrage: str = "double") -> dict[str, Any]:
    return {"largeur_m": l, "hauteur_m": h, "vitrage": vitrage}


# Fiches de la maison de Fred (30/11/2026). Dimensions données par Fred ; nombre
# d'éléments compté sur photo ; surface des fenêtres estimée sur photo.
DEFAULT_ROOMS: dict[str, dict[str, Any]] = {
    "climate.salon": {
        "longueur_m": 4.6, "largeur_m": 3.3, "hauteur_m": 3.0,
        "longueur_murs_ext_m": 3.3, "murs_ext_isoles": True,
        "fenetres": [_f(1.0, 1.8)],  # taille à confirmer
        "volets": "battants_bois",
        "radiateurs": [_r(145, 70, 22, 27)],
        "notes": "Petit salon, très gros radiateur (surdimensionné).",
    },
    "climate.salle_a_manger": {
        "longueur_m": 6.5, "largeur_m": 4.0, "hauteur_m": 3.0,
        "longueur_murs_ext_m": 8.0, "murs_ext_isoles": True,
        "fenetres": [_f(1.0, 1.5), _f(1.0, 1.5)],  # taille à confirmer
        "volets": "battants_bois",
        "radiateurs": [_r(75, 71, 22, 14), _r(85, 72, 22, 16)],
        "notes": "2 murs extérieurs, 2 radiateurs aux extrémités.",
    },
    "climate.cuisine": {
        "longueur_m": 6.0, "largeur_m": 4.0, "hauteur_m": 3.0,
        "longueur_murs_ext_m": 4.0, "murs_ext_isoles": True,
        "fenetres": [_f(2.4, 2.2)],  # baie vitrée, taille à confirmer
        "volets": "roulant",
        "radiateurs": [_r(70, 65, 13.5, 12)],
        "notes": "Baie vitrée avec volet roulant fermé la nuit ; hotte/VMC.",
    },
    "climate.chambre_fred_et_sara": {
        "longueur_m": 4.7, "largeur_m": 4.4, "hauteur_m": 3.0,
        "longueur_murs_ext_m": 4.7, "murs_ext_isoles": True,
        "fenetres": [_f(1.0, 2.1), _f(1.0, 2.1)],
        "volets": "persienne_metal",
        "radiateurs": [_r(90, 56, 21, 18), _r(90, 56, 21, 18)],
        "notes": "Mur isolé, persiennes métalliques fermées la nuit (confirmé par Fred).",
    },
    "climate.chambre_esteban": {
        "longueur_m": 4.7, "largeur_m": 3.8, "hauteur_m": 3.0,
        "longueur_murs_ext_m": 3.8, "murs_ext_isoles": True,
        "fenetres": [_f(1.2, 2.4)],  # porte-fenêtre, taille estimée
        "volets": "battants_bois",
        "radiateurs": [_r(90, 57, 28, 18)],
        "notes": "Porte-fenêtre à 2 vantaux, volets battants.",
    },
    "climate.chambre_melina": {
        "longueur_m": 4.6, "largeur_m": 3.7, "hauteur_m": 2.2,
        "longueur_murs_ext_m": 3.7, "murs_ext_isoles": True,
        "fenetres": [_f(0.8, 1.0), _f(0.8, 1.0)],  # 2 petites fenêtres
        "volets": "aucun",
        "plafond": "combles_laine_de_verre", "etage": 2,
        "radiateurs": [_r(80, 70, 14, 15)],
        "notes": "2e étage sous combles (laine de verre). N'atteint pas 18 °C : voir eau / purge.",
    },
}


def load_specs(overrides: dict[str, Any] | None) -> dict[str, RoomSpec]:
    """Fiches par défaut, remplacées pièce par pièce par celles des options."""
    merged: dict[str, Any] = {**DEFAULT_ROOMS, **(overrides or {})}
    out: dict[str, RoomSpec] = {}
    for cid, data in merged.items():
        try:
            out[cid] = RoomSpec.from_dict(data)
        except (TypeError, ValueError, KeyError):
            if cid in DEFAULT_ROOMS:
                out[cid] = RoomSpec.from_dict(DEFAULT_ROOMS[cid])
    return out
