# HANDOFF — Plateforme GOOD ENGINEERS (Forage · Mine · Portail)

> Document de passation pour continuer le développement (Claude Code ou autre).
> Dernière mise à jour : 2026-10-18.

## 1. Vue d'ensemble

SaaS multi-tenant pour sociétés minières, composé de **3 applications** déployées
sur un **Coolify auto-hébergé** (VPS Contabo).

| App | Rôle | Stack | Dépôt GitHub | URL publique |
|-----|------|-------|--------------|--------------|
| **Forage** | Forage / drilling | Node/Express + SQLite | `donaldulrich90-ctrl/DRILLING-GE` | https://gedrilling.faeststore.com |
| **Mine** | Mining | Django + SQLite/JSON par tenant | `donaldulrich90-ctrl/GEMINING-1` | https://gemining.faeststore.com |
| **Portail** | Console client consolidée + personnel | Django (ORM + migrations) | `donaldulrich90-ctrl/good-engineers-portail` | https://geportail.faeststore.com |

Propriétaire GitHub : **donaldulrich90-ctrl**. Branche par défaut : **main**.

## 2. Déploiement (Coolify)

- **Coolify** : `http://37.60.243.107:8000` (auto-hébergé sur le VPS). Projet **« My first project »**, environnement **production**.
- **UUID des applications** :
  - Forage (gedrilling) : `c1bc2nr5yjnrzkv7f0o6iydk`
  - Mine (gemining) : `b5pfvomd4fen3xg20w6k1md8`
  - Portail (geportail) : `fqo7r7pdaoubpdague25hznq`
- **Déployer** = bouton **Redeploy** sur la page de l'app → Coolify récupère le dernier `main` et reconstruit l'image. **Un seul build à la fois.**
- **Portail** : `migrate` + `collectstatic` au démarrage (Dockerfile) ; base SQLite persistante sur volume `/app/data/portail.db`. Les migrations Django s'appliquent donc automatiquement au redéploiement.
- **Forage/Mine** : données persistantes via volumes (uploads, `GE_DATA_ROOT`, bases SQLite par tenant).

### Pièges opérationnels connus
- La session Coolify du navigateur **expire** → se reconnecter.
- Le site en **HTTP sur IP** demande une **ré-autorisation** d'accès dans le navigateur.
- Si Coolify ne répond pas (`ERR_CONNECTION_TIMED_OUT`) : **redémarrer le VPS** depuis Contabo (les apps publiques peuvent rester up même si le panneau :8000 est down).
- Le pont vers le PC (contrôle du navigateur) peut se couper ; les builds Coolify se terminent côté serveur indépendamment.

## 3. Workflow de développement

1. `git checkout main && git fetch origin main && git reset --hard origin/main`
2. `git checkout -b feat/xxx`
3. Coder, **valider la syntaxe** (`node -c` pour Forage ; `python3 -m py_compile` pour Django ; vérifier l'équilibre des balises de templates).
4. Commit + push.
5. **Ouvrir la PR via l'API REST** (le GraphQL est bloqué dans ces sessions) :
   `gh api -X POST repos/OWNER/REPO/pulls -f title=... -f head=feat/xxx -f base=main -f body=...`
6. **Squash-merge** : `gh api -X PUT repos/OWNER/REPO/pulls/N/merge -f merge_method=squash`
7. **Redeploy** l'app concernée dans Coolify.

## 4. Architecture — points clés

### Forage (Node/Express, SQLite)
- Modules de routes : `require('./routes/X')(app, { db, getEnterpriseId })` dans `server.js`.
- Multi-tenant : `getEnterpriseId(req)` (en-tête `X-Enterprise-Id`). Rôles via `req.auth`.
- Uploads : `multer` → `/uploads/...` (servi en statique).
- **SPA** : `plateforme-forage.html` (~23 000 lignes, fichier unique). Appels API via la fonction globale **`apiRequest(endpoint, method, data)`** (de `api-client.js`) qui préfixe `/api` et ajoute `X-Enterprise-Id`. Aussi `window.API.*`.
  - Un onglet = un bouton nav `showMainView('x')` + un `<div id="mainView-x">` + `'x'` dans le tableau `views` + un cas dans `renderView`.
  - Valider tout le JS inline : extraire les `<script>` sans `src` et `node -c`.
- **API service** (pour le Portail) : `ge-metrics.js`, protégée par en-tête `X-Service-Key`, accès DB via `getDb()`.

### Mine (Django)
- Données par tenant : `core.storage.load_tenant_json/save_tenant_json` (JSON) et `core.db.get_connection(tenant)` (SQLite, `row_factory=Row`).
- Onglets : `core/permissions.py` → `TABS` (clé, label, permission, slug) ; `webcore/views.py` → `_VIEW_BY_SLUG` + `tab_view` ; nav via `context_processors.py`.
- **Règle critique** : les templates Django **refusent les variables/clés commençant par `_`** (provoque un 500). Ne jamais nommer une clé de contexte ou de dict `_xxx`.
- **API service** : `webcore/ge_service_views.py`, en-tête `X-Service-Key`, routes `api/service/...`.

### Portail (Django ORM + migrations)
- Modèles : `Entreprise`, `Profil`, `Employe`, `Pointage`, `RapportCommentaire`, `JetonConsomme` (`portal/models.py`).
- Consomme Forage/Mine via `settings.FORAGE_BASE_URL` / `settings.MINE_BASE_URL` + en-tête `X-Service-Key` (`portal/services.py` → `fetch_*`).
- SSO vers les apps : `portal/sso.py` (`mint_token`).
- Migrations dans `portal/migrations/` (dernière : `0006_employe_empreinte`).

## 5. Fonctionnalités livrées (cette série de travaux)

- **Logo de l'entreprise abonnée** (Forage/Mine/Portail) : téléversement + affichage page d'accueil/sidebar. (Forage utilise `companyLogo` ou `enterprises.logo` ; Mine `branding.json` ; Portail `Entreprise.logo` data-URI.)
- **Sous-traitants & location de machines** (Forage + Mine, consolidé Portail) :
  - Tables/stores : sous-traitants, machines louées (tarif + unité heure/jour/mètre/forfait), relevé d'usage mensuel, back-charges.
  - **Paiement mensuel = tarif × usage réel − back-charges** ; back-charges imputables **au sous-traitant** ou **à l'entreprise**, avec **justificatif joint** ; **bénéfice net**.
  - Forage : `routes/soustraitants.js`. Mine : `webcore/views.py` (`soustraitants_view`, JSON par tenant) + `templates/soustraitants.html`.
  - API service : `/api/service/soustraitants` (Forage) et `/api/service/soustraitants/` (Mine) → vue consolidée Portail (`portal/views.py:soustraitants_view`, `portal/templates/portal/soustraitants.html`).
- **Heures des engins** (Mine, onglet `heures-engins`, `core/heures_engins.py`) : reprise d'un tableau Excel « mois × engins » (ou collé), création des dumpers absents, contrat à l'heure (taux par engin et par année). Table `heures_engins` séparée : aucun poste créé, H-mètres inchangés ; un mois ne compte jamais deux fois.
- **Allocation machine → sous-traitant propriétaire** :
  - Forage : colonne `drills.subcontractorId` + endpoint ciblé `PUT /api/drills/:id/subcontractor` + onglet « Allocation foreuses » + champ au formulaire de création.
  - Mine : `machine_owners.json` par tenant + onglet « Allocation machines ».
- **Personnel par équipe & rotation + matricules auto** (Portail) : `Entreprise.matricule_prefix/seq`, `equipes`, `rotations` ; `Employe.equipe/rotation` ; génération matricule `PREFIXE-0001`. Migration `0005`.
- **Postes miniers complets** : `Employe.POSTES_SUGGERES` élargi (direction, géologie, topo, opérations, forage/minage, traitement, labo, maintenance, HSE, logistique, sécurité, support).
- **Biométrie — base posée** (Portail) : `Employe.empreinte_template` (gabarit), `empreinte_doigt`, `empreinte_enrolee` ; actions POST `empreinte_save` / `empreinte_reset` ; colonne « Empreinte » dans Personnel. Migration `0006`. **La capture n'est pas encore branchée** (voir §6).

- **Production par voyage** (onglet « 🚚 PRODUCTION », ciel ouvert, `core/production.py`, `templates/production.html`) :
  - Enregistrement de base = voyage / lot de voyages d'un camion sur un poste : provenance, matériau (classe **minerai / stérile**), destination, camion, engin de chargement, teneur (g/t).
  - **Tonnes comptées une seule fois, sur les camions** (l'engin de chargement est renseigné, jamais additionné).
  - Tonnage : pesée > voyages × **facteur de charge** (t/voyage par camion et matériau) > voyages × capacité nominale (signalé).
  - BCM = t ÷ densité du matériau, **uniquement si la densité est configurée**. Teneur moyenne pondérée et onces contenues sur le minerai à teneur connue. Ratio de découverture = stérile ÷ minerai.
  - Table SQLite `voyages` (créée à la volée) + `production_config.json` (matériaux, densités, facteurs, listes provenances/destinations).
  - Option : compter chaque chargement validé (onglet Validation) comme un voyage (désactivée par défaut, pour éviter le double comptage).
  - **Planification** : le réel vient désormais des voyages (sinon des saisies par engin, avec avertissement de double comptage). Corrige aussi un bug : `get_connection` était appelé sans `with`, le réel était toujours vide.

- **Modèle de temps & indicateurs flotte** (`core/kpi.py`, onglet « 🔄 CYCLES » devenu « Performance de la flotte », bloc « Mois en cours » du Dashboard) :
  - Calcul sur les **saisies datées** uniquement : heures de marche (`manual_entries`), arrêts (`shift_incidents`), tonnes (voyages, sinon saisies par engin).
  - Calendrier = 24 h × jours planifiés − pannes/arrêts non programmés − maintenance programmée = disponible − attentes − non justifié = marche.
  - Dispo méca = disponible ÷ calendrier ; **UoA = marche ÷ disponible** ; EU = marche ÷ calendrier ; MTBF / MTTR ; t/h par engin.
  - **Engins planifiés par mois** (`engins_planifies.json`, formulaire dans Performance). Mois sans liste ⇒ toute la flotte, signalé. Les heures d'engins non planifiés sont affichées « hors plan » et exclues de l'UoA.
  - Le Dashboard n'appelle plus « disponibilité » la part d'engins au statut Active : c'est l'« état actuel ».

- **Plan mensuel & suivi réel / plan** (`core/plan_mensuel.py`, haut de l'onglet « 🗓️ PLAN. ») :
  - Un plan par mois (`plan_mensuel.json`) : minerai, stérile, teneur, tonnes traitées, heures de marche, dispo et UoA cibles ; total, ratio et onces contenues calculés.
  - Engins planifiés du mois saisis au même endroit (même fichier que l'onglet Performance).
  - Suivi : réel (voyages + modèle de temps) contre plan à date (linéaire), projection fin de mois, semaines dimanche → samedi coupées au mois (semaine en cours au prorata des jours écoulés).
  - L'ancien plan en tonnes totales reste en dessous (« Plan long terme »).

- **Stocks, usine & réconciliation** (`core/usine.py`, onglet « 🏭 USINE », ciel ouvert + souterrain) :
  - Stocks = destinations des voyages de minerai ; entrées (voyages), sorties (alimentation usine), ajustements (levé topo) ; teneur au coût moyen, une sortie part à la teneur courante.
  - Usine par poste : tonnes, stock d'origine, teneur en tête (labo), résidus, heures de marche / arrêt → teneur en tête pondérée, récupération métallurgique, débit, dispo usine.
  - Coulées : poids brut × titre (‰) = or fin, onces coulées.
  - Réconciliation du mois : onces sorties des stocks selon la mine, onces alimentées selon l'usine, **facteur mine → usine** (teneur labo ÷ teneur mine sur les mêmes postes), récupération globale.
  - Tables SQLite `usine_postes`, `coulees`, `stock_ajustements`. Tonnes traitées réelles reprises dans le plan mensuel ; bloc Usine au Dashboard.
  - `TYPE_SPECIFIC_SLUGS` accepte désormais un tuple de types de mine.

- **Rentabilité** (`core/finance_mine.py`, onglet « 💹 RENTABILITÉ », permission finance) — un mode par entreprise (`finance_mine.json`) :
  - **Propriétaire** : ventes d'or réelles (oz × prix réalisé × taux), coût cash / once, **AISC / once** (cash + G&A + redevances + investissement de maintien), marge.
  - **Sous-traitant** : attachement = Σ tarif × quantité réelle (t minerai / stérile / totales, BCM si densités, heures H-mètre, forfait) ; marge, prix vs coût par tonne.
  - Coûts saisis par mois et catégorie (FCFA, tables `couts_mine`, `ventes_or`) ; carburant repris des ravitaillements si non saisi. Coûts unitaires : par t déplacée, t minerai, BCM, t traitée.
  - Finance (ancien onglet) : `collect_fuel_expenses` ne compte plus deux fois le gasoil (ravitaillements + consommation par poste) ; bandeau signalant que les revenus de contrat y sont des estimations.

- **Sécurité** (`core/securite.py`, onglet SST enrichi) : événements classés (décès, LTI, RWI, MTI, premiers soins, presqu'accident, dégât matériel, environnement) avec cause, action corrective, responsable, échéance, clôture ; heures travaillées par mois ; **LTIFR / TRIFR / taux de gravité** (mois et 12 mois glissants), jours sans LTI ; **permis de travail** (types, validité, clôture / annulation, alerte permis expiré non clos). Tables `evenements_securite`, `heures_travaillees`, `permis_travail`.
- **Registre des explosifs** (`core/explosifs.py`, onglet « 🧨 EXPLOSIFS », permission sst, tous types de mine) : réceptions, sorties (rattachées à un tir), retours, destructions, ajustements ; stock et solde courant ; seuils d'alerte ; refus d'une sortie au-delà du stock ; pas de suppression (registre réglementaire, correction par mouvement inverse). Tirs : consommé (sorties − retours) contre charge prévue, facteur de poudre kg/BCM, détonateurs. Tables `explosifs_mouvements`, `tirs`.

- **Réseau mine ↔ sous-traitants** (`core/reseau.py`, onglet « 🤝 RÉSEAU ») :
  - Profil d'entreprise `storage.tenant_profil()` : « mine » ou « sous_traitant » (registre `profil`, sinon mode Rentabilité). En sous-traitant, les onglets Usine et Réseau sont masqués (`HIDDEN_FOR_SOUS_TRAITANT`), ainsi que teneur / onces / tonnes traitées du plan mensuel.
  - Une mine (admin) crée l'espace d'un sous-traitant + son compte administrateur : registre `parent_tid`, `profil=sous_traitant`, `sponsored=True`, même type de mine ; mode Rentabilité « sous-traitant » par défaut.
  - **Abonnement parrainé** : `is_tenant_billing_ok(sous-traitant)` = rattachement actif ET abonnement de la mine valide. La mine peut suspendre / réactiver l'accès.
  - La mine reçoit en lecture seule, par mois : production (minerai, stérile, voyages, jour par jour), heures, dispo, UoA, pannes, sécurité (LTI, jours sans LTI, permis expirés), explosifs consommés, attachement (tarifs du sous-traitant × quantités réelles). Une mine ne voit que ses sous-traitants ; un sous-traitant ne voit rien d'autre que ses données.
  - Dashboard : bandeau « Sous-traitant de … » ou nombre de sous-traitants ; console Gestionnaire : colonne « Sous-traitant de ».
  - **Forfaits paramétrables** (console Gestionnaire › « Forfaits & nombre de sous-traitants », réglage plateforme `settings.platform.forfaits` dans app_database.json) : ajouter / renommer / supprimer un forfait et fixer son quota ; un renommage est reporté sur les entreprises ; forfait inconnu ⇒ quota le plus restrictif. Les listes « Plan » de la console suivent ces forfaits.
  - **Quota de sous-traitants actifs** (`reseau.QUOTA_PAR_PLAN`) : free 1, standard 3, premium illimité ; ajustable par entreprise dans la console (champ `max_sous_traitants` : nombre, -1 = illimité, auto = selon le plan). Création et réactivation refusées au-delà ; un sous-traitant suspendu libère sa place.

- **Gestion du carburant** (`core/carburant_gestion.py`, onglet « ⛽ CARBURANT » réécrit ; les anciens pleins `fuel_logs` restent en base) — 3 modes (`carburant_config.json`) :
  - **cuve_mine** (grande mine, pétroliers) : livraisons avec BL, volume à 15 °C (V × [1 − β(T − 15)], β paramétrable), écart BL / mesuré, cuves et jaugeages, réconciliation (ouverture + entrées − sorties vs jauge de clôture, jaugeage en début de journée), coût des sorties au CMUP, carburant distribué aux sous-traitants.
  - **fourni_par_mine** (sous-traitant) : allocation = norme (L/h ou L/t) × activité ; surconsommation = reçu − allocation ; retenue = surconsommation × prix de refacturation, ligne négative automatique dans l'attachement.
  - **achat_propre** (sous-traitant) : prix moyen payé ; ajustement d'indexation = attachement × part carburant × (prix − prix de base) ÷ prix de base, ligne automatique dans l'attachement.
  - Commun : L/h et L/t par engin vs référence L/h. Rentabilité reprend le coût carburant selon le mode (CMUP, achats, ou 0 si fourni par la mine).

### Nouvelle interface (essai) + cours de l'or réel
- **Interface v2 en essai**, activée par l'utilisateur lui-même (cookie `ge_ui=v2`) : bouton « Nouvelle interface » dans l'en-tête actuel, et « Revenir à l'ancienne interface » en bas du nouveau menu. Sans le cookie, rien ne change.
- v2 = en-tête compact d'une ligne (logo, entreprise, pastille Marché, notifications, voix, jour/nuit, utilisateur, déconnexion) + **menu latéral groupé** (`core/navigation.py`, `NAV_GROUPS`, libellés complets ; un onglet non classé va dans « Autres », les droits restent ceux d'`authorized_tabs`) + recherche de module ; sur téléphone, menu ☰ coulissant.
- **Panneau Marché** (clic sur la pastille) : cours de l'or (once/gramme, $ et F), taux du jour, convertisseur, lien vers Marché de l'or.
- **Cours de l'or : plus jamais de valeur inventée.** L'ancienne source (`api.metals.live`) ne répondait plus et l'app affichait 2000 $ codé en dur marqué « live ». Désormais : sources `gold-api.com` puis `goldprice.org` ; dernier cours réel mémorisé (`platform setting market_gold_last`) affiché « NON À JOUR » avec sa date ; sinon « INDISPONIBLE ». Taux de change : statut live / stale / fallback affiché.
- Prochaine étape après validation : passer v2 par défaut, tableau de bord 3 niveaux, mode Saisie de poste, rapports.

### Pointage par empreinte digitale (pointeuses ZKTeco)
- Onglet **Pointage** (`app/pointage/`, perm `rh`, menu Ressources) : feuille de présence du jour (arrivée, départ, heures, statut, retard, mode de vérification), pointages non rattachés, récapitulatif de période + export CSV, corrections manuelles tracées (motif + auteur), numéros pointeuse des employés, déclaration des pointeuses, horaires de prise de poste.
- **Protocole ADMS / PUSH** : `webcore/iclock_views.py`, URL `/iclock/cdata`, `/iclock/getrequest`, `/iclock/devicecmd` (public, sans CSRF, `_PUBLIC_PREFIXES` += `/iclock/`). La pointeuse s'identifie par son SN.
- Registre plateforme `DATA_ROOT/pointeuses.db` (devices SN → tenant, pointeuses inconnues, pointages en attente). Pointeuse non déclarée : pointages gardés en attente puis importés à la déclaration. Un SN ne peut appartenir qu'à une entreprise.
- Données entreprise : tables `pointages` (UNIQUE sn+pin+horodatage) et `pointeuse_users` (noms seulement). **Aucun gabarit d'empreinte n'est stocké** (lignes « FP » ignorées).
- Employé ↔ PIN : champ `pin` de l'employé (staff.json), sinon nombre du matricule (MAT-1001 → 1001).
- Calcul : entrée → sortie ≤ 16 h, poste de nuit sur le jour d'arrivée, doublons < 2 min ignorés, sortie manquante = aucune heure comptée. Semaine dimanche → samedi, heures au-delà de 40 h indicatives.
- **À vérifier au branchement de la première pointeuse** : HTTPS 443 (sinon prévoir dans Coolify une route HTTP sans redirection pour `/iclock/`) ; firmwares récents « PUSH 2.x » (`/iclock/registry`) : l'endpoint répond « OK », à tester sur le modèle réel.

### Packs Mine / Sous-traitant, invitations, multi-mines
- **Type de compte** choisi par le Gestionnaire à la création (console) : « Mine » ou « Sous-traitant indépendant » (registre `profil`), modifiable dans « Modifier une entreprise ». Un sous-traitant parrainé reste sous-traitant.
- **Forfaits en deux familles** (`reseau.forfaits(famille)`) : *Pack Mine* (quota de sous-traitants actifs) et *Pack Sous-traitant* (sans quota). Le plan choisi doit appartenir à la famille du type de compte. `sous-traitant parrainé` est réservé.
- **Invitation par code** (`invitations_st` en réglage plateforme) : la mine crée un code (7 jours, usage unique) dans Réseau ; le sous-traitant indépendant le saisit dans son onglet Réseau (désormais visible pour un sous-traitant : « Mes mines clientes »). Il garde son espace, son historique et son abonnement. Compte dans le quota de la mine.
- **Plusieurs mines par sous-traitant** : registre `liens` [{parent, actif, engins, depuis}] en plus de `parent_tid` (parrainé). Pour chaque mine, le sous-traitant choisit les engins partagés (None = tous). Partage partiel → la mine reçoit production + heures de ces engins seulement (filtre `engins` dans `production.summary` et `kpi.fleet_kpis`), pas sécurité/explosifs/attachement.
- Suspension côté mine : parrainé → accès du sous-traitant suspendu ; invité → seule la transmission est suspendue. « Détacher » (mine) / « Quitter » (sous-traitant) pour les invités.

### Fondations (fiabilité)
- **Tests dans le dépôt** : `python tests/run_all.py` (chaque test dans son processus). Tests métier sans Django + `tests/test_pages.py` (toutes les pages, 2 comptes mine/sous-traitant, ancienne et nouvelle interface, console, sauvegarde, pointeuse, invitation) quand Django est installé. **Lancés automatiquement sur chaque PR** (GitHub Actions `.github/workflows/tests.yml`) : ne pas fusionner si rouge.
- **Registre protégé** : toute écriture de `app_database.json` passe par `storage.update_database(fn)` (verrou fichier `fcntl` + relecture sous verrou). Avant : 53 modifications perdues sur 80 en écriture simultanée (test `test_concurrence.py`) ; après : 0. Cache du cours de l'or déplacé dans `market_cache.json`.
- **Sauvegardes automatiques** (`core/sauvegarde.py`) : une archive par jour (première requête après 2 h), copies SQLite cohérentes, 14 gardées dans `/data/backups`. Console : « Sauvegarder maintenant » (en arrière-plan) + téléchargement. Commande : `python manage.py sauvegarder`.
- **Dropbox** (`core/dropbox_dest.py`) : destination prioritaire si connectée (S3 prioritaire si les deux). App Dropbox « App folder » (permissions files.content.write/read, files.metadata.read), redirect URI `https://<domaine>/console/dropbox/retour`. Variables Coolify `GE_DROPBOX_APP_KEY`, `GE_DROPBOX_APP_SECRET` (+ `GE_BACKUP_PASSPHRASE`), puis Console › « Connecter Dropbox » (OAuth, jeton de rafraîchissement dans `DATA_ROOT/dropbox_token.json`, droits 600, exclu des archives). Archives chiffrées dans `Applications/<app>/gemining/`, vérifiées (taille), purgées après 30 jours ; envoi par morceaux au-delà de 140 Mo.
- **Copie hors serveur** (`core/sauvegarde_externe.py`) : chaque archive est **chiffrée** (AES-256-GCM, clé scrypt) puis envoyée vers un stockage compatible S3 (Backblaze B2 conseillé : 10 Go gratuits), vérifiée, et les copies de plus de 30 jours sont purgées. Variables Coolify : `GE_BACKUP_S3_ENDPOINT`, `GE_BACKUP_S3_BUCKET`, `GE_BACKUP_S3_KEY_ID`, `GE_BACKUP_S3_SECRET`, `GE_BACKUP_PASSPHRASE` (≥ 16 car.), facultatives `GE_BACKUP_S3_PREFIX`, `GE_BACKUP_S3_GARDER_JOURS`. Sans phrase : aucun envoi. Déchiffrer : `python outils/dechiffrer_sauvegarde.py fichier.gebk`. Bucket B2 : réglage de cycle de vie « garder seulement la dernière version ».
- **Plus d'employés fictifs** à la création d'un espace (RH vide).
- **Aucun mot de passe dans le code** : base vide → seul `gestionnaire` est créé, avec `MINE_ADMIN_PASSWORD` ou un mot de passe aléatoire affiché une fois dans les journaux. Accès perdu : mettre le nouveau mot de passe dans `RESET_MINE_ADMIN`, redéployer, puis retirer la variable. ⚠️ Les bases créées avant le 29/12/2026 peuvent encore contenir les anciens comptes `admin`, `gestionnaire`, `rh`, `visiteur` avec leur mot de passe public : à changer ou supprimer.

### Hors ligne (coupures de quelques heures)
- **Service worker** `static/js/sw.js` servi à `/sw.js` (portée « / ») + manifeste `/manifest.webmanifest` (application installable sur téléphone, icônes `img/ge-icon-*.png`).
- Lecture : chaque page visitée est enregistrée sur l'appareil ; les pages du menu sont préchargées en arrière-plan (au plus 1 fois/heure). Sans réseau (ou après 10 s sur réseau lent) : dernière version avec bandeau « Hors ligne · page enregistrée le … » ; page non enregistrée → liste des pages disponibles.
- Écriture : un formulaire envoyé sans réseau est gardé tel quel (IndexedDB `ge-offline`) et renvoyé automatiquement au retour du réseau, dans l'ordre (`static/js/offline.js`). Bandeau « N saisies en attente » avec liste, envoi manuel, abandon. Saisies d'un autre compte : envoyées seulement à sa reconnexion.
- **Anti double saisie** : chaque POST porte `_ge_idem` (ajouté par offline.js) ; `webcore.hors_ligne.IdempotenceMiddleware` ignore une clé déjà traitée (303 + `X-GE-Duplicate`), clés gardées 30 jours (`DATA_ROOT/idempotence.db`).
- Pages de l'ancienne session effacées de l'appareil à l'affichage de la page de connexion. Jamais en cache/file : connexion, déconnexion, pointeuses, API, téléchargements de sauvegarde, exports.
- Limites : impossible de se connecter sans réseau (il faut une session ouverte) ; les chiffres calculés (tableau de bord, rapports) ne reflètent les saisies hors ligne qu'après leur envoi. Pour des sites sans Internet plusieurs jours : prévoir un serveur local sur site.

## 6. À FAIRE (prochaines étapes)

### 6.1 Empreinte digitale — pointage biométrique (PRIORITÉ, en cours)
- **Matériel retenu** : lecteur USB **DigitalPersona U.are.U 4500** (pas encore acheté au 2026-10-18).
- **Prérequis PC de pointage** : pilote du lecteur + **DigitalPersona Lite Client** (agent local gratuit qui expose le lecteur au navigateur).
- **À construire (et à TESTER lecteur branché)** :
  1. **Enrôlement** : bouton « Capturer l'empreinte » dans la fiche employé (Portail Personnel) → via le WebSDK DigitalPersona (`@digitalpersona/devices`), capturer le gabarit (FMD) → `POST action=empreinte_save` (déjà prêt) qui stocke dans `Employe.empreinte_template` et met `empreinte_enrolee=True`. **Chiffrer le gabarit au repos** (champ prévu « chiffré » — ajouter le chiffrement, clé via settings/env).
  2. **Pointage par empreinte** : page de pointage → capture → **identification (1:N)** ou **vérification (1:1)**. ⚠️ **Le matching ne se fait pas dans le navigateur** : prévoir un moteur côté serveur (SDK serveur DigitalPersona — orienté Windows — ou **SourceAFIS** open-source sur image d'empreinte). À valider sur le vrai lecteur. Enregistrer le pointage (`Pointage`) sur correspondance.
- **Important** : ne pas livrer de code de capture non testé (risque de casser la page Personnel). Brancher la capture **uniquement** une fois le lecteur disponible, en testant via le pont sur le PC.

### 6.2 Backlog (demandes plus anciennes à traiter)
- **Facture** : tenir compte du **contrat lié** et des **entrées d'ingénierie** (désignation + métrage foré), le tout **« en un seul bloc »**.
- **SST / HSE** : module non fonctionnel → le **mettre sur le Portail**, partagé entre Mine et Forage.
- **Assignement des foreuses aux contrats** : instable → fiabiliser.

## 7. Divers utiles
- Comptes de service / clés : `X-Service-Key` (dans les settings de chaque app + `settings.SERVICE_API_KEY` du Portail). Ne pas committer de secrets.
- FCFA (XOF) partout pour les montants.
- Attribution des commits (convention de ces sessions) :
  `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`

## 8. Automatiser le déploiement (pour Claude Code / CLI)

Claude Code peut **committer, pousser, ouvrir une PR et la fusionner** sans souci.
Pour le **déploiement**, Coolify n'a pas de « bouton » en CLI, mais 3 options :

### Option A — Auto-déploiement au push (recommandé)
Chaque push sur `main` redéploie automatiquement. À configurer **une fois par app** :
1. Dans Coolify : app → **Webhooks** → section **Manual Git Webhooks → GitHub**.
   - **Payload URL** (identique pour toutes les apps) : `http://37.60.243.107:8000/webhooks/source/github/events/manual`
   - **Secret** : le « GitHub Webhook Secret » affiché pour CETTE app (cliquer sur l'œil pour le révéler). Il est **propre à chaque app**.
2. Sur GitHub : dépôt → **Settings → Webhooks → Add webhook** :
   - Payload URL = l'URL ci-dessus
   - Content type = `application/json`
   - Secret = le secret de l'app
   - Events = **Just the push event**
3. Désormais `git push origin main` redéploie l'app. (GitHub doit pouvoir joindre `37.60.243.107:8000` — c'est public, donc OK.)

> Astuce : le bouton **« Webhook Configuration on GitHub »** dans Coolify ouvre la page GitHub pré-remplie.

### Option B — API de déploiement Coolify (déclenchement explicite)
Créer un **token API Coolify** (Coolify → Keys & Tokens / Security → API Tokens), puis :
```
curl "http://37.60.243.107:8000/api/v1/deploy?uuid=<APP_UUID>&force=false" \
     -H "Authorization: Bearer <COOLIFY_API_TOKEN>"
```
UUID des apps :
- Forage (gedrilling) : `c1bc2nr5yjnrzkv7f0o6iydk`
- Mine (gemining) : `b5pfvomd4fen3xg20w6k1md8`
- Portail (geportail) : `fqo7r7pdaoubpdague25hznq`

### Option C — Webhook de déploiement (auth requise)
L'app expose aussi une URL « Deploy Webhook (auth required) » (`/api/v1/deploy?uuid=...`),
à appeler avec le même token Bearer que l'option B.

### Conditions
- La machine qui exécute Claude Code (ou GitHub pour l'option A) doit pouvoir **joindre `37.60.243.107:8000`**. Sur ton PC/VPS : OK. Dans un bac à sable cloud restreint : peut être bloqué.
- **Ne jamais committer** les secrets (webhook secret, token API) dans le dépôt. Les garder en variable d'environnement / gestionnaire de secrets.
