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

Deux façons d'être rattaché :
  - « parrainé » : créé par la mine (parent_tid), abonnement porté par la mine ;
  - « invité » : sous-traitant INDÉPENDANT (son propre abonnement) qui accepte
    un code d'invitation de la mine (registre : liste « liens »). Un sous-traitant
    peut ainsi travailler pour plusieurs mines ; pour chacune il choisit les
    engins partagés (par défaut : tous). Quand le partage est partiel, la mine
    ne reçoit que la production et les heures de ces engins (pas la sécurité,
    les explosifs ni l'attachement, qui ne sont pas ventilés par engin).

Forfaits : deux familles — « mine » (avec un nombre de sous-traitants actifs)
et « sous_traitant » (compte indépendant, sans création de sous-traitants).
"""
import secrets
from datetime import date, timedelta
from . import storage

# Forfaits et nombre de sous-traitants ACTIFS par forfait (None = illimité).
# Valeurs par défaut ; le Gestionnaire les paramètre dans la console
# (réglage plateforme « forfaits ») et peut ajuster une entreprise précise
# (champ « max_sous_traitants » du registre).
QUOTA_PAR_PLAN = {"free": 1, "standard": 3, "premium": None}
FAMILLES = {"mine": "Pack Mine", "sous_traitant": "Pack Sous-traitant"}
DEFAULT_FORFAITS = [
    {"plan": "free", "famille": "mine", "quota": 1},
    {"plan": "standard", "famille": "mine", "quota": 3},
    {"plan": "premium", "famille": "mine", "quota": None},
    {"plan": "sous-traitant", "famille": "sous_traitant", "quota": 0},
]
PLAN_PARRAINE = "sous-traitant parrainé"


def _famille(v):
    return "sous_traitant" if str(v or "").strip().lower() in ("sous_traitant", "sous-traitant", "st") else "mine"


def forfaits(famille=None):
    """Liste ordonnée [{"plan", "famille", "famille_label", "quota"}] (quota None = illimité)."""
    cfg = storage.get_platform_setting("forfaits")
    out = []
    if isinstance(cfg, list) and cfg:
        for f in cfg:
            if isinstance(f, dict) and str(f.get("plan") or "").strip():
                q = f.get("quota")
                fam = _famille(f.get("famille"))
                out.append({"plan": str(f["plan"]).strip().lower()[:30], "famille": fam,
                            "quota": 0 if fam == "sous_traitant" else
                            (None if q in (None, "") or (isinstance(q, (int, float)) and q < 0) else int(q))})
        # anciens réglages sans famille « sous-traitant » : on ajoute le pack par défaut
        if out and not any(f["famille"] == "sous_traitant" for f in out) and not any(f["plan"] == "sous-traitant" for f in out):
            out.append(dict(DEFAULT_FORFAITS[-1]))
    if not out:
        out = [dict(f) for f in DEFAULT_FORFAITS]
    for f in out:
        f["famille_label"] = FAMILLES[f["famille"]]
    if famille:
        out = [f for f in out if f["famille"] == famille]
    return out


def famille_du_plan(plan):
    p = (plan or "").strip().lower()
    if p == PLAN_PARRAINE:
        return "sous_traitant"
    for f in forfaits():
        if f["plan"] == p:
            return f["famille"]
    return None


def save_forfaits(rows):
    """rows : [{"plan", "famille", "quota"}] — quota vide ou -1 = illimité ; plan vide = supprimé."""
    out, seen = [], set()
    for r in rows:
        name = str(r.get("plan") or "").strip().lower()[:30]
        if not name or name in seen:
            continue
        if name == PLAN_PARRAINE:
            return False, "« %s » est réservé aux sous-traitants créés par une mine." % PLAN_PARRAINE
        seen.add(name)
        fam = _famille(r.get("famille"))
        q = str(r.get("quota") if r.get("quota") is not None else "").strip()
        if fam == "sous_traitant":
            qv = 0
        else:
            try:
                qv = None if q == "" or int(float(q)) < 0 else int(float(q))
            except ValueError:
                return False, "Quota invalide pour le forfait « %s » : un nombre, ou vide pour illimité." % name
        out.append({"plan": name, "famille": fam, "quota": qv})
    if not any(f["famille"] == "mine" for f in out):
        return False, "Il faut au moins un forfait de la famille « Pack Mine »."
    if not any(f["famille"] == "sous_traitant" for f in out):
        return False, "Il faut au moins un forfait de la famille « Pack Sous-traitant »."
    storage.set_platform_setting("forfaits", out)
    return True, "Forfaits enregistrés."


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
    plan = (rec.get("plan") or "standard").strip().lower()
    table = {f["plan"]: f["quota"] for f in forfaits("mine")}
    if plan in table:
        return table[plan]
    # Forfait inconnu (supprimé ou ancien) : le plus restrictif des forfaits définis.
    limits = [q for q in table.values() if q is not None]
    return min(limits) if limits else None


def usage(parent_tid):
    """(actifs, quota) — quota None = illimité."""
    return sum(1 for c in children(parent_tid) if c["active"]), quota(parent_tid)


def _plein(parent_tid):
    n, q = usage(parent_tid)
    return q is not None and n >= q


def links_of(child_tid):
    """Rattachements du sous-traitant : [{"parent", "type", "actif", "engins", "depuis"}]."""
    rec = storage.get_tenant_record(child_tid) or {}
    out = []
    if rec.get("parent_tid"):
        out.append({"parent": storage.safe_tenant_id(rec["parent_tid"]), "type": "parraine",
                    "actif": rec.get("active", True) is not False, "engins": rec.get("engins_parent"),
                    "depuis": rec.get("rattache_le", "")})
    for l in rec.get("liens") or []:
        if isinstance(l, dict) and l.get("parent"):
            out.append({"parent": storage.safe_tenant_id(l["parent"]), "type": "invite",
                        "actif": l.get("actif", True) is not False, "engins": l.get("engins"),
                        "depuis": l.get("depuis", "")})
    return out


def _link(parent_tid, child_tid):
    p = storage.safe_tenant_id(parent_tid)
    return next((l for l in links_of(child_tid) if l["parent"] == p), None)


def children(parent_tid):
    """Sous-traitants rattachés à la mine (parrainés ou invités), actifs ou suspendus."""
    p = storage.safe_tenant_id(parent_tid)
    out = []
    for tid, rec in storage.get_tenants_registry().items():
        for l in links_of(tid):
            if l["parent"] != p:
                continue
            out.append({"id": tid, "name": rec.get("name") or tid, "active": l["actif"], "type": l["type"],
                        "engins_partages": l["engins"],
                        "email": rec.get("email", ""), "phone": rec.get("phone", ""), "rccm": rec.get("rccm", ""),
                        "activite": rec.get("activite", ""), "created": l["depuis"]})
    out.sort(key=lambda c: c["name"].lower())
    return out


def is_child(parent_tid, child_tid):
    return _link(parent_tid, child_tid) is not None


def is_mine_account(tid):
    rec = storage.get_tenant_record(tid) or {}
    return storage.tenant_profil(tid) != "sous_traitant" and not rec.get("parent_tid")


def create_sous_traitant(parent_tid, um, name, admin_user, admin_pass, email="", phone="", rccm="", activite=""):
    """Crée l'espace du sous-traitant + son compte admin. Retourne (ok, message, tid)."""
    from datetime import date
    parent = storage.get_tenant_record(parent_tid)
    if not is_mine_account(parent_tid):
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
    tid = storage.create_tenant(name, tid, plan=PLAN_PARRAINE,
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


def _update_lien(child_tid, parent_tid, fn):
    """Applique fn(lien) au lien « invité » child → parent ; fn renvoie None pour le supprimer."""
    rec = storage.get_tenant_record(child_tid) or {}
    p = storage.safe_tenant_id(parent_tid)
    new = []
    for l in rec.get("liens") or []:
        if isinstance(l, dict) and storage.safe_tenant_id(l.get("parent")) == p:
            l = fn(dict(l))
            if l is None:
                continue
        new.append(l)
    storage.update_tenant(child_tid, {"liens": new})


def set_active(parent_tid, child_tid, active):
    """(ok, message). La réactivation respecte le quota de sous-traitants actifs.

    Parrainé : suspend l'accès du sous-traitant (son abonnement vient de la mine).
    Invité : suspend seulement la transmission des données à cette mine — le
    sous-traitant indépendant garde son espace et son abonnement."""
    l = _link(parent_tid, child_tid)
    if not l:
        return False, "Ce sous-traitant n'est pas rattaché à votre entreprise."
    if active and not l["actif"] and _plein(parent_tid):
        n, q = usage(parent_tid)
        return False, "Limite atteinte (%d / %d sous-traitants actifs) : suspendez-en un autre d'abord." % (n, q)
    if l["type"] == "parraine":
        storage.set_tenant_active(child_tid, bool(active))
        return True, "Accès du sous-traitant %s." % ("réactivé" if active else "suspendu")

    def _f(x):
        x["actif"] = bool(active)
        return x
    _update_lien(child_tid, parent_tid, _f)
    return True, "Transmission des données %s (le sous-traitant garde son propre espace)." % ("réactivée" if active else "suspendue")


def detacher(parent_tid, child_tid):
    """Met fin à un rattachement « invité » (côté mine ou côté sous-traitant)."""
    l = _link(parent_tid, child_tid)
    if not l:
        return False, "Aucun rattachement entre ces deux entreprises."
    if l["type"] == "parraine":
        return False, "Un sous-traitant créé par la mine ne peut pas être détaché : la mine peut le suspendre."
    _update_lien(child_tid, parent_tid, lambda x: None)
    return True, "Rattachement supprimé : les données ne sont plus transmises."


def set_engins(child_tid, parent_tid, engins):
    """Engins partagés avec cette mine (None = tous). Choisi par le sous-traitant."""
    l = _link(parent_tid, child_tid)
    if not l:
        return False, "Aucun rattachement avec cette mine."
    val = None if engins is None else sorted({str(e) for e in engins if str(e).strip()})
    if l["type"] == "parraine":
        storage.update_tenant(child_tid, {"engins_parent": val})
    else:
        def _f(x):
            x["engins"] = val
            return x
        _update_lien(child_tid, parent_tid, _f)
    return True, ("Tous vos engins sont partagés avec cette mine." if val is None
                  else "%d engin(s) partagé(s) avec cette mine." % len(val))


# ---------------------------------------------------------------------------
# Invitations (sous-traitant indépendant qui a déjà son compte)
# ---------------------------------------------------------------------------
INVITATION_JOURS = 7
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _invitations():
    inv = storage.get_platform_setting("invitations_st")
    return inv if isinstance(inv, dict) else {}


def _purge(inv):
    today = date.today().isoformat()
    return {k: v for k, v in inv.items() if isinstance(v, dict) and (v.get("expire") or "") >= today}


def create_invitation(parent_tid, par=""):
    if not is_mine_account(parent_tid):
        return False, "Seule une entreprise minière peut inviter des sous-traitants.", None
    inv = _purge(_invitations())
    code = "GE-" + "".join(secrets.choice(_ALPHABET) for _ in range(4)) + "-" + "".join(secrets.choice(_ALPHABET) for _ in range(4))
    inv[code] = {"parent": storage.safe_tenant_id(parent_tid), "cree_le": date.today().isoformat(),
                 "expire": (date.today() + timedelta(days=INVITATION_JOURS)).isoformat(), "par": par}
    storage.set_platform_setting("invitations_st", inv)
    return True, "Code d'invitation créé : valable %d jours, utilisable une seule fois." % INVITATION_JOURS, code


def list_invitations(parent_tid):
    p = storage.safe_tenant_id(parent_tid)
    return sorted([{"code": k, **v} for k, v in _purge(_invitations()).items() if v.get("parent") == p],
                  key=lambda x: x["cree_le"], reverse=True)


def revoke_invitation(parent_tid, code):
    inv = _invitations()
    if code in inv and inv[code].get("parent") == storage.safe_tenant_id(parent_tid):
        del inv[code]
        storage.set_platform_setting("invitations_st", inv)
        return True, "Code d'invitation annulé."
    return False, "Code introuvable."


def accept_invitation(child_tid, code):
    """Le sous-traitant (déjà client) accepte l'invitation d'une mine."""
    code = (code or "").strip().upper()
    inv = _purge(_invitations())
    it = inv.get(code)
    if not it:
        return False, "Code d'invitation inconnu ou expiré. Demandez un nouveau code à la mine."
    parent = it["parent"]
    child = storage.safe_tenant_id(child_tid)
    if storage.tenant_profil(child) != "sous_traitant":
        return False, "Seul un compte sous-traitant peut accepter une invitation."
    if parent == child:
        return False, "Code invalide pour votre entreprise."
    if is_child(parent, child):
        return False, "Vous êtes déjà rattaché à cette mine."
    if not storage.get_tenant_record(parent):
        return False, "La mine de cette invitation n'existe plus."
    if _plein(parent):
        return False, "La mine a atteint le nombre de sous-traitants permis par son forfait : elle doit d'abord en suspendre un."
    rec = storage.get_tenant_record(child) or {}
    liens = list(rec.get("liens") or [])
    liens.append({"parent": parent, "actif": True, "engins": None, "depuis": date.today().isoformat()})
    storage.update_tenant(child, {"liens": liens})
    del inv[code]
    storage.set_platform_setting("invitations_st", inv)
    name = (storage.get_tenant_record(parent) or {}).get("name") or parent
    return True, "Vous êtes maintenant rattaché à « %s ». Choisissez ci-dessous les engins partagés avec elle." % name


def mes_mines(child_tid):
    """Côté sous-traitant : ses mines clientes."""
    reg = storage.get_tenants_registry()
    out = []
    for l in links_of(child_tid):
        out.append({**l, "name": (reg.get(l["parent"]) or {}).get("name") or l["parent"]})
    return out


# ---------------------------------------------------------------------------
# Données transmises à la mine (lecture seule)
# ---------------------------------------------------------------------------
def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def synthese_enfant(child_tid, month, engins=None):
    from datetime import date
    from .kpi import month_bounds, fleet_kpis
    from .production import load_config as pcfg, summary as psum
    start, end = month_bounds(month)
    eff = min(end, date.today().isoformat()) if start <= date.today().isoformat() else end
    prod = _safe(lambda: psum(child_tid, pcfg(child_tid), start, eff, engins=engins), {}) or {}
    flotte = _safe(lambda: (fleet_kpis(child_tid, start, eff, engins=engins) or {}).get("fleet", {}), {}) or {}
    partiel = engins is not None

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
        "partiel": partiel, "nb_engins_partages": len(engins) if partiel else None,
        # Non ventilés par engin : transmis seulement quand tout est partagé.
        "securite": {} if partiel else (_safe(sec, {}) or {}),
        "explosifs": {} if partiel else (_safe(expl, {}) or {}),
        "attachement": {} if partiel else (_safe(fin, {}) or {}),
    }


def consolidation(parent_tid, month):
    rows, tot = [], {"minerai": 0.0, "sterile": 0.0, "total": 0.0, "voyages": 0.0, "marche": 0.0, "ca": 0.0, "lti": 0, "kg": 0.0}
    for c in children(parent_tid):
        if not c["active"] and c["type"] == "invite":   # transmission suspendue
            rows.append({**c, "minerai": None, "sterile": None, "voyages": None, "marche": None, "dispo": None,
                         "uoa": None, "pannes": None, "par_jour": [], "securite": {}, "explosifs": {}, "attachement": {}})
            continue
        s = synthese_enfant(c["id"], month, c.get("engins_partages"))
        rows.append({**c, **s})
        for k in ("minerai", "sterile", "total", "voyages", "marche"):
            tot[k] += s.get(k) or 0
        tot["ca"] += (s["attachement"] or {}).get("ca") or 0
        tot["lti"] += (s["securite"] or {}).get("lti_mois") or 0
        tot["kg"] += (s["explosifs"] or {}).get("kg") or 0
    tot["ratio"] = round(tot["sterile"] / tot["minerai"], 2) if tot["minerai"] else None
    return rows, tot
