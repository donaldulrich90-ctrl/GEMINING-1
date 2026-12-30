"""Onglets de navigation et permissions — porté depuis app.py.

Chaque onglet a une clé de permission (dans le dict `permissions` de
l'utilisateur), un libellé avec icône, et un slug d'URL. Les onglets
affichés sont calculés depuis les permissions du compte (modifiables par
l'admin), comme dans l'ancienne application.
"""

# (clé, libellé affiché, clé de permission, slug d'URL)
TABS = [
    ("DASHBOARD",            "📊 DASHBOARD",   "dashboard",            "dashboard"),
    ("PLANIFICATION",        "🗓️ PLAN.",       "dashboard",            "planification"),
    ("PROGRAMME DE POSTE",   "📋 PROG. POSTE", "dashboard",            "programme-poste"),
    ("EXPRESSION DE BESOIN", "📝 BESOINS",     "dashboard",            "besoins"),
    ("CYCLES",               "🔄 CYCLES",      "cycles",               "cycles"),
    ("PRODUCTION",           "🚚 PRODUCTION",  "cycles",               "production"),
    ("HEURES ENGINS",        "⏱ HEURES",       "cycles",               "heures-engins"),
    ("EXPLOITATION SOUT.",   "⛏ SOUTERRAIN",  "cycles",               "souterrain"),
    ("CARRIÈRE",             "🏔 CARRIÈRE",    "cycles",               "carriere"),
    ("USINE",                "🏭 USINE",       "cycles",               "usine"),
    ("CARBURANT",            "⛽ CARBURANT",   "carburant",            "carburant"),
    ("MAINT.",               "🔧 MAINT.",      "maintenance",          "maintenance"),
    ("GESTION STOCK",        "📦 STOCK",       "stock",                "stock"),
    ("CARTE",                "🗺️ CARTE",       "carte",                "carte"),
    ("FINANCE",              "💰 FINANCE",     "finance",              "finance"),
    ("RENTABILITÉ",          "💹 RENTABILITÉ", "finance",              "rentabilite"),
    ("SOUS-TRAITANTS",       "⚒ S-TRAIT.",     "finance",              "soustraitants"),
    ("RÉSEAU",               "🤝 RÉSEAU",      "dashboard",            "reseau"),
    ("RH",                   "👥 RH",          "rh",                   "rh"),
    ("POINTAGE",             "🖐 POINTAGE",    "rh",                   "pointage"),
    ("ADMIN",                "⚙️ ADMIN",       "admin",                "admin"),
    ("DONNÉES INGÉNIERIE",   "📐 ING.",        "donnees_ingenierie",   "ingenierie"),
    ("MESSAGERIE",           "💬 MESSAGERIE",  "messagerie",           "messagerie"),
    ("SST",                  "🦺 SST",         "sst",                  "sst"),
    ("EXPLOSIFS",            "🧨 EXPLOSIFS",   "sst",                  "explosifs"),
    ("MARCHÉ OR",            "🥇 OR",          None,                   "marche-or"),
    ("VALIDATION OPÉRATEUR", "✅ VALIDATION",  "validation_operateur", "validation"),
]

# Index rapides
TAB_BY_KEY = {t[0]: {"key": t[0], "label": t[1], "perm": t[2], "slug": t[3]} for t in TABS}
TAB_BY_SLUG = {t[3]: TAB_BY_KEY[t[0]] for t in TABS}


# ---------------------------------------------------------------------------
# Type de mine — environnements cloisonnés par entreprise
# ---------------------------------------------------------------------------
# Chaque entreprise a un type de mine. Les onglets métier ci-dessous ne sont
# visibles que pour le type correspondant ; les autres onglets sont communs.
# Une entreprise « ciel ouvert » ne verra jamais le souterrain ni la carrière,
# et réciproquement.
MINE_TYPES = ("ciel_ouvert", "souterrain", "carriere")
MINE_TYPE_LABELS = {
    "ciel_ouvert": "Mine à ciel ouvert",
    "souterrain": "Mine souterraine",
    "carriere": "Carrière",
}
# slug d'onglet -> type de mine qui seul y a droit.
TYPE_SPECIFIC_SLUGS = {
    "cycles": "ciel_ouvert",     # cycles de production fosse (ciel ouvert)
    "production": "ciel_ouvert", # production par voyage (minerai / stérile)
    "usine": ("ciel_ouvert", "souterrain"),  # stocks ROM, usine, coulées (mines d'or)
    "souterrain": "souterrain",  # exploitation souterraine
    "carriere": "carriere",      # carrière de granulats
}


def normalize_mine_type(t):
    """Renvoie un type de mine valide, ou '' si inconnu / non typé."""
    t = (t or "").strip()
    return t if t in MINE_TYPES else ""


# Onglets sans objet pour une entreprise sous-traitante (pas d'usine). L'onglet
# Réseau reste visible : le sous-traitant y gère ses mines clientes (invitations).
HIDDEN_FOR_SOUS_TRAITANT = {"usine"}


def authorized_tabs(user: dict, mine_type=None, profil=None):
    """Liste ordonnée des onglets visibles pour ce compte.

    mine_type : type de mine de l'entreprise. Si fourni, les onglets réservés
    à un autre type sont masqués (cloisonnement des environnements). Si vide /
    non typé, aucun filtrage par type (rétro-compatibilité).
    """
    role = (user or {}).get("role", "Invite")
    perms = (user or {}).get("permissions", {}) or {}

    if role == "Operateur":
        return [TAB_BY_KEY["VALIDATION OPÉRATEUR"]]

    mt = normalize_mine_type(mine_type)
    result = []
    for key, label, perm, slug in TABS:
        req_type = TYPE_SPECIFIC_SLUGS.get(slug)
        if req_type and mt and mt not in (req_type if isinstance(req_type, tuple) else (req_type,)):
            continue  # onglet d'un autre type de mine -> masqué
        if profil == "sous_traitant" and slug in HIDDEN_FOR_SOUS_TRAITANT:
            continue  # sous-traitant : ni usine ni réseau
        if key == "MARCHÉ OR":
            result.append(TAB_BY_KEY[key])          # toujours visible (hors opérateur)
        elif perm and perms.get(perm):
            result.append(TAB_BY_KEY[key])
    if not result:
        result = [TAB_BY_KEY["DASHBOARD"], TAB_BY_KEY["MARCHÉ OR"]]
    return result


def can_access(user: dict, slug: str, mine_type=None, profil=None) -> bool:
    tab = TAB_BY_SLUG.get(slug)
    if not tab:
        return False
    return any(t["slug"] == slug for t in authorized_tabs(user, mine_type, profil))
