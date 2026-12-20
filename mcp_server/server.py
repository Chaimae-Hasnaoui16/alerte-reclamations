from google.cloud import bigquery
from mcp.server.mcpserver import MCPServer

PROJET = "aerobic-forge-516211-u6"
TABLE = "`bigquery-public-data.cfpb_complaints.complaint_database`"
LIMITE_OCTETS = 5 * 10**9  # garde-fou : une requête ne peut pas lire plus de 5 Go

client = bigquery.Client(project=PROJET)
mcp = MCPServer("reclamations_clients")

# Les données s'arrêtent le 23/03/2023 : mars 2023 est incomplet.
# "mois_fin" = premier jour du dernier mois ; on analyse toujours AVANT cette date.
BORNES = f"SELECT DATE_TRUNC(MAX(date_received), MONTH) AS mois_fin FROM {TABLE}"


def executer(sql, parametres):
    """Lance une requête BigQuery paramétrée et renvoie une liste de dictionnaires."""
    config = bigquery.QueryJobConfig(
        query_parameters=parametres,
        maximum_bytes_billed=LIMITE_OCTETS,
    )
    lignes = client.query(sql, job_config=config).result()
    return [dict(ligne) for ligne in lignes]


@mcp.tool()
def trouver_hausses(entreprise: str, nb_mois: int = 3) -> list[dict]:
    """Trouve les problèmes clients dont les réclamations augmentent le plus pour une entreprise.

    Compare les `nb_mois` derniers mois complets aux `nb_mois` mois précédents,
    pour chaque couple (produit, problème), et renvoie les 10 plus fortes hausses.
    Les données vont jusqu'en février 2023 (dernier mois complet).

    entreprise : nom ou partie du nom de l'entreprise, par exemple "wells fargo".
    nb_mois : taille de chaque période comparée, entre 1 et 6 (3 par défaut).
    """
    nb_mois = max(1, min(nb_mois, 6))
    sql = f"""
    WITH bornes AS ({BORNES}),
    comptes AS (
        SELECT
            c.product AS produit,
            c.issue AS probleme,
            COUNTIF(c.date_received >= DATE_SUB(b.mois_fin, INTERVAL @nb_mois MONTH)) AS recent,
            COUNTIF(c.date_received < DATE_SUB(b.mois_fin, INTERVAL @nb_mois MONTH)) AS avant
        FROM {TABLE} c
        CROSS JOIN bornes b
        WHERE LOWER(c.company_name) LIKE CONCAT('%', LOWER(@entreprise), '%')
          AND c.date_received >= DATE_SUB(b.mois_fin, INTERVAL @double MONTH)
          AND c.date_received < b.mois_fin
        GROUP BY produit, probleme
    )
    SELECT
        produit,
        probleme,
        avant,
        recent,
        recent - avant AS hausse,
        ROUND(100 * (recent - avant) / NULLIF(avant, 0), 1) AS hausse_pct
    FROM comptes
    WHERE recent >= 20
    ORDER BY hausse DESC
    LIMIT 10
    """
    parametres = [
        bigquery.ScalarQueryParameter("entreprise", "STRING", entreprise),
        bigquery.ScalarQueryParameter("nb_mois", "INT64", nb_mois),
        bigquery.ScalarQueryParameter("double", "INT64", nb_mois * 2),
    ]
    return executer(sql, parametres)


@mcp.tool()
def detail_probleme(entreprise: str, probleme: str) -> list[dict]:
    """Donne l'évolution mois par mois d'un problème précis, sur les 12 derniers mois complets.

    Pour chaque mois : le nombre de réclamations, le nombre de clients remboursés
    (signe d'un préjudice réel) et le nombre de réponses hors délai (risque réglementaire).

    entreprise : nom ou partie du nom de l'entreprise.
    probleme : nom ou partie du nom du problème (colonne "probleme" de trouver_hausses).
    """
    sql = f"""
    WITH bornes AS ({BORNES})
    SELECT
        FORMAT_DATE('%Y-%m', DATE_TRUNC(c.date_received, MONTH)) AS mois,
        COUNT(*) AS nb_reclamations,
        COUNTIF(c.company_response_to_consumer = 'Closed with monetary relief') AS clients_rembourses,
        COUNTIF(c.timely_response = FALSE) AS reponses_hors_delai
    FROM {TABLE} c
    CROSS JOIN bornes b
    WHERE LOWER(c.company_name) LIKE CONCAT('%', LOWER(@entreprise), '%')
      AND LOWER(c.issue) LIKE CONCAT('%', LOWER(@probleme), '%')
      AND c.date_received >= DATE_SUB(b.mois_fin, INTERVAL 12 MONTH)
      AND c.date_received < b.mois_fin
    GROUP BY mois
    ORDER BY mois
    """
    parametres = [
        bigquery.ScalarQueryParameter("entreprise", "STRING", entreprise),
        bigquery.ScalarQueryParameter("probleme", "STRING", probleme),
    ]
    return executer(sql, parametres)


@mcp.tool()
def exemples_reclamations(entreprise: str, probleme: str, nb: int = 5) -> list[dict]:
    """Renvoie des textes réels écrits par des clients sur un problème, parmi les plus récents.

    À utiliser pour comprendre CE QUI se passe concrètement (cause, situation des clients).
    Chaque texte est coupé à 800 caractères. Les données personnelles sont masquées (XXXX).

    entreprise : nom ou partie du nom de l'entreprise.
    probleme : nom ou partie du nom du problème.
    nb : nombre de textes, entre 1 et 10 (5 par défaut).
    """
    nb = max(1, min(nb, 10))
    sql = f"""
    WITH bornes AS ({BORNES})
    SELECT
        FORMAT_DATE('%Y-%m-%d', c.date_received) AS date,
        c.product AS produit,
        SUBSTR(c.consumer_complaint_narrative, 1, 800) AS texte
    FROM {TABLE} c
    CROSS JOIN bornes b
    WHERE LOWER(c.company_name) LIKE CONCAT('%', LOWER(@entreprise), '%')
      AND LOWER(c.issue) LIKE CONCAT('%', LOWER(@probleme), '%')
      AND c.consumer_complaint_narrative IS NOT NULL
      AND c.date_received >= DATE_SUB(b.mois_fin, INTERVAL 3 MONTH)
      AND c.date_received < b.mois_fin
    ORDER BY c.date_received DESC
    LIMIT @nb
    """
    parametres = [
        bigquery.ScalarQueryParameter("entreprise", "STRING", entreprise),
        bigquery.ScalarQueryParameter("probleme", "STRING", probleme),
        bigquery.ScalarQueryParameter("nb", "INT64", nb),
    ]
    return executer(sql, parametres)

@mcp.tool()
def comparer_au_marche(entreprise: str, produit: str, probleme: str) -> list[dict]:
    """Compare la hausse d'un problème chez une entreprise à celle du reste du marché.

    Permet de savoir si le problème est propre à l'entreprise (bug, mauvaise pratique)
    ou s'il touche tout le secteur (crise économique, nouvelle réglementation).
    Périodes : 3 derniers mois complets contre les 3 mois précédents.

    Renvoie les chiffres de l'entreprise et du marché (toutes les autres entreprises),
    la part de l'entreprise dans les réclamations du marché, le "surcroit"
    (combien de fois la hausse de l'entreprise est plus forte que celle du marché)
    et un diagnostic calculé : SPÉCIFIQUE À CETTE ENTREPRISE, TENDANCE DU MARCHÉ,
    HAUSSE MODÉRÉE ou NOUVEAU PROBLÈME.

    entreprise : nom ou partie du nom de l'entreprise.
    produit : nom ou partie du nom du produit (colonne "produit" de trouver_hausses).
    probleme : nom ou partie du nom du problème (colonne "probleme" de trouver_hausses).
    """
    sql = f"""
    WITH bornes AS ({BORNES}),
    base AS (
        SELECT
            LOWER(c.company_name) LIKE CONCAT('%', LOWER(@entreprise), '%') AS est_entreprise,
            c.date_received >= DATE_SUB(b.mois_fin, INTERVAL 3 MONTH) AS est_recent
        FROM {TABLE} c
        CROSS JOIN bornes b
        WHERE LOWER(c.product) LIKE CONCAT('%', LOWER(@produit), '%')
          AND LOWER(c.issue) LIKE CONCAT('%', LOWER(@probleme), '%')
          AND c.date_received >= DATE_SUB(b.mois_fin, INTERVAL 6 MONTH)
          AND c.date_received < b.mois_fin
    ),
    comptes AS (
        SELECT
            COUNTIF(est_entreprise AND NOT est_recent)     AS entreprise_avant,
            COUNTIF(est_entreprise AND est_recent)         AS entreprise_recent,
            COUNTIF(NOT est_entreprise AND NOT est_recent) AS marche_avant,
            COUNTIF(NOT est_entreprise AND est_recent)     AS marche_recent
        FROM base
    ),
    facteurs AS (
        SELECT
            *,
            SAFE_DIVIDE(entreprise_recent, entreprise_avant) AS facteur_entreprise,
            SAFE_DIVIDE(marche_recent, marche_avant)         AS facteur_marche
        FROM comptes
    )
    SELECT
        entreprise_avant,
        entreprise_recent,
        ROUND(100 * (facteur_entreprise - 1), 1) AS hausse_entreprise_pct,
        marche_avant,
        marche_recent,
        ROUND(100 * (facteur_marche - 1), 1) AS hausse_marche_pct,
        ROUND(100 * SAFE_DIVIDE(entreprise_avant, entreprise_avant + marche_avant), 1)
            AS part_entreprise_avant_pct,
        ROUND(100 * SAFE_DIVIDE(entreprise_recent, entreprise_recent + marche_recent), 1)
            AS part_entreprise_recent_pct,
        ROUND(SAFE_DIVIDE(facteur_entreprise, facteur_marche), 2) AS surcroit,
        CASE
            WHEN entreprise_avant = 0 THEN 'NOUVEAU PROBLÈME'
            WHEN SAFE_DIVIDE(facteur_entreprise, facteur_marche) >= 1.5 THEN 'SPÉCIFIQUE À CETTE ENTREPRISE'
            WHEN facteur_marche >= 1.2 THEN 'TENDANCE DU MARCHÉ'
            ELSE 'HAUSSE MODÉRÉE'
        END AS diagnostic
    FROM facteurs
    """
    parametres = [
        bigquery.ScalarQueryParameter("entreprise", "STRING", entreprise),
        bigquery.ScalarQueryParameter("produit", "STRING", produit),
        bigquery.ScalarQueryParameter("probleme", "STRING", probleme),
    ]
    return executer(sql, parametres)

@mcp.tool()
def evaluer_risque(entreprise: str, produit: str, probleme: str) -> list[dict]:
    """Calcule un score de risque (sur 100) pour un problème, avec une grille de points fixe.

    Périodes : 3 derniers mois complets contre les 3 mois précédents.
    Grille :
    - Volume (hausse en nombre) : >= 200 -> 30 pts, >= 50 -> 15 pts
    - Intensité (hausse en %) : >= 100 % ou nouveau problème -> 20 pts, >= 30 % -> 10 pts
    - Préjudice (part des clients remboursés, période récente) : >= 5 % -> 30 pts, >= 2 % -> 15 pts
    - Réglementaire (réponses hors délai, période récente) : >= 5 -> 20 pts, >= 1 -> 10 pts
    Niveau : score >= 60 -> ÉLEVÉE, 30 à 59 -> MOYENNE, < 30 -> FAIBLE.
    Évolution : BRUTALE si le nombre de réclamations est au moins multiplié par 2
    d'un mois à l'autre (avec au moins 10 réclamations le mois précédent), sinon PROGRESSIVE.

    Le score, le niveau et l'évolution sont calculés : il faut les reprendre tels quels.

    entreprise : nom ou partie du nom de l'entreprise.
    produit : nom ou partie du nom du produit (colonne "produit" de trouver_hausses).
    probleme : nom ou partie du nom du problème (colonne "probleme" de trouver_hausses).
    """
    sql = f"""
    WITH bornes AS ({BORNES}),
    mensuel AS (
        SELECT
            DATE_TRUNC(c.date_received, MONTH) AS mois,
            COUNT(*) AS nb,
            COUNTIF(c.company_response_to_consumer = 'Closed with monetary relief') AS rembourses,
            COUNTIF(c.timely_response = FALSE) AS hors_delai
        FROM {TABLE} c
        CROSS JOIN bornes b
        WHERE LOWER(c.company_name) LIKE CONCAT('%', LOWER(@entreprise), '%')
          AND LOWER(c.product) LIKE CONCAT('%', LOWER(@produit), '%')
          AND LOWER(c.issue) LIKE CONCAT('%', LOWER(@probleme), '%')
          AND c.date_received >= DATE_SUB(b.mois_fin, INTERVAL 6 MONTH)
          AND c.date_received < b.mois_fin
        GROUP BY mois
    ),
    sauts AS (
        SELECT
            *,
            LAG(nb) OVER (ORDER BY mois) AS nb_mois_precedent,
            SAFE_DIVIDE(nb, LAG(nb) OVER (ORDER BY mois)) AS saut
        FROM mensuel
    ),
    totaux AS (
        SELECT
            SUM(IF(s.mois >= DATE_SUB(b.mois_fin, INTERVAL 3 MONTH), s.nb, 0)) AS recent,
            SUM(IF(s.mois < DATE_SUB(b.mois_fin, INTERVAL 3 MONTH), s.nb, 0)) AS avant,
            SUM(IF(s.mois >= DATE_SUB(b.mois_fin, INTERVAL 3 MONTH), s.rembourses, 0)) AS rembourses_recent,
            SUM(IF(s.mois >= DATE_SUB(b.mois_fin, INTERVAL 3 MONTH), s.hors_delai, 0)) AS hors_delai_recent,
            MAX(IF(s.nb_mois_precedent >= 10, s.saut, NULL)) AS saut_max
        FROM sauts s
        CROSS JOIN bornes b
    ),
    points AS (
        SELECT
            *,
            recent - avant AS hausse,
            SAFE_DIVIDE(recent - avant, avant) AS hausse_ratio,
            SAFE_DIVIDE(rembourses_recent, recent) AS taux_rembourses,
            CASE
                WHEN recent - avant >= 200 THEN 30
                WHEN recent - avant >= 50 THEN 15
                ELSE 0
            END AS points_volume,
            CASE
                WHEN avant = 0 OR SAFE_DIVIDE(recent - avant, avant) >= 1 THEN 20
                WHEN SAFE_DIVIDE(recent - avant, avant) >= 0.3 THEN 10
                ELSE 0
            END AS points_intensite,
            CASE
                WHEN SAFE_DIVIDE(rembourses_recent, recent) >= 0.05 THEN 30
                WHEN SAFE_DIVIDE(rembourses_recent, recent) >= 0.02 THEN 15
                ELSE 0
            END AS points_prejudice,
            CASE
                WHEN hors_delai_recent >= 5 THEN 20
                WHEN hors_delai_recent >= 1 THEN 10
                ELSE 0
            END AS points_reglementaire
        FROM totaux
    ),
    scores AS (
        SELECT
            *,
            points_volume + points_intensite + points_prejudice + points_reglementaire AS score
        FROM points
    )
    SELECT
        avant,
        recent,
        hausse,
        ROUND(100 * hausse_ratio, 1) AS hausse_pct,
        rembourses_recent,
        ROUND(100 * taux_rembourses, 1) AS taux_rembourses_pct,
        hors_delai_recent,
        ROUND(saut_max, 2) AS saut_max,
        CASE WHEN saut_max >= 2 THEN 'BRUTALE' ELSE 'PROGRESSIVE' END AS evolution,
        points_volume,
        points_intensite,
        points_prejudice,
        points_reglementaire,
        score,
        CASE
            WHEN score >= 60 THEN 'ÉLEVÉE'
            WHEN score >= 30 THEN 'MOYENNE'
            ELSE 'FAIBLE'
        END AS niveau
    FROM scores
    """
    parametres = [
        bigquery.ScalarQueryParameter("entreprise", "STRING", entreprise),
        bigquery.ScalarQueryParameter("produit", "STRING", produit),
        bigquery.ScalarQueryParameter("probleme", "STRING", probleme),
    ]
    return executer(sql, parametres)

if __name__ == "__main__":
        mcp.run(transport="streamable-http", host="127.0.0.1", port=8001)