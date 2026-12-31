# Extension Dynatrace « CUPS IPP » (`custom:cups-ipp`, v0.0.35)

## Objectif
L'extension supervise des **serveurs d'impression CUPS**, par exemple sous Solaris. Elle les interroge via le protocole **IPP**. Elle est écrite en Python (≥ 3.10) avec le SDK Dynatrace Extensions 2.0. Elle fonctionne en mode **local** (OneAgent) ou **distant** (ActiveGate), et demande Dynatrace 1.348.0 ou plus.

## Fonctionnement
- **Client IPP maison** ([ipp.py](cups_ipp/ipp.py)) : client IPP/1.1 sans dépendance externe, basé sur la bibliothèque standard. Il implémente trois opérations : `CUPS-Get-Printers`, `Get-Printer-Attributes` et `Get-Jobs`. Il décode les collections, dates, résolutions et plages. Il gère le HTTP ou HTTPS, la vérification TLS facultative et l'authentification Basic.
- **Cycle de collecte** ([\_\_main\_\_.py](cups_ipp/__main__.py)) : à chaque cycle, l'extension parcourt les serveurs configurés. Pour chacun, elle lit la liste des imprimantes (tous leurs attributs), les attributs globaux du serveur et les jobs non terminés. Elle regroupe ensuite les jobs par imprimante et par état.
- **Robustesse** : un serveur en échec n'empêche pas l'interrogation des autres. Si tous échouent, l'extension remonte un statut d'erreur (`GENERIC_ERROR`). Si seuls certains échouent, le statut est `OK` avec un message listant les échecs.

## Configuration
La configuration contient une liste de 1 à 100 serveurs. Pour chaque serveur, on renseigne :
- l'hôte, le port (631 par défaut) et un nom d'affichage facultatif ;
- le TLS et la vérification du certificat (activée par défaut) ;
- l'identifiant et le mot de passe (stocké comme secret) ;
- le délai d'attente (10 s par défaut, de 1 à 120 s) ;
- le nombre maximal de jobs lus par cycle (5 000 par défaut, jusqu'à 100 000) ;
- **Données simulées** (désactivé par défaut) : génère de fausses imprimantes, de faux jobs et de faux niveaux de consommables au lieu d'interroger le serveur (voir ci-dessous), ainsi que le nombre d'imprimantes simulées (5 par défaut, de 1 à 50).

### Données simulées
Lorsque l'option est activée, [mock.py](cups_ipp/mock.py) remplace les requêtes IPP. L'hôte, le port, le TLS et les identifiants ne servent pas à se connecter, et `cups.server.up` vaut toujours 1. Les données passent par le code de métriques habituel : on peut donc essayer toutes les métriques, dimensions, entités de topologie et alertes sans serveur CUPS. Le résultat est déterministe pour un nom de serveur et un moment donnés : les attributs des imprimantes restent fixes, l'état et les pannes changent au plus toutes les 5 minutes (certaines imprimantes s'arrêtent, signalent des erreurs ou des avertissements, ou accumulent des jobs en attente) et les consommables baissent lentement.

## Topologie
- Deux types d'entités : **serveur CUPS** (`cups:server`) et **imprimante CUPS** (`cups:printer`). Chaque imprimante est rattachée à son serveur par une relation `CHILD_OF`.
- Smartscape sur Grail reçoit les nœuds `EXT_CUPS_SERVER` et `EXT_CUPS_PRINTER`, que OpenPipeline extrait des métriques.
- Les clés `cups.printer.*` et les dimensions `cups.server` et `cups.printer` ne doivent pas être renommées, sinon les métriques se détachent de leurs nœuds.

## Métriques

### Serveur

| Métrique | Contenu |
|---|---|
| `cups.server.up` | 1 si le point d'accès IPP répond, 0 sinon. Cette valeur est publiée même en cas d'échec. |
| `cups.server.response_time` | Durée totale des trois requêtes, en ms |
| `cups.server.printers` | Nombre d'imprimantes |
| `cups.server.jobs.active` | Jobs non terminés |
| `cups.server.info` | Toujours 1, avec les attributs du serveur en dimensions `ipp.server.*` : version de CUPS, versions et fonctions IPP, jeux de caractères, langues, sécurité et authentification des URI, formats de document |

### Imprimante

| Métrique | Contenu |
|---|---|
| `cups.printer.state` | État IPP : 3 = inactive, 4 = en cours d'impression, 5 = arrêtée |
| `cups.printer.stopped` | 1 si l'imprimante est arrêtée |
| `cups.printer.accepting_jobs` | 1 si l'imprimante accepte des jobs |
| `cups.printer.queued_jobs` | Jobs en file d'attente |
| `cups.printer.jobs` | Nombre de jobs par état (`cups.job_state` : pending, held, processing, stopped), avec 0 pour les états absents |
| `cups.printer.oldest_pending_job_age` | Âge du plus ancien job en attente, en secondes |
| `cups.printer.errors` / `cups.printer.warnings` | 1 si `printer-state-reasons` contient un mot-clé `*-error` ou `*-warning` |
| `cups.printer.marker_level` | Niveau des consommables en %, par `cups.marker`. Les niveaux inconnus (négatifs) sont ignorés. |
| `cups.printer.info` | Toujours 1, avec les attributs IPP statiques en dimensions `ipp.printer.*`, dont la valeur brute de `printer-geo-location`. Pour une URI `geo:` WGS-84 valide, la latitude et la longitude sont également publiées comme dimensions `ipp.printer.geo.*` et propriétés de l'entité imprimante. |

Les attributs publiés en dimensions viennent d'une liste fixe dans [attributes.py](cups_ipp/attributes.py). Les listes sont jointes par des virgules. Les collections, valeurs binaires et valeurs vides sont écartées, et les valeurs sont tronquées à 200 caractères. Pour respecter la limite OpenPipeline de 32 champs par nœud, les propriétés `printer-dns-sd-name` et `printer-uri-supported` restent dans les dimensions de métriques mais ne sont pas copiées sur le nœud Smartscape ; les deux emplacements d'extraction sont réutilisés pour la latitude et la longitude dérivées. Les listes doivent rester alignées avec `metrics.pipeline.json`, ce que vérifie un test.

## Alertes prêtes à l'emploi
Les quatre alertes existent sous deux formes, une par type de tenant Dynatrace : des règles d'alerte **classiques** (`alerts:` dans [extension.yaml](extension/extension.yaml), fichiers JSON dans [extension/alerts/](extension/alerts/)) et des modèles d'alerte **plateforme** (`alertTemplates:`, une requête DQL avec un détecteur d'anomalies). Les deux utilisent les mêmes métriques, seuils et libellés. Les quatre alertes utilisent un seuil statique et se déclenchent après 3 échantillons en infraction sur une fenêtre de 5. Chacune produit un événement rattaché à l'entité concernée (serveur ou imprimante Smartscape) : `AVAILABILITY_EVENT` pour les deux alertes de disponibilité, `RESOURCE_CONTENTION_EVENT` pour la file bloquée et le niveau d'encre bas.

1. **CUPS printer stopped** (`AVAILABILITY_EVENT`) : `cups.printer.stopped` supérieur à 0.
2. **CUPS print queue stuck** (`RESOURCE_CONTENTION_EVENT`) : plus ancien job en attente depuis plus de 900 s (15 min).
3. **CUPS printer low on ink** (`RESOURCE_CONTENTION_EVENT`) : `cups.printer.marker_level` inférieur à 10 % pour un consommable (une alerte par `cups.marker`).
4. **CUPS server unreachable** (`AVAILABILITY_EVENT`) : `cups.server.up` inférieur à 1, y compris en cas d'absence de données.

Les règles classiques sont `printer-stopped.json`, `print-queue-stuck.json`, `printer-low-ink.json` et `server-unreachable.json`. Elles utilisent les sévérités `AVAILABILITY` et `RESOURCE_CONTENTION` et sont rattachées à l'entité `dt.entity.cups:printer` ou `dt.entity.cups:server`. Leurs unités sont `UNSPECIFIED` (arrêt, disponibilité), `SECOND` (âge de la file) et `PERCENT` (niveau de consommable). Tout changement de seuil doit être fait dans les deux formes.

## Contenus Dynatrace fournis
- **Tableaux de bord** : le tableau de bord classique `overview_dashboard.json` et le document plateforme « CUPS IPP Metrics Overview ». Le tableau de bord classique reprend la structure du document (compteurs et jobs actifs, une section serveur, une section imprimante avec le tableau des imprimantes, les jobs par état, l'âge du plus ancien job et les niveaux de consommables). Il n'a ni graphe de topologie, ni carte des imprimantes, ni variables, ni liens, ni coloration des états, qui demandent DQL et Smartscape.
- **Alertes** : 4 règles d'alerte classiques et 4 modèles d'alerte plateforme (voir ci-dessus).
- **Écrans** (6) : inventaire par catégorie, inventaire de l'extension, inventaires des serveurs et des imprimantes, pages de détail du serveur et de l'imprimante.
- **OpenPipeline** : une source et un pipeline pour les métriques, qui alimentent Smartscape.

### Captures d'écran
**Inventaire des serveurs CUPS et détail d'un serveur**

![Inventaire des serveurs CUPS et détail d'un serveur](screenshots/CUPS-SERVER-inventory.png)

**Inventaire des imprimantes CUPS**

![Inventaire des imprimantes CUPS](screenshots/CUPS-PRINTER-inventory.png)

**Tableau de bord CUPS IPP Metrics Overview**

![Tableau de bord CUPS IPP Metrics Overview](screenshots/dashboard_cups-ipp-metrics-overview.png)

## Tests
Les tests sont dans [tests/test_ipp.py](tests/test_ipp.py) et [tests/test_mock.py](tests/test_mock.py). Pour les lancer, depuis la racine du projet :

```
python -m unittest discover -s tests
```

### Ce qui est couvert
- **Construction des requêtes** : l'en-tête IPP et le tag de fin sont vérifiés.
- **Analyse des réponses** : une imprimante avec état, acceptation des jobs, `printer-state-reasons` multivaluée et marqueurs. Une collection `media-col` est correctement écartée.
- **Types spéciaux** : collections imbriquées, date-heure, résolution (`600x600dpi`) et plage (`1-99`).
- **`info_dimensions`** : seuls les attributs autorisés sont retenus. Les listes sont jointes par des virgules, les booléens sont mis en minuscules, et les collections et attributs non autorisés sont ignorés.
- **Géolocalisation** : `printer_geo_dimensions` n'accepte que les URI `geo:` WGS-84 valides (latitude et longitude dans les bornes, `crs=wgs84` uniquement).
- **Cohérence avec OpenPipeline** : [attributes.py](cups_ipp/attributes.py) et `metrics.pipeline.json` extraient exactement les mêmes champs `ipp.printer.*` et `ipp.server.*`. Le test vérifie aussi la limite de 32 champs par nœud.
- **Client contre faux serveur HTTP** : `get_printers` et `get_jobs` sont testés de bout en bout sur un serveur local.

### Ce qui n'est pas couvert
- La logique de métriques de `_poll` : agrégation des jobs par imprimante, calcul de l'âge du plus ancien job, erreurs et avertissements, niveaux de consommables.
- La gestion des statuts de `query` : erreur totale ou partielle.
- L'authentification, le TLS et les erreurs HTTP du client.
- `get_server_attributes`.

## Points d'attention
- **Délai d'attente par requête** : le délai configuré s'applique à chaque requête, pas à l'ensemble du cycle. La durée totale peut donc atteindre environ trois fois cette valeur.
- **Plafond de jobs** : `max_jobs` limite le nombre de jobs lus. Au-delà, `cups.server.jobs.active` et les compteurs par imprimante sont sous-estimés.
- **Nom d'affichage** : le nom d'affichage (sinon l'hôte) devient la dimension `cups.server`. Le renommer crée donc de nouvelles entités.
