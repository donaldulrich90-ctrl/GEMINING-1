"""Réseau mine ↔ sous-traitants — GEMining.

Une entreprise minière abonnée (profil « mine ») peut créer l'espace de ses
sous-traitants et leur compte administrateur. Le sous-traitant :
  - a son propre espace (ses engins, ses saisies, ses comptes) au profil
    « sous_traitant » et au même type de mine que la mine ;
  - est rattaché à la mine (parent_tid) et PARRAINÉ : son abonnement est porté
    par celui de la mine (valide tant que le rattachement est actif et que
    l'abonnement de la mine l'est) ;
  - saisit ses données une seule fois : la mine les reçoit directement, en
    lecture seule, dans l'onglet Réseau (production, heures, disponibilité,
    sécurité, explosifs, attachement du mois).
La mine ne voit QUE ses sous-traitants rattachés ; un sous-traitant ne voit
rien de la mine ni des autres sous-traitants.
"""
from . import storage

# Nombre de sous-traitants ACTIFS par forfait (None = illimité). Ajustable par
# entreprise par le Gestionnaire (champ « max_sous_traitants » du registre).
QUOTA_PAR_PLAN = {"free": 1, "standard": 3, "premium": None}


def quota(parent_tid):
    """Nombre maximal de sous-traitants actifs pour cette mine (None = illimité)."""
    rec = storage.get_tenant_record(parent_tid)
    v = rec.get("max_sous_traitants")
    if v not in (None, ""):
        try:
            n = int(float(v))
            return None if n < 0 else n
        except (TypeError, ValueError):
            pass
    return QUOTA_PAR_PLAN.get((rec.get("plan") or "standard").strip().lower(), QUOTA_PAR_PLAN["standard"])


def usage(parent_tid):
    """(actifs, quota) — quota None = illimité."""
    return sum(1 for c in children(parent_tid) if c["active"]), quota(parent_tid)


def _plein(parent_tid):
    n, q = usage(parent_tid)
    return q is not None and n >= q


def children(parent_tid):
    """Sous-traitants rattachés à la mine (registre), actifs ou suspendus."""
    p = storage.safe_tenant_id(parent_tid)
    out = []
    for tid, rec in storage.get_tenants_registry().items():
        if rec.get("parent_tid") and storage.safe_tenant_id(rec.get("parent_tid")) == p:
            out.append({"id": tid, "name": rec.get("name") or tid, "active": rec.get("active", True) is not False,
                        "email": rec.get("email", ""), "phone": rec.get("phone", ""), "rccm": rec.get("rccm", ""),
                        "activite": rec.get("activite", ""), "created": rec.get("rattache_le", "")})
    out.sort(key=lambda c: c["name"].lower())
    return out


def is_child(parent_tid, child_tid):
    rec = storage.get_tenant_record(child_tid)
    return bool(rec.get("parent_tid")) and storage.safe_tenant_id(rec["parent_tid"]) == storage.safe_tenant_id(parent_tid)


def create_sous_traitant(parent_tid, um, name, admin_user, admin_pass, email="", phone="", rccm="", activite=""):
    """Crée l'espace du sous-traitant + son compte admin. Retourne (ok, message, tid)."""
    from datetime import date
    parent = storage.get_tenant_record(parent_tid)
    if storage.tenant_profil(parent_tid) == "sous_traitant" or parent.get("parent_tid"):
        return False, "Seule une entreprise minière peut rattacher des sous-traitants.", None
    name, admin_user, admin_pass = (name or "").strip(), (admin_user or "").strip(), (admin_pass or "").strip()
    if not name or not admin_user or len(admin_pass) < 6:
        return False, "Nom du sous-traitant, identifiant et mot de passe (6 caractères minimum) requis.", None
    if um.get_user(admin_user):
        return False, "Cet identifiant existe déjà : choisissez-en un autre.", None
    if _plein(parent_tid):
        n, q = usage(parent_tid)
        return False, ("Limite atteinte : votre abonnement permet %d sous-traitant(s) actif(s) (%d utilisé(s)). "
                       "Suspendez-en un ou contactez GOOD ENGINEERS pour augmenter votre forfait." % (q, n)), None
    base = storage.slugify_tenant_name("%s-%s" % (parent_tid, name))
    tid, k = base, 2
    reg = storage.get_tenants_registry()
    while storage.safe_tenant_id(tid) in reg:
        tid, k = "%s-%d" % (base, k), k + 1
    tid = storage.create_tenant(name, tid, plan="sous-traitant parrainé",
                                subscription_end=parent.get("subscription_end", ""),
                                type_mine=parent.get("type_mine", ""), email=email, phone=phone, rccm=rccm)
    if not tid:
        return False, "Impossible de créer l'espace (identifiant déjà utilisé).", None
    storage.update_tenant(tid, {"parent_tid": storage.safe_tenant_id(parent_tid), "profil": "sous_traitant",
                                "sponsored": True, "activite": (activite or "").strip()[:80],
                                "rattache_le": date.today().isoformat()})
    storage.save_tenant_json(tid, "finance_mine.json", {"mode": "sous_traitant", "tarifs": []})
    um.add_user(admin_user, admin_pass, "Administrateur", tenant_id=tid)
    return True, "Espace « %s » créé : %s peut se connecter. Ses données vous arrivent dans cet onglet." % (name, admin_user), tid


def set_active(parent_tid, child_tid, active):
    """(ok, message). La réactivation respecte le quota de sous-traitants actifs."""
    if not is_child(parent_tid, child_tid):
        return False, "Ce sous-traitant n'est pas rattaché à votre entreprise."
    if active and storage.get_tenant_record(child_tid).get("active") is False and _plein(parent_tid):
        n, q = usage(parent_tid)
        return False, "Limite atteinte (%d / %d sous-traitants actifs) : suspendez-en un autre d'abord." % (n, q)
    storage.set_tenant_active(child_tid, bool(active))
    return True, "Accès du sous-traitant %s." % ("réactivé" if active else "suspendu")


# ---------------------------------------------------------------------------
# Données transmises à la mine (lecture seule)
# ---------------------------------------------------------------------------
def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def synthese_enfant(child_tid, month):
    from datetime import date
    from .kpi import month_bounds, fleet_kpis
    from .production import load_config as pcfg, summary as psum
    start, end = month_bounds(month)
    eff = min(end, date.today().isoformat()) if start <= date.today().isoformat() else end
    prod = _safe(lambda: psum(child_tid, pcfg(child_tid), start, eff), {}) or {}
    flotte = _safe(lambda: (fleet_kpis(child_tid, start, eff) or {}).get("fleet", {}), {}) or {}

    def sec():
        from .securite import indicateurs
        i = indicateurs(child_tid)
        return {"lti_mois": i["mois"]["lti"], "recordables_mois": i["mois"]["recordables"],
                "trifr12": i["douze_mois"]["trifr"], "jours_sans_lti": i["jours_sans_lti"],
                "permis_expires": i["permis_expires"], "actions_retard": i["actions_en_retard"]}

    def expl():
        from .explosifs import load_config as ecfg, tirs
        _r, _rec, tot = tirs(child_tid, ecfg(child_tid), start, end)
        return tot

    def fin():
        from .finance_mine import synthese
        f = synthese(child_tid, month)
        return {"ca": f.get("ca"), "lignes": f.get("lignes_facture") or []}

    return {
        "minerai": prod.get("minerai"), "sterile": prod.get("sterile"), "total": prod.get("total"),
        "voyages": prod.get("voyages"), "ratio": prod.get("ratio"),
        "marche": flotte.get("marche"), "dispo": flotte.get("dispo"), "uoa": flotte.get("uoa"),
        "engins": flotte.get("engins_planifies"), "pannes": flotte.get("n_pannes"),
        "par_jour": prod.get("par_jour") or [],
        "securite": _safe(sec, {}) or {}, "explosifs": _safe(expl, {}) or {}, "attachement": _safe(fin, {}) or {},
    }


def consolidation(parent_tid, month):
    rows, tot = [], {"minerai": 0.0, "sterile": 0.0, "total": 0.0, "voyages": 0.0, "marche": 0.0, "ca": 0.0, "lti": 0, "kg": 0.0}
    for c in children(parent_tid):
        s = synthese_enfant(c["id"], month)
        rows.append({**c, **s})
        for k in ("minerai", "sterile", "total", "voyages", "marche"):
            tot[k] += s.get(k) or 0
        tot["ca"] += (s["attachement"] or {}).get("ca") or 0
        tot["lti"] += (s["securite"] or {}).get("lti_mois") or 0
        tot["kg"] += (s["explosifs"] or {}).get("kg") or 0
    tot["ratio"] = round(tot["sterile"] / tot["minerai"], 2) if tot["minerai"] else None
    return rows, tot
