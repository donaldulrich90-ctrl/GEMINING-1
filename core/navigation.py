"""Menu latéral groupé (nouvelle interface).

Range les onglets autorisés (core.permissions.authorized_tabs) en sections
métier, avec des libellés complets sans abréviation ni emoji. Un onglet
inconnu de cette table tombe dans « Autres » : rien n'est jamais masqué ici,
les droits restent décidés par authorized_tabs.
"""

# (titre de section, [(slug, libellé), ...]) dans l'ordre d'affichage.
NAV_GROUPS = [
    ("Pilotage", [
        ("dashboard", "Tableau de bord"),
        ("planification", "Planification"),
        ("programme-poste", "Programme de poste"),
        ("validation", "Validation des postes"),
        ("besoins", "Expressions de besoin"),
    ]),
    ("Opérations", [
        ("production", "Production"),
        ("cycles", "Performance des engins"),
        ("heures-engins", "Heures des engins"),
        ("souterrain", "Exploitation souterraine"),
        ("carriere", "Carrière"),
        ("carte", "Carte"),
    ]),
    ("Traitement", [
        ("usine", "Usine & réconciliation"),
    ]),
    ("Ressources", [
        ("carburant", "Carburant"),
        ("maintenance", "Maintenance"),
        ("stock", "Stock"),
        ("rh", "Personnel (RH)"),
        ("pointage", "Pointage (empreinte)"),
    ]),
    ("Finance", [
        ("rentabilite", "Rentabilité"),
        ("finance", "Finance"),
        ("soustraitants", "Sous-traitants"),
        ("reseau", "Réseau"),
        ("marche-or", "Marché de l'or"),
    ]),
    ("HSE", [
        ("sst", "Sécurité (SST)"),
        ("explosifs", "Explosifs"),
    ]),
    ("Ingénierie & rapports", [
        ("ingenierie", "Données d'ingénierie"),
    ]),
    ("Équipe", [
        ("messagerie", "Messagerie"),
        ("admin", "Administration"),
    ]),
]

LABELS = {slug: label for _, items in NAV_GROUPS for slug, label in items}


def group_tabs(tabs, badges=None):
    """tabs : liste de dicts {slug, label, ...} autorisés. badges : {slug: nombre}.

    Renvoie [{"title", "items": [{"slug", "label", "badge"}]}], sections vides retirées.
    """
    badges = badges or {}
    allowed = [t["slug"] for t in tabs]
    allowed_set = set(allowed)
    placed = set()
    out = []
    for title, items in NAV_GROUPS:
        rows = []
        for slug, label in items:
            if slug in allowed_set:
                rows.append({"slug": slug, "label": label, "badge": badges.get(slug) or 0})
                placed.add(slug)
        if rows:
            out.append({"title": title, "items": rows})
    rest = [t for t in tabs if t["slug"] not in placed]
    if rest:
        out.append({"title": "Autres", "items": [
            {"slug": t["slug"], "label": LABELS.get(t["slug"], t["label"]), "badge": badges.get(t["slug"]) or 0}
            for t in rest]})
    return out
