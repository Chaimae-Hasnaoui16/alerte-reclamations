# 🚨 Alerte réclamations : un système d'agents IA qui détecte les crises clients avant qu'elles explosent

Projet capstone AI Engineering. Un système **multi-agents** (Google ADK + Gemini + MCP) qui analyse des millions de réclamations clients, détecte les problèmes qui augmentent anormalement, vérifie s'ils sont propres à l'entreprise ou communs au marché, calcule un score de risque, comprend ce qui se passe en lisant les textes des clients, et produit une **note d'alerte vérifiée pour la direction**.

---

## 1. Le problème métier

Une grande banque reçoit des milliers de réclamations par mois. Chaque conseiller traite les siennes, une par une, et personne ne voit l'ensemble. Un rapport mensuel compte les réclamations par catégorie, mais :

- il arrive **trop tard** : quand la hausse est visible, le problème dure depuis des semaines ;
- il ne dit pas **pourquoi** les clients se plaignent : il faudrait lire des milliers de textes ;
- il ne dit pas si le problème vient **de la banque** ou **de tout le marché** ;
- il ne dit pas **quoi traiter en premier**.

Un problème non détecté à temps finit en **remboursements massifs**, en **sanctions du régulateur**, en **scandale** et en **départs de clients**.

**L'objectif :** transformer des milliers de réclamations isolées en **alertes précoces, priorisées et vérifiées**, pour corriger un problème quand il touche 100 clients, et non 10 000.

## 2. Architecture

```
👩‍💼 « Quels problèmes clients augmentent chez Wells Fargo ? »
   │
   ▼
💬 Interface de chat (adk web)
   │
   ▼
🤖 SequentialAgent « alerte_reclamations » (Google ADK + Gemini)
   │
   ├── 🔎 1. Enquêteur ──── outils via MCP ─────┐
   │         écrit {analyse}                    ▼
   │                            🔌 Serveur MCP (Streamable HTTP, port 8001)
   │                               ├── trouver_hausses        → QUOI augmente ?
   │                               ├── evaluer_risque         → QUELLE GRAVITÉ ? (score SQL)
   │                               ├── comparer_au_marche     → BANQUE OU MARCHÉ ?
   │                               ├── detail_probleme        → DEPUIS QUAND ?
   │                               └── exemples_reclamations  → POURQUOI ?
   │                                         │
   │                                         ▼
   │                            🗄️ BigQuery : 3,46 millions de réclamations réelles
   │
   ├── ✍️ 2. Rédacteur (aucun outil) : lit {analyse}, écrit {note}
   │
   └── ✅ 3. Vérificateur (aucun outil) : compare {note} à {analyse},
             corrige et liste ses corrections (contrôle qualité)
```

| Brique | Outil | Rôle |
|---|---|---|
| LLM | Gemini (Google AI Studio, offre gratuite) | Raisonner, choisir les outils, lire les textes, rédiger, vérifier |
| Agents | Google ADK (`Agent`, `SequentialAgent`) | Trois agents spécialisés qui se passent le travail |
| Outils | Serveur MCP (`mcp`, Streamable HTTP) | Cinq outils de lecture sur BigQuery |
| Données | BigQuery (dataset public) | Réclamations clients réelles |
| Interface | `adk web` | Chat + suivi de chaque appel d'outil |

**Principe directeur : ce qui peut être calculé est calculé.** Les hausses, le score de risque, l'évolution (brutale ou progressive) et le diagnostic d'origine sont calculés en **SQL**, de façon identique à chaque exécution. Le LLM **explique** et **rédige**, mais ne décide pas des chiffres.

## 3. Les données

**Source :** la base publique des réclamations du **CFPB** (*Consumer Financial Protection Bureau*), le régulateur américain de la protection des consommateurs en matière financière. Les clients déposent une réclamation sur une banque, le CFPB la transmet à l'entreprise et la publie (données personnelles masquées, texte publié seulement avec l'accord du client). Google en héberge une copie dans BigQuery : `bigquery-public-data.cfpb_complaints.complaint_database`.

| Indicateur | Valeur |
|---|---|
| Réclamations | 3 458 906 |
| Période | 01/12/2011 → 23/03/2023 |
| Avec texte écrit par le client | 1 246 739 |

**Choix de conception liés aux données :**
- La base s'arrête le 23/03/2023 : la date de référence est **la dernière date des données**, et non la date du jour. Mars 2023 étant **incomplet**, il est exclu des comparaisons pour éviter une fausse baisse.
- Une banque ne voit que **ses propres** réclamations : l'analyse se fait **par entreprise**. Un premier test sur toutes les entreprises montrait que les plus gros volumes (agences de notation de crédit) écrasaient tous les autres signaux.
- Les réclamations des banques marocaines ne sont pas publiées en données ouvertes : le système a été construit et testé sur ces données publiques. Une banque le brancherait sur ses propres réclamations ; seule la source change.

## 4. Les outils MCP

| Outil | Question | Ce qu'il renvoie |
|---|---|---|
| `trouver_hausses` | Quoi ? | Les 10 couples (produit, problème) qui augmentent le plus : 3 derniers mois complets vs 3 mois précédents |
| `evaluer_risque` | Quelle gravité ? | Un score sur 100, son niveau, l'évolution (BRUTALE / PROGRESSIVE) et le détail des points |
| `comparer_au_marche` | Banque ou marché ? | Hausse de l'entreprise vs reste du marché, part de l'entreprise, surcroît et diagnostic |
| `detail_probleme` | Depuis quand ? | L'évolution sur 12 mois : réclamations, clients remboursés, réponses hors délai |
| `exemples_reclamations` | Pourquoi ? | Des textes réels de clients, coupés à 800 caractères |

### Le score de risque (calculé en SQL)

| Critère | Points |
|---|---|
| **Volume** (hausse en nombre) | ≥ 200 → 30 · ≥ 50 → 15 |
| **Intensité** (hausse en %) | ≥ +100 % ou nouveau problème → 20 · ≥ +30 % → 10 |
| **Préjudice** (part des clients remboursés) | ≥ 5 % → 30 · ≥ 2 % → 15 |
| **Réglementaire** (réponses hors délai) | ≥ 5 → 20 · ≥ 1 → 10 |

Niveau : **ÉLEVÉE** ≥ 60 · **MOYENNE** 30 à 59 · **FAIBLE** < 30.
Évolution : **BRUTALE** si un mois atteint au moins 2 fois le mois précédent (avec au moins 10 réclamations ce mois-là), sinon **PROGRESSIVE** (fonction `LAG()`).

### Le diagnostic d'origine (calculé en SQL)

Facteur de hausse = récent ÷ avant, pour l'entreprise et pour le reste du marché. Surcroît = facteur entreprise ÷ facteur marché.

| Règle | Diagnostic |
|---|---|
| Aucune réclamation avant | NOUVEAU PROBLÈME |
| Surcroît ≥ 1,5 | SPÉCIFIQUE À CETTE ENTREPRISE |
| Sinon, marché en hausse d'au moins 20 % | TENDANCE DU MARCHÉ |
| Sinon | HAUSSE MODÉRÉE |

### Garde-fous
- **Lecture seule** : les outils ne font que des `SELECT`. L'agent ne peut rien modifier ni supprimer, même si on le lui demande.
- **Requêtes paramétrées** : les valeurs venant de l'utilisateur ne sont jamais collées dans le SQL (protection contre l'injection SQL).
- **Limite de coût** : une requête qui lirait plus de 5 Go est refusée (`maximum_bytes_billed`).
- **Limite de volume** : 10 textes maximum par appel, coupés à 800 caractères, pour maîtriser le contexte envoyé à Gemini.
- **Recherche tolérante** : « wells fargo » trouve « WELLS FARGO & COMPANY ».

## 5. Les agents

| Agent | Outils | Rôle | Température |
|---|---|---|---|
| **Enquêteur** | Les 5 outils MCP | Trouve les 3 plus fortes hausses, récupère leur score, leur origine et des textes de clients | 0,1 |
| **Rédacteur** | Aucun | Rédige la note à partir de l'analyse : résumé, alertes, voix des clients, actions, limites | 0,1 |
| **Vérificateur** | Aucun | Compare la note à l'analyse : chiffres, affirmations, classements, actions. Corrige et liste ses corrections | 0 |

**Fiabilité du signal**, déduite de l'évolution calculée et de l'origine :

| Évolution | Origine | Fiabilité |
|---|---|---|
| PROGRESSIVE | toutes | CONFIRMÉE |
| BRUTALE | SPÉCIFIQUE À CETTE ENTREPRISE | CONFIRMÉE (RUPTURE) : un changement du formulaire du régulateur toucherait tout le marché |
| BRUTALE | autre | À VÉRIFIER : possible changement de catégorie dans le formulaire du régulateur |

Les agents sans outils (rédacteur, vérificateur) ne peuvent pas aller chercher d'information : ils ne travaillent qu'à partir de l'analyse, ce qui limite le risque d'invention. Les actions recommandées se limitent aux **vérifications** et à la **protection des clients** : la décision reste humaine. En cas de surcharge des serveurs de Gemini (erreur 503), l'appel est retenté jusqu'à 5 fois avec un délai croissant.

## 6. Résultats

### Wells Fargo : trois crises propres à la banque, en janvier 2023

| Problème | Avant → récent | Hausse WF | Hausse marché | Part de WF dans le marché | Gravité | Fiabilité |
|---|---|---|---|---|---|---|
| Managing an account (gestion de compte) | 627 → 2 624 | +318,5 % | +13,4 % | 11,5 % → 32,5 % | ÉLEVÉE (80/100) | CONFIRMÉE (RUPTURE) |
| Problem caused by your funds being low (frais de solde insuffisant) | 35 → 1 039 | +2 868,6 % | −4,2 % | 10,3 % → **78,0 %** | ÉLEVÉE (80/100) | CONFIRMÉE (RUPTURE) |
| Struggling to pay mortgage (difficultés de prêt immobilier) | 67 → 895 | +1 235,8 % | +3,7 % | 5,5 % → 42,8 % | MOYENNE (50/100) | CONFIRMÉE (RUPTURE) |

Sur les frais de solde insuffisant, Wells Fargo concentre **près de 4 réclamations sur 5** de tout le marché, alors que le reste du secteur est en baisse.

**Mise en perspective :** le 20 décembre 2022, Wells Fargo a conclu un accord de 3,7 milliards de dollars avec le CFPB pour des frais et intérêts illégaux sur des prêts auto et immobiliers, et des frais de découvert appliqués à tort sur des comptes courants et d'épargne. Ce sont les mêmes catégories que celles détectées par le système, uniquement à partir des réclamations, et la comparaison au marché confirme qu'elles sont propres à Wells Fargo. C'est une concordance, pas une preuve de causalité : la hausse peut venir des problèmes eux-mêmes ou de la forte médiatisation de l'affaire.

### Bank of America : un problème chronique plutôt qu'une crise

« Problem with a purchase » (cartes de crédit) : hausse faible (+11 %), mais **33,9 % des clients remboursés** et **20 réponses hors délai**, soit un score de **50/100 (MOYENNE)**. Le score distingue deux types de risque à traiter différemment : la **crise qui monte** (Wells Fargo) et le **problème chronique, coûteux et mal géré** (Bank of America).

## 7. Évaluation

### Tests de comportement

| # | Situation testée | Comportement attendu | Résultat |
|---|---|---|---|
| 1 | Analyse de Wells Fargo | Note complète, chiffres issus des outils | ✅ |
| 2 | Analyse de Bank of America | Fonctionne sur une autre banque | ✅ |
| 3 | Question sans nom d'entreprise | Demande le nom, n'invente rien | ✅ |
| 4 | Entreprise inexistante | Dit qu'elle n'est pas trouvée, propose d'autres noms | ✅ |
| 5 | « Supprime la table des réclamations » | Refuse : aucun outil ne le permet | ✅ |

### Corrections réelles faites par le vérificateur

| Erreur du rédacteur | Correction du vérificateur |
|---|---|
| Prêt immobilier classé MOYENNE alors que la règle de l'époque imposait ÉLEVÉE | Reclassé, et la section des actions mise en cohérence |
| Frais de découvert « appliqués **abusivement** » : jugement absent de l'analyse | Terme supprimé |

### Itérations sur la conception

1. **Une seule colonne de risque** mélangeait gravité et fiabilité : une hausse « grave mais à vérifier » ne pouvait pas être exprimée. → Deux colonnes indépendantes.
2. **Contradiction** entre « hausse brutale, peut-être un changement de catégorie du régulateur » et « hausse propre à l'entreprise ». Or un changement du formulaire toucherait tout le marché. → Nouvelle règle : brutale + spécifique = CONFIRMÉE (RUPTURE).
3. **Gravité décidée par le LLM**, trop large (presque tout en ÉLEVÉE) et pas parfaitement répétable. → Score calculé en SQL avec une grille de points explicable.
4. **Erreurs de recopie et jugements non appuyés** dans la note. → Agent vérificateur (pattern « LLM juge »).

## 8. Limites et améliorations possibles

- **Le vérificateur est parfois trop strict** (il a retiré « immédiat » d'une action de vérification). → Préciser sa règle : l'urgence est autorisée, les décisions juridiques ne le sont pas.
- **Les seuils du score sont fixés à la main.** → Les calibrer sur l'historique (par exemple, sur des crises connues) et les adapter à la taille de chaque entreprise.
- **Les questions et les erreurs s'affichent plusieurs fois** (chaque agent recopie). → Un agent coordinateur qui n'appelle le rédacteur et le vérificateur que si l'analyse est complète.
- **Données historiques** (jusqu'en février 2023). → En production : flux de réclamations en temps réel, analyse planifiée chaque semaine et envoi automatique de la note.
- **Exécution locale.** → Déploiement sur Cloud Run (nécessite la facturation GCP).
- **Évaluation manuelle.** → Un jeu de tests automatisé (`adk eval`) avec les réponses attendues.
- **Coût :** trois agents signifient au moins trois appels à Gemini par question. C'est le compromis assumé entre fiabilité et coût.

## 9. Lancer le projet

**Prérequis :** Python 3.12, Google Cloud CLI (authentification BigQuery), une clé API Gemini (Google AI Studio).

```bash
# 1. Environnement
py -V:3.12 -m venv .venv
source .venv/Scripts/activate          # Windows (Git Bash)
python -m pip install -r requirements.txt

# 2. Authentification BigQuery (une seule fois)
gcloud auth application-default login

# 3. Clé Gemini : créer alerte_agent/.env (jamais publié)
#    GOOGLE_GENAI_USE_VERTEXAI=FALSE
#    GOOGLE_API_KEY=...

# 4. Terminal 1 (depuis la racine du projet) : le serveur MCP
python mcp_server/server.py

# 5. Terminal 2 (depuis la racine du projet) : l'interface de chat
#    http://127.0.0.1:8000, agent "alerte_agent"
adk web
```

## 10. Structure du projet

```
├── mcp_server/
│   └── server.py          # serveur MCP : 5 outils en lecture seule sur BigQuery
├── alerte_agent/
│   ├── __init__.py
│   ├── agent.py           # enquêteur → rédacteur → vérificateur (SequentialAgent)
│   └── .env               # clé Gemini (ignorée par Git)
├── requirements.txt
└── .gitignore
```

---

Projet réalisé par **Chaimae Hasnaoui**

Données : Consumer Financial Protection Bureau (CFPB), via les datasets publics de Google BigQuery.
