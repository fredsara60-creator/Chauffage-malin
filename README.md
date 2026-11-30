# Chauffage Malin

Intégration Home Assistant qui **apprend le comportement thermique d'une maison** chauffée par une chaudière (fioul, gaz) avec des radiateurs à inertie et des thermostats [Versatile Thermostat](https://github.com/jmcollin78/versatile_thermostat), pour viser **le confort et les économies de combustible**.

> Projet personnel de Fred & Claude. Version 0.1 : **mode observation seule**, l'intégration ne pilote rien.

## Ce qu'elle apprend

Pour chaque pièce (thermostat Versatile), mesure toutes les minutes :

| Capteur | Signification |
|---|---|
| Vitesse de chauffe | °C gagnés par heure vanne ouverte (attribut : minutes pour +1 °C) |
| Inertie après fermeture | °C gagnés après la fermeture de la vanne une fois la consigne atteinte, et délai jusqu'au pic |
| Déperdition (10 °C d'écart) | °C perdus par heure pour 10 °C d'écart intérieur/extérieur |

Pour la chaudière : démarrages du brûleur (les marches de moins de 30 s, préchauffage, sont ignorées), durée moyenne d'une marche, temps où l'autorisation chaudière est coupée, litres consommés, historique sur 30 jours.

Chaque mesure est aussi classée par **conditions** : tranche de température extérieure (< 3, 3-8, 8-13, ≥ 13 °C) et **position de la molette ☀️ de la chaudière** (entité `number` à mettre à jour à la main quand on la tourne). Elle mesure aussi le **temps réel pour atteindre le confort** (minutes par °C) et lit les **plannings Scheduler** pour estimer, pièce par pièce, le prochain confort, le préchauffage nécessaire et l'heure de démarrage idéale (estimation seulement).

Les mesures anormales (saut de plus de 0,8 °C en 6 min : objet posé sur le capteur, fenêtre…) sont écartées.


## Eau de départ chaudière (v0.1.3)

Avec une sonde posée sur le tuyau de départ (ex. SONOFF SNZB-02LD), l'intégration apprend, par conditions (extérieur + molette) :

| Capteur | Signification |
|---|---|
| Eau : pic après chauffe | température maximale de l'eau juste après l'arrêt du brûleur |
| Eau : au redémarrage du brûleur | température de l'eau quand le brûleur repart |
| Eau : écart de l'aquastat | pic − redémarrage : l'écart de régulation de la chaudière |
| Eau : maximum aujourd'hui | température la plus haute de la journée |

La sonde est collée au tuyau : elle lit quelques degrés de moins que l'eau et avec un léger retard, d'où la mesure du pic jusqu'à 6 min après l'arrêt.

## Installation

1. Copier `custom_components/chauffage_malin` dans le dossier `custom_components` de Home Assistant (ou ajouter ce dépôt comme dépôt personnalisé dans la Marketplace / HACS).
2. Redémarrer Home Assistant.
3. Paramètres → Appareils et services → Ajouter une intégration → **Chauffage Malin**, puis choisir les thermostats, le capteur brûleur, l'interrupteur chaudière et la température extérieure.

## Feuille de route

- [x] v0.1 — observation et apprentissage
- [x] v0.1.2 — classement par température extérieure et molette chaudière, lecture des plannings Scheduler, estimation du préchauffage
- [ ] v0.2 — arrêt anticipé selon l'inertie apprise, préchauffage au plus juste, regroupement des demandes de chauffe, prévisions météo ; interrupteur « mode actif » désactivé par défaut, retour à Versatile seul en cas de problème
