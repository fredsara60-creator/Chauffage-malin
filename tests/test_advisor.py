"""Tests du conseiller et des habitudes (sans Home Assistant)."""

from datetime import datetime

from custom_components.chauffage_malin.advisor import Memoire, PieceEntree, propose
from custom_components.chauffage_malin.usage import load_usage, occupee, parse


def test_habitudes_passent_minuit():
    plages = parse("dim-jeu 21:00-06:30")
    assert occupee(plages, datetime(2026, 12, 15, 2, 0))  # mardi 2 h (nuit de lundi)
    assert not occupee(plages, datetime(2026, 12, 15, 12, 0))
    assert occupee(plages, datetime(2026, 12, 15, 20, 15), avance_min=60)  # préchauffage


def test_habitudes_par_defaut_valides():
    assert all(load_usage(None).values())


def _salon(**kw):
    base = dict(
        cid="climate.salon", nom="Salon", confort=18, eco=15.5,
        confort_entite="number.salon_preset_comfort_temp",
        eco_entite="number.salon_preset_eco_temp", confort_souhaite=18,
        pertes_w_k=17.5, confort_h_7j=19, jours_suivis=7, habitudes=True,
    )
    base.update(kw)
    return PieceEntree(**base)


def test_relances_seule_propose_eco_plus_basse():
    props = propose([_salon(solo_7j=9, solo_s_7j=2160)], 3.85, Memoire(), 1e9)
    assert props and props[0].type == "relances_seule"
    assert props[0].valeur == 15.0 and props[0].applicable


def test_confort_trop_haut_ne_descend_pas_sous_le_plancher():
    p = _salon(depassement=4.0, depassement_mesures=9, confort_h_7j=60, pertes_w_k=40)
    props = propose([p], 3.85, Memoire(), 1e9)
    trop = [x for x in props if x.type == "confort_trop_haut"]
    assert trop and trop[0].valeur == 17.0  # 1 °C maximum par proposition


def test_refus_bloque_14_jours():
    mem = Memoire()
    p = propose([_salon(solo_7j=9, solo_s_7j=2160)], 3.85, mem, 1e9)[0]
    mem.note(1e9, p, "refusee")
    assert not propose([_salon(solo_7j=9, solo_s_7j=2160)], 3.85, mem, 1e9 + 86400)
    assert propose([_salon(solo_7j=9, solo_s_7j=2160)], 3.85, mem, 1e9 + 15 * 86400)
