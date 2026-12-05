# Maison de référence (Saint-Savinien, 17)

Données relevées par Fred, calculs et observations de Claude (analyste quotidien), état au 30/11/2026.
Elles servent à concevoir la v0.2 (mode actif). Les puissances sont des **estimations**, pas des mesures.

## Installation

- **Chaudière** Chappée Sempra Progress C 42 (2002), 35–42 kW, brûleur fioul une allure 700 E, gicleur 0,85 GPH ≈ 3,85 L/h.
- **Régulation** Siemens/Landis en loi d'eau (sonde extérieure) : mode ☀️ (confort permanent), molette ☀️ à −2 depuis le 28/11, pente du chauffagiste (ne pas toucher). Boîtier d'ambiance sur AUTO, molette à fond sur +.
- **Commande** : un Shelly 1 Zigbee (`switch.commande_chaudiere`) autorise la chaudière, piloté par la « chaudière centrale » de Versatile Thermostat. Marche du brûleur lue sur la consommation de la prise (`binary_sensor.bruleur_chaudiere` ; les « marches » de quelques secondes sont le préchauffage du fioul, ignorées).
- **Radiateurs** en fonte (forte inertie), têtes Sonoff TRVZB pilotées en ouverture directe par 6 VTherm *over_climate*.
- **Eau de départ** : sonde SONOFF SNZB-02LD collée sur le tuyau de départ (depuis le 30/11, `sensor.capteur_eau_chaudiere`). Repère manuel : ≈ 61 °C au thermomètre de façade en fin de chauffe, 12 °C dehors, molette −2.
- **Salle de bain des enfants** : radiateur sans tête, ouvert en permanence. C'est un **bypass volontaire** (débit minimal quand toutes les vannes sont fermées) : ne jamais y mettre de tête. La salle de bain parentale n'est pas sur la chaudière (sèche-serviettes électrique).

## Pièces

| Pièce | Volume | Radiateur | Puissance estimée (eau ~60 °C) | Pertes estimées | Ce qu'on mesure |
|---|---|---|---|---|---|
| Cuisine | 24 m², 72 m³ | fonte 65×70 cm, 12 éléments | ≈ 0,6 kW | ≈ 30 W/°C (baie vitrée) | déperdition la plus forte (0,38 °C/h pour 10 °C), radiateur **juste** : pièce qui limite une baisse de la molette |
| Salle à manger | 26 m², 78 m³ | 2 × fonte 6 colonnes (≈ 30 éléments) | ≈ 2,1 kW | ≈ 25–35 W/°C | radiateurs ×3 à ×4 trop gros, énorme masse : montée lente (0,6 °C/h), inertie +0,7 °C |
| Salon | 15 m², 45 m³ | fonte 6 colonnes 145×70 cm (≈ 27 éléments) | ≈ 1,9 kW | ≈ 15–20 W/°C | radiateur ×5 à ×6 trop gros : +3 °C après 15 min à 20 % d'ouverture |
| Chambre Mélina | 17 m², 37 m³, 2e étage | fonte 3 colonnes 80×70 cm (≈ 15 éléments) | ≈ 0,75 kW | ≈ 18–25 W/°C | bout de circuit, montée lente (0,6 °C/h), plafonne sous 18 °C ; purgée le 29/11 (+0,8 °C/h après) |
| Chambre Esteban | — | — | — | — | inertie la plus forte : +1,6 °C après fermeture de la vanne |
| Chambre Fred et Sara | — | — | — | — | inertie +1,0 °C, déperdition faible (0,11) |

## Ce que l'observation a appris (29–30/11)

- Les marches courtes viennent de l'**aquastat** : 42 kW pour une seule pièce peu ouverte, la chaudière atteint sa température en 3–4 min et coupe. Le Shelly n'y peut rien tant qu'il est autorisé.
- Une **seule pièce à faible ouverture** (Mélina en éco, le salon par froid) suffit à rallumer toute la chaudière : c'est le premier cas à traiter en v0.2.
- Regrouper les pièces (chambres + cuisine à 5h15) donne de vraies marches longues.
- Le seuil de **puissance** de la chaudière centrale Versatile (10.6.6) n'allume pas la chaudière quand le seuil en nombre de pièces est à 0 : le regroupement doit se faire dans Chauffage Malin.
- **Piège Versatile 10.6** : un `climate.set_temperature` manuel n'est qu'une dérogation de 120 min, puis le preset revient. Pour changer une consigne durablement, modifier la valeur du preset (`number.<vtherm>_preset_eco_temp`).

## Repères de consommation

- Avant optimisation (22–27/11) : ≈ 25 démarrages/jour, 3,6 min par marche, ≈ 6,4 L/jour à ≈ 7 °C dehors.
- Saison 2025-26 (sans domotique) : ≈ 1000 L de novembre à fin mars, soit ≈ 0,65 L par degré-jour (base 18, estimation).
- Objectif : ≈ 0,55 L par degré-jour (−15 %).

## Circulateur

- Le circulateur tourne même quand le Shelly (autorisation chaudière, contact T1-T2) est coupé (constaté par Fred le 5/12/2026). Conséquences : une vanne ouverte reçoit l'eau encore chaude sans que le brûleur redémarre (chaleur résiduelle utilisable) ; la chaudière se refroidit aussi la nuit par le radiateur toujours ouvert de la salle de bain des enfants (eau à ≈ 19 °C au matin).
