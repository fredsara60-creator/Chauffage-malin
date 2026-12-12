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

## Fiche physique des pièces (v0.1.4)

Chaque pièce a une **fiche** (options de l'intégration → « Fiches des pièces ») : dimensions, murs extérieurs et isolation, fenêtres (taille, vitrage), volets (battants bois, persiennes métalliques, roulants), plafond, radiateurs (dimensions, profondeur, nombre d'éléments, puissance constructeur si connue). Les fiches de la maison de Fred sont fournies par défaut ; elles se corrigent pièce par pièce.

À partir de la fiche, l'intégration calcule, sans rien piloter :

| Capteur | Signification |
|---|---|
| Fiche pièce (volume) | volume d'air ; attributs : surface, parois, radiateurs, répartition des pertes |
| Pertes calculées | W par °C d'écart intérieur/extérieur (parois, ponts thermiques, aération) ; volets fermés la nuit pris en compte |
| Besoin de chauffage | pertes × (consigne − extérieur), en W |
| Puissance du radiateur | loi EN 442 à l'eau moyenne du moment (sonde de départ − 5 °C, sinon 60 °C) |
| Radiateur / besoin à −5 °C | < 1 : insuffisant par grand froid ; > 2 : surdimensionné |
| Ouverture de vanne utile maximale | % au-delà duquel la vanne apporte plus que le besoin à −5 °C (sert au futur mode actif) |
| Capacité thermique effective | pertes calculées ÷ coefficient de refroidissement mesuré (kWh/K) : confronte le modèle aux mesures |

Hypothèses (modifiables dans `rooms.py`) : fenêtre double vitrage 2,7 W/m²K, mur isolé 0,5 et non isolé 1,8, plafond sous combles 0,25, +10 % de ponts thermiques, 0,5 renouvellement d'air par heure, volets fermés de 19 h à 8 h, radiateur fonte ≈ 4,5 W par élément et par cm de profondeur à ΔT 50 (valeur prudente).

## Simulation de la règle d'anticipation (v0.1.5)

Toujours **sans rien piloter**, l'intégration compare chaque redémarrage réel du brûleur à la règle qu'appliquerait le futur mode actif :

- brûleur en marche : toutes les pièces en demande profitent de l'eau chaude ;
- brûleur arrêté : on ne relance que si au moins une pièce en demande est plus loin de sa consigne que son **seuil** : 0,7 °C minimum, ou son **inertie apprise** si elle est plus grande (plafonnée à 2 °C, au moins 3 mesures) — la fonte finit le travail ;
- une pièce sous 15 °C relance toujours ; une donnée manquante ou les 10 min qui suivent un démarrage de Home Assistant laissent Versatile seul.

| Capteur | Signification |
|---|---|
| Simulation : relances évitables aujourd'hui | redémarrages (≥ 30 s) que la règle aurait évités ; attributs : décision actuelle, relances justifiées, minutes et litres évitables, écart maximal qu'aurait gardé chaque pièce, seuil par pièce, derniers redémarrages, historique |
| Simulation : fioul évitable aujourd'hui | litres correspondant aux marches évitables |
| Simulation : décision | ce que ferait la règle en ce moment, en clair |
| Simulation : chaleur résiduelle aujourd'hui | minutes où l'eau encore chaude aurait suffi, brûleur arrêté (v0.1.6) |

**Chaleur résiduelle (v0.1.6)** : sur l'installation de référence, le circulateur tourne même quand le Shelly (autorisation chaudière) est coupé. Quand une relance n'est pas justifiée et que l'eau de départ est encore à 50 °C ou plus (seuil à affiner avec la sonde), la règle ouvrirait les vannes des pièces en demande **sans autoriser le brûleur** : la pièce est chauffée par l'eau déjà chaude, gratuitement. Ces relances sont comptées à part (« évitable (chaleur résiduelle) »). La sonde d'eau apprend aussi **à quelle température l'aquastat relance le brûleur** quand le Shelly est autorisé (« Eau : au redémarrage du brûleur ») : pendant la chaleur résiduelle, le futur mode actif gardera le Shelly coupé pour que l'eau puisse descendre sous cette température sans redémarrage intempestif. Chaque redémarrage réel note l'eau au départ et la température apprise.

## Propositions d'économies (v0.1.8)

Chauffage Malin ne se contente plus d'observer : il **propose**, l'utilisateur **décide**.

Chaque jour à l'heure choisie (18 h par défaut), il relit les 7 derniers jours
dans l'historique de Home Assistant et envoie les nouvelles propositions par
notification, avec deux boutons : **Appliquer** et **Refuser** — par Telegram
(option « telegram:<chat_id> », boutons dans le message) ou par l'application
Home Assistant (option « notify.mobile_app_… »).

| Proposition | Quand | Ce qui est appliqué si on accepte |
|---|---|---|
| Éco plus basse | une pièce relance seule le brûleur ≥ 4 fois en 7 jours | éco − 0,5 °C (entité number de Versatile) |
| Confort plus bas | la fonte fait dépasser la consigne de ≥ 1 °C (≥ 3 mesures) | consigne qui amène le pic au confort souhaité, 1 °C maximum par fois |
| Confort dans une pièce vide | ≥ 2 h de confort par semaine hors des habitudes (préchauffage toléré) | rien : conseil à faire dans le planning |
| Finir plus tôt | dépassement modéré mais pic tardif (≥ 30 min) | rien : conseil à faire dans le planning |

- **Habitudes par pièce** (options) : « mer 13:00-19:00; sam,dim 11:00-14:00 »,
  plages qui passent minuit acceptées, jours lun mar mer jeu ven sam dim,
  raccourcis tous / semaine / weekend.
- **Gain estimé** en litres par semaine, calé sur la consommation mesurée de la
  maison (les fiches de pièces sous-estiment de ≈ 1,5 fois) ; seuil minimal
  0,1 L/semaine pour ne pas déranger pour rien.
- **Mémoire** : une proposition refusée n'est pas reproposée avant 14 jours ;
  après une proposition appliquée, la pièce n'en reçoit pas d'autre du même
  type pendant 10 jours (le temps de mesurer l'effet).
- **Sécurité** : seule action possible, régler une consigne de preset. Jamais de
  planning, de chaudière ni de Shelly. Si la consigne est commune à plusieurs
  pièces (configuration centrale de Versatile), la notification le signale.
- Entités : capteur « Propositions d'économies » (liste, gains, bilan 7 jours
  par pièce, décisions), bouton « Propositions : envoyer maintenant », services
  `chauffage_malin.appliquer_proposition`, `refuser_proposition`,
  `envoyer_propositions`.

## Installation

1. Copier `custom_components/chauffage_malin` dans le dossier `custom_components` de Home Assistant (ou ajouter ce dépôt comme dépôt personnalisé dans la Marketplace / HACS).
2. Redémarrer Home Assistant.
3. Paramètres → Appareils et services → Ajouter une intégration → **Chauffage Malin**, puis choisir les thermostats, le capteur brûleur, l'interrupteur chaudière et la température extérieure.

## Feuille de route

- [x] v0.1 — observation et apprentissage
- [x] v0.1.2 — classement par température extérieure et molette chaudière, lecture des plannings Scheduler, estimation du préchauffage
- [x] v0.1.3 — température de l'eau en sortie de chaudière (pic, redémarrage, écart de l'aquastat), par conditions
- [x] v0.1.4 — fiche physique des pièces (pertes, besoin, puissance des radiateurs, capacité thermique)
- [x] v0.1.5 — simulation de la règle d'anticipation (relances évitables, sans piloter)
- [x] v0.1.6 — simulation de la chaleur résiduelle (eau encore chaude, vannes ouvertes sans brûleur)
- [x] v0.1.7 — anticipation météo dans la simulation : prévisions d'une entité weather.* (option, horizon 3–48 h), seuil de relance ajusté (+0,3 temps doux, +0,2 redoux, −0,2 froid ou refroidissement), relances évitées grâce à la météo comptées à part, conseils préchauffage et molette (capteur « Météo : anticipation »)
- [x] v0.1.8 — propositions d'économies : habitudes par pièce, relecture des 7 derniers jours, notifications avec boutons Appliquer / Refuser, tests automatiques
- [ ] v0.1.9 — fioul par degré-jour (comparaison d'un jour à l'autre malgré la météo), bilan hebdomadaire des propositions appliquées
- [ ] v0.2 — mode actif, interrupteur désactivé par défaut, retour à Versatile seul en cas de problème :
  - **regroupement des demandes** : une pièce seule à faible ouverture (ex. une chambre en éco) ne lance pas la chaudière ; elle attend une autre pièce, avec un délai maximum ;
  - **arrêt anticipé** selon l'inertie apprise de chaque pièce (remplace la fin de confort avancée de 30 min à la main) ;
  - **préchauffage au plus juste** (heure de démarrage idéale par pièce) ;
  - **ouverture maximale** pour les radiateurs très surdimensionnés (ex. salon ≈ 30 %) ;
  - **utilisation de la chaleur résiduelle** : quand l'eau est encore chaude (seuil à apprendre, environ 45-50 °C) et qu'une pièce passe juste sous son seuil de redémarrage, on ouvre sa vanne sans autoriser le brûleur ; le brûleur n'est autorisé que si l'eau descend trop bas, si la pièce ne monte pas ou si plusieurs pièces demandent ;
  - **molette chaudière selon le froid** : tester la position 0 par grand froid (moins de redémarrages ?) en comparant, à même température extérieure, nombre de démarrages et litres par jour ;
  - consigne selon l'usage réel des pièces et prévisions météo.

Les données de la maison qui a servi à concevoir l'intégration (pièces, radiateurs, observations, repères de consommation) sont dans [docs/maison-de-reference.md](docs/maison-de-reference.md).
