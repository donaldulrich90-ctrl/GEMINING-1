"""Vues — connexion, déconnexion, dashboard, et onglets (à venir)."""
import json
from datetime import date, datetime

from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.safestring import mark_safe

from core.auth import get_user_manager
from core.fleet import FleetManager, statut_count, col_sum_int, col_mean
from core.permissions import (TAB_BY_SLUG, authorized_tabs, can_access,
                               MINE_TYPE_LABELS, normalize_mine_type)
from core import storage


# ---------------------------------------------------------------------------
# Authentification
# ---------------------------------------------------------------------------
def login_view(request):
    if request.session.get("ge_user"):
        return redirect("dashboard")

    error = None
    if request.method == "POST":
        username = request.POST.get("username", "")
        password = request.POST.get("password", "")
        user_mgr = get_user_manager()
        user = user_mgr.verify_login(username, password)
        if user:
            tid = user.get("tenant_id") or "default"
            # Le Gestionnaire reste sur la plateforme ; les autres sur leur tenant réel
            if user.get("role") != "Gestionnaire" and tid == "__platform__":
                tid = "default"
            request.session["ge_user"] = user
            request.session["ge_tenant"] = storage.safe_tenant_id(tid) if tid != "__platform__" else "__platform__"
            if user.get("role") == "Gestionnaire":
                return redirect("console")
            nxt = request.GET.get("next") or reverse("dashboard")
            return redirect(nxt)
        error = "Identifiant ou mot de passe incorrect"

    return render(request, "login.html", {"error": error})


def logout_view(request):
    request.session.flush()
    return redirect("login")


# ---------------------------------------------------------------------------
# Dashboard (module démo — données réelles)
# ---------------------------------------------------------------------------
def dashboard_view(request):
    user = request.ge_user
    if not can_access(user, "dashboard"):
        return _forbidden(request, "dashboard")

    tenant_id = request.ge_tenant if request.ge_tenant != "__platform__" else "default"
    manager = FleetManager(tenant_id)
    rows = manager.get_summary_rows()

    total_machines = len(rows)
    machines_actives = statut_count(rows, "Active")
    machines_pannes = statut_count(rows, "Panne")
    disponibilite = round(machines_actives / total_machines * 100, 1) if total_machines else 0
    production_totale = col_sum_int(rows, "Production (T)")
    cycles_totaux = col_sum_int(rows, "Cycles")
    total_heures = col_sum_int(rows, "H. Total")
    heures_jour = col_sum_int(rows, "H. Run Jour")
    # Montants en FCFA (données stockées en USD).
    from core.market import get_exchange_rates
    _cfa = get_exchange_rates().get("CFA", 610.0)
    revenu_jour = round(col_sum_int(rows, "Rev. Jour ($)") * _cfa)
    rentabilite_totale = round(col_sum_int(rows, "Rentabilité ($)") * _cfa)
    avg_cycle = col_mean(rows, "Tps Cycle Moy (min)")
    fuel_avg = col_mean(rows, "Carburant (%)") if rows else None

    idle_count = statut_count(rows, "Idle")

    # Maintenances planifiées : dérivées de next_maintenance (persisté en base)
    active_alerts = [
        {"machine_id": m.id,
         "maintenance_type": "Préventive" + (f" • {m.next_maintenance.strftime('%d/%m')}" if m.next_maintenance else "")}
        for m in manager.machines if m.next_maintenance
    ]
    nb_alertes = len(active_alerts)
    from core.stock import StockStore
    low_stock_items = StockStore(tenant_id).get_low_stock_items()
    nb_stock_bas = len(low_stock_items)

    # Données graphiques (Plotly côté client, mêmes couleurs qu'avant)
    status_counts = {}
    for r in rows:
        status_counts[r["Statut"]] = status_counts.get(r["Statut"], 0) + 1
    prod_sorted = sorted(rows, key=lambda r: r["Production (T)"], reverse=True)[:10]
    prod_chart = {
        "ids": [r["ID"] for r in prod_sorted],
        "values": [r["Production (T)"] for r in prod_sorted],
    }

    fleet_table = [
        {
            "id": r["ID"], "type": r["Type"], "statut": r["Statut"],
            "operateur": r["Opérateur"], "production": r["Production (T)"],
            "cycles": r["Cycles"], "h_jour": r["H. Run Jour"],
            "pm": r["Prochaine PM"], "carburant": r["Carburant (%)"],
        }
        for r in rows
    ]

    # Mois en cours : indicateurs calculés sur les saisies datées (modèle de temps).
    mtd = None
    try:
        from core import kpi as _kpi_mod
        from core import production as _prod_mod
        m_start = date.today().replace(day=1).isoformat()
        m_end = date.today().isoformat()
        res = _kpi_mod.fleet_kpis(tenant_id, m_start, m_end)
        mtd = dict(res["fleet"]) if res else {}
        pcfg = _prod_mod.load_config(tenant_id)
        if _prod_mod.has_voyages(tenant_id):
            ps = _prod_mod.summary(tenant_id, pcfg, m_start, m_end)
            mtd.update({"prod_source": "voyages", "minerai": ps["minerai"], "sterile": ps["sterile"],
                        "total": ps["total"], "ratio": ps["ratio"], "onces": ps["onces"]})
        else:
            from core.db import get_connection
            with get_connection(tenant_id) as conn:
                r = conn.execute("SELECT COALESCE(SUM(production_tonnes),0) t FROM manual_entries "
                                 "WHERE entry_date >= ? AND entry_date <= ?", (m_start, m_end)).fetchone()
            mtd.update({"prod_source": "saisies", "total": round(r["t"] or 0, 1)})
        try:
            from core.usine import synthese as _usine_syn
            us = _usine_syn(tenant_id, m_start, m_end)
            if us["nb_postes"] or us["nb_coulees"]:
                mtd.update({"usine_t": us["tonnes"], "usine_oz": us["oz_coulees"], "usine_tete": us["teneur_tete"]})
        except Exception:
            pass
        mtd["mois"] = date.today().strftime("%m/%Y")
    except Exception:
        mtd = None

    _parent = storage.tenant_parent(tenant_id)
    reseau_info = None
    if _parent:
        reseau_info = {"parent_name": storage.tenant_name(_parent)}
    else:
        try:
            from core.reseau import children as _children
            _ch = _children(tenant_id)
            if _ch:
                reseau_info = {"nb_st": len(_ch)}
        except Exception:
            reseau_info = None

    context = {
        "reseau_info": reseau_info,
        "mtd": mtd,
        "today_str": date.today().strftime("%d/%m/%Y"),
        "kpi": {
            "total_machines": total_machines, "machines_actives": machines_actives,
            "machines_pannes": machines_pannes, "disponibilite": disponibilite,
            "production_totale": production_totale, "cycles_totaux": cycles_totaux,
            "total_heures": total_heures, "heures_jour": heures_jour,
            "revenu_jour": revenu_jour, "rentabilite_totale": rentabilite_totale,
            "avg_cycle": avg_cycle, "fuel_avg": fuel_avg, "idle_count": idle_count,
            "nb_alertes": nb_alertes, "nb_stock_bas": nb_stock_bas,
        },
        "active_alerts": active_alerts[:5],
        "low_stock_items": low_stock_items[:5],
        "panne_machines": [r["ID"] for r in rows if r["Statut"] == "Panne"],
        "fleet_table": fleet_table,
        "status_counts_json": mark_safe(json.dumps(status_counts)),
        "prod_chart_json": mark_safe(json.dumps(prod_chart)),
    }
    return render(request, "dashboard.html", context)


def _tenant(request):
    return request.ge_tenant if request.ge_tenant != "__platform__" else "default"


def _mine_type(request):
    """Type de mine de l'entreprise courante (pour le cloisonnement des onglets)."""
    return storage.tenant_mine_type(_tenant(request))


def _profil(request):
    """Profil de l'entreprise courante : « mine » ou « sous_traitant »."""
    return storage.tenant_profil(_tenant(request))


# ---------------------------------------------------------------------------
# CYCLES — analyse de performance de la flotte
# ---------------------------------------------------------------------------
def cycles_view(request):
    """Performance de la flotte : modèle de temps (dispo méca, UoA, EU, MTBF/MTTR)
    calculé sur les saisies datées et les engins planifiés du mois."""
    from core import kpi
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    message = None
    month = (request.GET.get("month") or date.today().strftime("%Y-%m"))[:7]
    if request.method == "POST" and can_edit:
        pm = (request.POST.get("plan_month") or month)[:7]
        if request.POST.get("action") == "planned_reset":
            kpi.clear_planned_month(tid, pm)
            message = "Engins planifiés de %s effacés : toute la flotte est comptée." % pm
        elif request.POST.get("action") == "planned":
            kpi.save_planned_month(tid, pm, request.POST.getlist("planned"))
            message = "Engins planifiés de %s enregistrés." % pm
        month = pm
    start, end = kpi.month_bounds(month)
    if request.GET.get("start") and request.GET.get("end") and request.GET.get("start") <= request.GET.get("end"):
        start, end = request.GET.get("start")[:10], request.GET.get("end")[:10]
    res = kpi.fleet_kpis(tid, start, end) or {"fleet": {}, "rows": [], "machine_ids": []}
    planned_month = kpi.load_planned(tid).get(month)
    manager = FleetManager(tid)
    rows = manager.get_summary_rows()

    # Performance par opérateur (via StaffManager)
    from core.staff import StaffManager
    sm = StaffManager(_tenant(request))
    operateurs = [e for e in sm.get_active_staff() if e.role == "Operateur"]
    op_perf = []
    for op in operateurs:
        machines_op = [r for r in rows if r["Opérateur"] == op.name]
        prod = sum(r["Production (T)"] for r in machines_op) or op.production_tonnes
        cyc = sum(r["Cycles"] for r in machines_op)
        hrs = sum(r["H. Run Jour"] for r in machines_op)
        tph = round(prod / hrs, 2) if hrs > 0 else 0
        op_perf.append({"nom": op.name, "matricule": op.matricule, "equipe": op.team,
                        "nb_machines": len(machines_op),
                        "machines": ", ".join(r["ID"] for r in machines_op) or "Aucune",
                        "cycles": int(cyc), "production": int(prod), "heures": round(hrs, 1), "tph": tph})
    op_perf.sort(key=lambda x: x["production"], reverse=True)
    for i, o in enumerate(op_perf, 1):
        o["rang"] = i

    top = [r for r in res["rows"] if r["uoa"] is not None][:10]
    ctx = {
        "message": message, "can_edit": can_edit, "month": month, "start": start, "end": end,
        "f": res["fleet"], "perf_rows": res["rows"],
        "planned_month": planned_month,
        "machines_plan": [{"id": m.id, "model": m.model, "type": m.type,
                           "checked": (planned_month is None) or (m.id in planned_month)}
                          for m in manager.machines],
        "bar_json": mark_safe(json.dumps({"ids": [r["id"] for r in top], "values": [r["uoa"] for r in top]})),
        "op_perf": op_perf,
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "cycles.html", ctx)


# ---------------------------------------------------------------------------
# CARBURANT — consommation, coûts, saisie de plein (multi-devise)
# ---------------------------------------------------------------------------
def carburant_view(request):
    """Gestion du carburant : grande mine (pétroliers, cuves) ou sous-traitant
    (fourni par la mine avec norme, ou achat propre avec indexation)."""
    from core import carburant_gestion as cg
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    who = request.ge_user.get("user", "Système")
    month = (request.GET.get("month") or date.today().strftime("%Y-%m"))[:7]
    manager = FleetManager(tid)
    machine_ids = [m.id for m in manager.machines]
    cfg = cg.load_config(tid)
    message, error = None, None
    if request.method == "POST" and can_edit:
        a, P = request.POST.get("action"), request.POST
        ok, msg = True, None
        if a == "entree":
            ok, msg = cg.add_entree(tid, cfg, P, who)
        elif a == "sortie":
            ok, msg = cg.add_sortie(tid, cfg, P, who, machine_ids)
        elif a == "jaugeage":
            ok, msg = cg.add_jaugeage(tid, P, who)
        elif a == "delete":
            cg.delete(tid, P.get("table"), P.get("rec_id")); msg = "Saisie supprimée."
        elif a == "config":
            raw = storage.load_tenant_json(tid, cg.CONFIG_FILE, {}) or {}
            raw["mode"] = P.get("mode") if P.get("mode") in cg.MODES else cfg["mode"]
            raw["fournisseurs"] = [x.strip() for x in (P.get("fournisseurs") or "").splitlines() if x.strip()]
            cuves = []
            for line in (P.get("cuves") or "").splitlines():
                parts = [x.strip() for x in line.split(";")]
                if parts and parts[0]:
                    cuves.append({"nom": parts[0][:40], "capacite": cg._num(parts[1], 0) if len(parts) > 1 else None})
            raw["cuves"] = cuves
            for k in ("beta", "tol_livraison_pct", "tol_stock_pct", "norme_valeur", "prix_refacturation", "prix_base", "part_carburant_pct"):
                raw[k] = cg._num(P.get(k), 0)
            raw["norme_type"] = P.get("norme_type") if P.get("norme_type") in cg.NORMES else "l_par_h"
            refs = {}
            for mid in machine_ids:
                v = cg._num(P.get("ref_" + mid), 0)
                if v:
                    refs[mid] = v
            raw["ref_lh"] = refs
            cg.save_config(tid, raw)
            msg = "Paramètres carburant enregistrés."
        if ok:
            message = msg
        else:
            error = msg
        cfg = cg.load_config(tid)
    s = cg.synthese(tid, month)
    try:
        from core.reseau import children
        st_names = [c["name"] for c in children(tid)]
    except Exception:
        st_names = []
    ctx = {
        "message": message, "error": error, "can_edit": can_edit, "month": month, "today": date.today().isoformat(),
        "s": s, "cfg": cfg, "modes": list(cg.MODES.items()), "normes": list(cg.NORMES.items()),
        "machines": [{"id": m.id, "model": m.model, "type": m.type, "ref": cfg["ref_lh"].get(m.id) or ""} for m in manager.machines],
        "st_names": st_names,
        "fournisseurs_txt": "\n".join(cfg["fournisseurs"]),
        "cuves_txt": "\n".join("%s;%s" % (c["nom"], int(c["capacite"]) if c["capacite"] else "") for c in cfg["cuves"]),
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "carburant.html", ctx)


# ---------------------------------------------------------------------------
# MAINTENANCE — santé du parc, planification, pannes, historique
# ---------------------------------------------------------------------------
def maintenance_view(request):
    from datetime import date, datetime
    from core import prestart
    tid = _tenant(request)
    manager = FleetManager(tid)
    message = None
    message_erreur = False
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        mid = request.POST.get("machine_id")
        who = request.ge_user.get("user", "Système")
        if action == "plan":
            d = request.POST.get("date")
            try:
                dobj = datetime.strptime(d, "%Y-%m-%d").date()
                manager.set_maintenance_date(mid, dobj, request.POST.get("type", "Maintenance préventive"), who)
                message = f"Maintenance planifiée pour {mid} le {d}."
            except (TypeError, ValueError):
                message = "Date invalide."
        elif action == "breakdown":
            manager.report_breakdown(mid, request.POST.get("reason", "Non précisé"))
            message = f"Panne signalée sur {mid}."
        elif action == "repair":
            manager.repair_machine(mid, who, request.POST.get("notes", ""))
            message = f"{mid} réparée et remise en service."
        elif action == "pm":
            manager.do_maintenance_pm(mid, request.POST.get("type", "PM 250h"), who, request.POST.get("notes", ""))
            message = f"Maintenance préventive enregistrée pour {mid}."
        elif action == "add_machine":
            newid = (request.POST.get("new_id") or "").strip()
            try:
                cap = float(request.POST.get("capacity", 0) or 0)
                rate = float(request.POST.get("hourly_rate", 150) or 150)
            except (TypeError, ValueError):
                cap, rate = 0, 150
            if newid and manager.add_machine(newid, (request.POST.get("model") or "").strip(),
                                             (request.POST.get("mtype") or "Camion").strip(), cap, rate):
                message = f"Engin {newid} ajouté à la flotte."
            else:
                message = "Échec : identifiant déjà utilisé ou champ manquant."
        elif action == "remove_machine":
            manager.remove_machine(mid)
            message = f"Engin {mid} retiré de la flotte."
        elif action in ("prestart_pec", "prestart_repare"):
            # anomalie signalée par le Prestart : prise en charge par l'atelier, puis réparation
            fid = request.POST.get("fiche_id", "")
            par = (request.POST.get("par") or "").strip() or who
            try:
                if action == "prestart_pec":
                    message = prestart.prendre_en_charge(tid, fid, par, request.POST.get("note", ""), request.POST.get("machine_id", ""),
                                                         request.POST.get("panne") == "1", request.POST.get("date", ""), fleet=manager)
                else:
                    message = prestart.reparer(tid, fid, par, request.POST.get("note", ""), request.POST.get("machine_id", ""), fleet=manager)
            except prestart.Refus as e:
                message, message_erreur = f"Prestart : {e}", True
        manager = FleetManager(tid)

    today = date.today()
    health = []
    for m in manager.machines:
        h_rest = m.get_maintenance_status()
        nm = None
        if m.next_maintenance:
            delta = (m.next_maintenance - today).days
            nm = {"date": m.next_maintenance.strftime("%d/%m/%Y"), "delta": delta}
        health.append({"id": m.id, "type": m.type, "model": m.model, "operator": m.operator,
                       "capacity": m.capacity, "hourly_rate": m.hourly_rate, "statut": m.status,
                       "engine_hours": int(m.engine_hours), "h_restantes": int(h_rest),
                       "due": h_rest <= 0, "next_maint": nm, "breakdown_reason": m.breakdown_reason})
    scheduled = [h for h in health if h["next_maint"]]
    en_panne = [h for h in health if h["statut"] == "Panne"]
    pm_due = [h for h in health if h["due"]]
    history = manager.get_maintenance_history(limit=100)
    for h in history:
        try:
            h["date_fmt"] = datetime.strptime(h["date_maintenance"], "%Y-%m-%d").strftime("%d/%m/%Y")
        except (TypeError, ValueError):
            h["date_fmt"] = h["date_maintenance"]
    ctx = {
        "message": message, "message_erreur": message_erreur, "can_edit": can_edit, "health": health,
        "prestart": prestart.anomalies(tid), "user_nom": request.ge_user.get("user", ""),
        "machine_ids": [m.id for m in manager.machines],
        "nb_scheduled": len(scheduled), "nb_panne": len(en_panne), "nb_due": len(pm_due),
        "scheduled": scheduled, "history": history, "today": today.strftime("%Y-%m-%d"),
    }
    return render(request, "maintenance.html", ctx)


# ---------------------------------------------------------------------------
# MARCHÉ OR — cours de l'or + taux de change
# ---------------------------------------------------------------------------
def marche_or_view(request):
    from core.market import get_exchange_rates, get_gold_price
    rates = get_exchange_rates()
    gold = get_gold_price()
    oz = gold.get("price_per_ounce_usd")
    gram = (oz / 31.1035) if oz else None
    ctx = {"rates": rates, "has_gold": bool(oz), "status": gold.get("status", "indisponible"),
           "source": gold.get("source", ""),
           "oz_usd": round(oz, 2) if oz else None, "gram_usd": round(gram, 2) if gram else None,
           "gram_cfa": round(gram * rates["CFA"], 0) if gram else None,
           "oz_cfa": round(oz * rates["CFA"], 0) if oz else None,
           "ts": gold["timestamp"].strftime("%d/%m/%Y %H:%M") if gold.get("timestamp") else ""}
    return render(request, "marche_or.html", ctx)


# ---------------------------------------------------------------------------
# ADMIN — gestion des utilisateurs (CRUD)
# ---------------------------------------------------------------------------
ROLES = ["Administrateur", "Ingenieur", "RH", "Invite", "Superviseur Production",
         "Superviseur Mecanicien", "Operateur"]
PERM_TABS = [("dashboard", "Dashboard"), ("cycles", "Cycles"), ("souterrain", "Exploitation souterraine"), ("carriere", "Carrière"), ("carburant", "Carburant"),
             ("maintenance", "Maintenance"), ("stock", "Stock"), ("carte", "Carte"),
             ("finance", "Finance"), ("rh", "RH"), ("admin", "Admin"),
             ("donnees_ingenierie", "Ingénierie"), ("validation_operateur", "Validation"),
             ("messagerie", "Messagerie"), ("sst", "SST")]


def admin_view(request):
    user = request.ge_user
    tid = _tenant(request)
    if not user.get("permissions", {}).get("can_add_users") and user.get("role") != "Administrateur":
        return _forbidden(request, "admin")
    um = get_user_manager()
    message = None
    if request.method == "POST":
        action = request.POST.get("action")
        uname = (request.POST.get("username") or "").strip()
        if action == "logo":
            f = request.FILES.get("logo")
            if f:
                ok, message = storage.save_tenant_logo(tid, f)
            else:
                message = "Aucun fichier sélectionné."
        elif action == "logo_delete":
            storage.delete_tenant_logo(tid)
            message = "Logo de l'entreprise supprimé."
        elif action == "add":
            role = request.POST.get("role", "Invite")
            perms = None
            if request.POST.get("custom_perms"):
                base = um.default_permissions.get(role, um.default_permissions["Invite"]).copy()
                for key, _ in PERM_TABS:
                    base[key] = request.POST.get("perm_" + key) == "on"
                perms = base
            ok = um.add_user(uname, request.POST.get("password", ""), role, perms, tid)
            message = f"Utilisateur « {uname} » créé." if ok else f"Échec : « {uname} » existe déjà ou champ manquant."
        elif action == "edit":
            ok = um.update_user(uname, password=request.POST.get("password") or None,
                                role=request.POST.get("role") or None)
            message = f"Utilisateur « {uname} » mis à jour." if ok else "Utilisateur introuvable."
        elif action == "delete":
            ok = um.delete_user(uname)
            message = f"Utilisateur « {uname} » supprimé." if ok else "Suppression impossible (compte protégé)."
        um = get_user_manager()

    users = [u for u in um.users_db if storage.safe_tenant_id(u.get("tenant_id", "default")) == tid]
    roles_count = {}
    for u in users:
        roles_count[u.get("role")] = roles_count.get(u.get("role"), 0) + 1
    ctx = {"message": message, "users": users, "roles": ROLES, "perm_tabs": PERM_TABS,
           "roles_count": roles_count, "total_users": len(users)}
    return render(request, "admin.html", ctx)


# ---------------------------------------------------------------------------
# RH — gestion du personnel
# ---------------------------------------------------------------------------
def rh_view(request):
    from core.staff import StaffManager, ROLES_RH, SHIFTS
    from datetime import datetime
    tid = _tenant(request)
    sm = StaffManager(tid)
    message = None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        mat = request.POST.get("matricule")
        if action == "add":
            name = (request.POST.get("name") or "").strip()
            da = None
            try:
                if request.POST.get("date_arrivee"):
                    da = datetime.strptime(request.POST["date_arrivee"], "%Y-%m-%d").date()
            except ValueError:
                da = None
            if name:
                sm.add_employee(name, request.POST.get("role", "Operateur"),
                                request.POST.get("team", "A"), request.POST.get("shift", "Standard"),
                                date_arrivee=da)
                message = f"Employé « {name} » ajouté."
        elif action == "deactivate":
            sm.desactiver_employee(mat); message = "Employé désactivé."
        elif action == "reactivate":
            sm.reactiver_employee(mat); message = "Employé réactivé."
        elif action == "delete":
            sm.remove_employee(mat); message = "Employé supprimé."
        elif action == "presence":
            st = request.POST.get("statut", "present")
            sm.enregistrer_presence(mat, st, retard=(st == "retard"))
            message = "Présence enregistrée."
        sm = StaffManager(tid)

    active = sm.get_active_staff()
    ctx = {
        "message": message, "can_edit": can_edit,
        "active": active, "inactive": sm.get_inactive_staff(),
        "teams": sm.teams(), "roles": ROLES_RH, "shifts": SHIFTS,
        "rank_anc": sm.get_classement_anciennete()[:10],
        "rank_prod": sm.get_classement_production()[:10],
        "rank_assi": sm.get_classement_assiduite()[:10],
        "nb_active": len(active), "nb_operateurs": len([e for e in active if e.role == "Operateur"]),
        "today": date.today().strftime("%Y-%m-%d"),
    }
    return render(request, "rh.html", ctx)


# ---------------------------------------------------------------------------
# POINTAGE — empreinte digitale (pointeuses ZKTeco, protocole ADMS)
# ---------------------------------------------------------------------------
def pointage_view(request):
    import csv
    from datetime import datetime as _dtm
    from django.http import HttpResponse as _Http
    from core import pointage as pt
    from core.staff import StaffManager, SHIFTS
    tid = _tenant(request)
    user = request.ge_user
    who = user.get("user", "")
    perms = user.get("permissions", {}) or {}
    can_edit = perms.get("can_modify_data", False) is not False
    is_admin = bool(perms.get("admin")) or user.get("role") == "Administrateur"
    sm = StaffManager(tid)
    message = error = None
    today = date.today()

    def _d(v, default):
        try:
            return _dtm.strptime(v, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return default

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        if action == "add_device" and is_admin:
            ok, msg = pt.add_device(tid, request.POST.get("sn"), request.POST.get("nom", ""), who)
            message, error = (msg, None) if ok else (None, msg)
        elif action == "remove_device" and is_admin:
            pt.remove_device(tid, request.POST.get("sn", "")); message = "Pointeuse retirée (ses pointages déjà reçus sont conservés)."
        elif action == "set_pin":
            ok, msg = sm.set_pin(request.POST.get("matricule"), request.POST.get("pin"))
            message, error = (msg, None) if ok else (None, msg)
        elif action == "manuel":
            ok, msg = pt.add_manual(tid, request.POST.get("pin", ""), request.POST.get("horodatage", ""),
                                    request.POST.get("statut", "255"), request.POST.get("motif", ""), who)
            message, error = (msg, None) if ok else (None, msg)
        elif action == "config" and is_admin:
            cfg = pt.load_config(tid)
            cfg["horaires"] = {s: (request.POST.get("h_" + s) or "").strip() for s in SHIFTS if (request.POST.get("h_" + s) or "").strip()}
            try:
                cfg["tolerance_min"] = max(0, int(request.POST.get("tolerance_min") or 0))
            except ValueError:
                pass
            pt.save_config(tid, cfg); message = "Horaires enregistrés."
        sm = StaffManager(tid)

    jour = _d(request.GET.get("jour"), today)
    du = _d(request.GET.get("du"), pt.week_start(today))
    au = _d(request.GET.get("au"), today)
    if au < du:
        du, au = au, du
    cfg = pt.load_config(tid)
    staff = sm.get_active_staff()
    rows, inconnus = pt.journee(tid, staff, jour, cfg)
    rec = pt.recap(tid, staff, du, au)

    if request.GET.get("export") == "csv":
        resp = _Http(content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="pointage_{du}_{au}.csv"'
        resp.write("\ufeff")
        w = csv.writer(resp, delimiter=";")
        w.writerow(["Matricule", "Nom", "Poste", "N° pointeuse", "Jours pointés", "Heures", "Pointages incomplets", "Heures au-delà de 40 h/sem."])
        for r in rec:
            w.writerow([r["emp"].matricule, r["emp"].name, r["emp"].role, r["pin"], r["jours"],
                        str(r["heures"]).replace(".", ","), r["incomplets"], str(r["au_dela"]).replace(".", ",")])
        return resp

    devices = pt.list_devices(tid)
    kpi = {
        "presents": sum(1 for r in rows if r["statut"] == "Présent"),
        "pointes": sum(1 for r in rows if r["n"]),
        "non_pointes": sum(1 for r in rows if not r["n"]),
        "incomplets": sum(1 for r in rows if r["statut"] == "Pointage incomplet"),
        "retards": sum(1 for r in rows if r["retard"]),
        "actifs": len(staff),
    }
    ctx = {
        "message": message, "error": error, "can_edit": can_edit, "is_admin": is_admin,
        "rows": rows, "inconnus": inconnus, "rec": rec, "kpi": kpi, "devices": devices,
        "jour": jour.strftime("%Y-%m-%d"), "is_today": jour == today, "du": du.strftime("%Y-%m-%d"), "au": au.strftime("%Y-%m-%d"),
        "staff": staff, "shifts": SHIFTS, "cfg": cfg, "has_horaires": bool(cfg.get("horaires")),
        "host": request.get_host().split(":")[0], "now_local": _dtm.now().strftime("%Y-%m-%dT%H:%M"),
        "staff_pins": [{"e": e, "pin": (e.pin or pt.default_pin(e.matricule)), "explicite": bool(e.pin)} for e in staff],
    }
    return render(request, "pointage.html", ctx)


# ---------------------------------------------------------------------------
# STOCK — pièces de rechange
# ---------------------------------------------------------------------------
def stock_view(request):
    from core.stock import StockStore, catalog_names
    tid = _tenant(request)
    store = StockStore(tid)
    message = None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        part = request.POST.get("piece")
        who = request.ge_user.get("user", "Système")
        try:
            qty = float(request.POST.get("quantite", 0))
        except (TypeError, ValueError):
            qty = 0
        if action == "entry" and part and qty > 0:
            store.add_entry(part, qty, request.POST.get("reference", ""), request.POST.get("notes", ""), who)
            message = f"Entrée : +{qty:.0f} × {part}."
        elif action == "exit" and part and qty > 0:
            ok = store.remove_entry(part, qty, request.POST.get("reference", ""), request.POST.get("notes", ""), who)
            message = f"Sortie : -{qty:.0f} × {part}." if ok else "Stock insuffisant."
        elif action == "config" and part:
            try:
                seuil = float(request.POST.get("seuil_min", 5))
            except (TypeError, ValueError):
                seuil = 5
            store.set_level(part, qty, seuil, request.POST.get("unite", "unité"))
            message = f"Stock configuré : {part}."
        store = StockStore(tid)

    rows = store.rows()
    ctx = {
        "message": message, "can_edit": can_edit, "rows": rows,
        "low": store.get_low_stock_items(), "movements": store.movements[:100],
        "catalog": catalog_names(), "known_parts": [r["nom"] for r in rows],
        "nb_refs": len(rows), "nb_low": len(store.get_low_stock_items()),
        "total_units": sum(r["quantite"] for r in rows),
    }
    return render(request, "stock.html", ctx)


# ---------------------------------------------------------------------------
# FINANCE — contrats miniers, revenus, profil entreprise, factures
# ---------------------------------------------------------------------------
def finance_view(request):
    from core.finance import ContractManager, collect_fuel_expenses, _COMPANY_FIELDS
    from datetime import date, datetime
    tid = _tenant(request)
    cm = ContractManager(tid)
    message = None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        if action == "add_contract":
            try:
                somme = float(request.POST.get("somme") or 0) or None
            except ValueError:
                somme = None
            try:
                rate = float(request.POST.get("rate", 0))
            except ValueError:
                rate = 0
            ok = cm.add_contract(request.POST.get("contract_id", "").strip(),
                                 request.POST.get("name", "").strip(),
                                 request.POST.get("contract_type", "BCM"),
                                 rate, request.POST.get("currency", "USD"),
                                 somme, request.POST.get("client", "").strip())
            message = "Contrat ajouté." if ok else "Échec : ID déjà utilisé ou champ manquant."
        elif action == "update_rate":
            try:
                rate = float(request.POST.get("rate", 0))
            except ValueError:
                rate = 0
            cm.update_rate(request.POST.get("contract_id"), rate, request.POST.get("currency", "USD"))
            message = "Taux mis à jour."
        elif action == "toggle":
            cm.toggle_active(request.POST.get("contract_id")); message = "Statut du contrat modifié."
        elif action == "company":
            for f in _COMPANY_FIELDS:
                setattr(cm.company_info, f, request.POST.get(f, "") or "")
            from core.finance import save_company
            save_company(cm.company_info, tid)
            message = "Fiche entreprise enregistrée."
        cm = ContractManager(tid)

    manager = FleetManager(tid)
    cm.update_from_fleet(manager)
    summary = cm.revenue_summary()

    # Dépenses carburant : mois en cours par défaut
    today = date.today()
    try:
        sd = datetime.strptime(request.GET.get("start", ""), "%Y-%m-%d").date()
    except ValueError:
        sd = today.replace(day=1)
    try:
        ed = datetime.strptime(request.GET.get("end", ""), "%Y-%m-%d").date()
    except ValueError:
        ed = today
    fuel_total, fuel_rows = collect_fuel_expenses(tid, sd, ed)

    contracts = []
    for c in cm.contracts:
        contracts.append({
            "id": c.contract_id, "name": c.name, "client": c.client_name or "—",
            "type": "BCM" if c.contract_type == "BCM" else "Horaire",
            "rate": f"{c.original_rate:,.2f} {c.rate_currency}", "rate_usd": round(c.rate, 2),
            "somme": c.somme_negociee, "active": c.active,
            "vol_jour": round(c.volume_jour, 1), "vol_mois": round(c.volume_mois, 1),
            "h_jour": round(c.heures_jour, 1), "h_mois": round(c.heures_mois, 1),
            "rev_jour": round(c.revenu_jour), "rev_mois": round(c.revenu_mois),
            "rev_annee": round(c.revenu_annee), "is_bcm": c.contract_type == "BCM",
        })
    net = summary["mois"] - fuel_total

    # ── Rentabilité & coût/rendement en FCFA ────────────────────────────────
    # Les montants sont stockés en USD (saisie multi-devise convertie à l'entrée).
    # On convertit en FCFA pour l'affichage via le taux de change courant.
    from core.market import get_exchange_rates
    from core.engineering import get_period_report
    cfa = get_exchange_rates().get("CFA", 610.0)
    pr_rows, pr_tot = get_period_report(tid, sd.strftime("%Y-%m-%d"), ed.strftime("%Y-%m-%d"))
    renta_rows = []
    for r in pr_rows:
        cout_fcfa = (r.get("cout_usd") or 0) * cfa
        prod = r.get("prod") or 0
        cyc = r.get("cyc") or 0
        renta_rows.append({
            "machine": r.get("machine_id"),
            "prod": round(prod, 1),
            "cycles": int(cyc),
            "litres": round(r.get("fuel") or 0),
            "cout_fcfa": round(cout_fcfa),
            "cpt_fcfa": round(cout_fcfa / prod) if prod > 0 else 0,
            "cpc_fcfa": round(cout_fcfa / cyc) if cyc > 0 else 0,
            "lpt": r.get("lpt") or 0,
        })
    renta_tot = {
        "prod": round(pr_tot.get("prod") or 0, 1),
        "cycles": int(pr_tot.get("cyc") or 0),
        "litres": round(pr_tot.get("fuel") or 0),
        "cout_fcfa": round((pr_tot.get("cout_usd") or 0) * cfa),
        "cpt_fcfa": round((pr_tot.get("cpt_usd") or 0) * cfa),
        "cpc_fcfa": round((pr_tot.get("cpc_usd") or 0) * cfa),
    }

    ctx = {
        "message": message, "can_edit": can_edit, "summary": summary,
        "contracts": contracts, "company": cm.company_info,
        "fuel_total": round(fuel_total), "fuel_rows": fuel_rows,
        "period_start": sd.strftime("%Y-%m-%d"), "period_end": ed.strftime("%Y-%m-%d"),
        "net_mois": round(net),
        # FCFA
        "cfa_rate": round(cfa),
        "rev_mois_fcfa": round(summary["mois"] * cfa),
        "fuel_total_fcfa": round(fuel_total * cfa),
        "net_fcfa": round(net * cfa),
        "renta_rows": renta_rows, "renta_tot": renta_tot,
    }
    return render(request, "finance.html", ctx)


def invoice_view(request, cid):
    from core.finance import ContractManager
    from datetime import datetime
    tid = _tenant(request)
    cm = ContractManager(tid)
    cm.update_from_fleet(FleetManager(tid))
    c = cm.get_contract(cid)
    if not c:
        return _forbidden(request, "finance")
    period = request.GET.get("period", "mois")
    if c.contract_type == "BCM":
        qty, unit = {"jour": c.volume_jour, "semaine": c.volume_semaine,
                     "mois": c.volume_mois, "annee": c.volume_annee}.get(period, c.volume_mois), "BCM"
    else:
        qty, unit = {"jour": c.heures_jour, "semaine": c.heures_semaine,
                     "mois": c.heures_mois, "annee": c.heures_annee}.get(period, c.heures_mois), "heures"
    amount = {"jour": c.revenu_jour, "semaine": c.revenu_semaine,
              "mois": c.revenu_mois, "annee": c.revenu_annee}.get(period, c.revenu_mois)
    ctx = {"c": c, "ci": cm.company_info, "period": period, "qty": round(qty, 2),
           "unit": unit, "amount": round(amount, 2), "today": datetime.now().strftime("%d/%m/%Y"),
           "num": f"FAC-{c.contract_id}-{datetime.now().strftime('%Y%m')}"}
    return render(request, "invoice.html", ctx)


# ---------------------------------------------------------------------------
# RAPPORT INGÉNIERIE — production sur une période (imprimable → PDF)
# ---------------------------------------------------------------------------
def rapport_view(request):
    """Rapport de production par engin sur une période. Accessible aux ingénieurs."""
    from core.engineering import get_period_report
    from core.finance import load_company
    from datetime import date, datetime
    import calendar
    user = request.ge_user
    perms = user.get("permissions", {})
    if not (perms.get("donnees_ingenierie") or perms.get("dashboard")):
        return _forbidden(request, "ingenierie")
    tid = _tenant(request)

    today = date.today()
    first = today.replace(day=1)
    try:
        start = datetime.strptime(request.GET.get("start", ""), "%Y-%m-%d").date()
    except ValueError:
        start = first
    try:
        end = datetime.strptime(request.GET.get("end", ""), "%Y-%m-%d").date()
    except ValueError:
        end = today
    if end < start:
        start, end = end, start

    rows, tot = get_period_report(tid, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    ci = load_company(tid)
    chart_rows = [{
        "id": r["machine_id"],
        "prod": round(r["prod"], 1),
        "fuel": round(r["fuel"], 1),
        "cyc": int(r["cyc"]),
        "tph": r["tph"],
        "lpt": r["lpt"],
        "h": round(r["h"], 1),
    } for r in rows]
    ctx = {
        "rows": rows, "tot": tot, "ci": ci,
        "rows_chart_json": mark_safe(json.dumps(chart_rows)),
        "start": start.strftime("%Y-%m-%d"), "end": end.strftime("%Y-%m-%d"),
        "start_fr": start.strftime("%d/%m/%Y"), "end_fr": end.strftime("%d/%m/%Y"),
        "today": today.strftime("%d/%m/%Y"),
        "generated_by": user.get("user", ""),
        "num": f"RAP-{start.strftime('%Y%m%d')}-{end.strftime('%Y%m%d')}",
        "print": request.GET.get("print") == "1",
    }
    return render(request, "rapport.html", ctx)


# ---------------------------------------------------------------------------
# FACTURE MENSUELLE — consolidée pour la mine (fin de mois, admin)
# ---------------------------------------------------------------------------
def facture_mensuelle_view(request):
    """Facture mensuelle consolidée (tous contrats actifs). Réservée à l'admin."""
    from core.finance import ContractManager
    from datetime import datetime
    if not request.ge_user.get("permissions", {}).get("admin"):
        return _forbidden(request, "finance")
    tid = _tenant(request)
    cm = ContractManager(tid)
    cm.update_from_fleet(FleetManager(tid))

    month = request.GET.get("month") or datetime.now().strftime("%Y-%m")
    client_filter = (request.GET.get("client") or "").strip()

    lines = []
    for c in cm.contracts:
        if not c.active:
            continue
        if client_filter and (c.client_name or "") != client_filter:
            continue
        if c.contract_type == "BCM":
            qty, unit = round(c.volume_mois, 2), "BCM"
        else:
            qty, unit = round(c.heures_mois, 2), "heures"
        amount = round(c.revenu_mois, 2)
        lines.append({"contract_id": c.contract_id, "name": c.name,
                      "client": c.client_name or "—", "type": c.contract_type,
                      "qty": qty, "unit": unit, "rate": round(c.rate, 2), "amount": amount})
    total = round(sum(x["amount"] for x in lines), 2)
    clients = sorted({(c.client_name or "—") for c in cm.contracts if c.active})
    try:
        month_fr = datetime.strptime(month, "%Y-%m").strftime("%m/%Y")
    except ValueError:
        month_fr = month
    ctx = {
        "lines": lines, "total": total, "ci": cm.company_info,
        "month": month, "month_fr": month_fr, "clients": clients,
        "client_filter": client_filter,
        "today": datetime.now().strftime("%d/%m/%Y"),
        "num": f"FACM-{month.replace('-', '')}" + (f"-{client_filter}" if client_filter else ""),
        "generated_by": request.ge_user.get("user", ""),
        "print": request.GET.get("print") == "1",
    }
    return render(request, "facture_mensuelle.html", ctx)


# ---------------------------------------------------------------------------
# CARTE — positions GPS des engins
# ---------------------------------------------------------------------------
def carte_view(request):
    manager = FleetManager(_tenant(request))
    machines = []
    for m in manager.machines:
        machines.append({"id": m.id, "type": m.type, "statut": m.status,
                         "lat": m.lat, "lon": m.lon, "operateur": m.operator,
                         "production": int(m.production_tonnes)})
    center_lat = sum(m["lat"] for m in machines) / len(machines) if machines else 12.37
    center_lon = sum(m["lon"] for m in machines) / len(machines) if machines else -1.53
    ctx = {
        "machines_json": mark_safe(json.dumps(machines)),
        "machines": machines,
        "center": mark_safe(json.dumps({"lat": center_lat, "lon": center_lon})),
        "nb": len(machines),
        "nb_active": sum(1 for m in machines if m["statut"] == "Active"),
        "nb_panne": sum(1 for m in machines if m["statut"] == "Panne"),
    }
    return render(request, "carte.html", ctx)


# ---------------------------------------------------------------------------
# DONNÉES INGÉNIERIE — saisie manuelle production / heures / carburant
# ---------------------------------------------------------------------------
def ingenierie_view(request):
    from core.engineering import apply_manual_entry, get_manual_entries_history, get_daily_summary
    from datetime import date, datetime
    tid = _tenant(request)
    manager = FleetManager(tid)
    message = None
    computed = None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        def _f(name):
            try:
                return float(request.POST.get(name, 0) or 0)
            except (TypeError, ValueError):
                return 0
        if request.POST.get("action", "") == "factors":
            from core.engineering import save_availability_factors
            ok, message, computed = save_availability_factors(
                tid, request.POST.get("machine_id"),
                request.POST.get("period_start", ""), request.POST.get("period_end", ""),
                _f("reference_hours"), _f("target_availability"),
                _f("utilization_factor"), _f("load_factor"),
                request.POST.get("notes", ""), request.ge_user.get("user", "Système"))
        elif request.POST.get("action", "") == "incident":
            from core.engineering import save_shift_incident
            ok, message, computed = save_shift_incident(
                tid, request.POST.get("machine_id"),
                request.POST.get("entry_date") or date.today().strftime("%Y-%m-%d"),
                request.POST.get("shift", "Jour"),
                request.POST.get("incident_type", "Panne"),
                request.POST.get("start_time", ""), request.POST.get("end_time", ""),
                _f("duration_hours"),
                request.POST.get("production_impact", ""),
                request.POST.get("measures_next_shift", ""),
                request.ge_user.get("user", "Système"))
            manager = FleetManager(tid)
        else:
            m = manager.get(request.POST.get("machine_id"))
            if m:
                ok, message, computed = apply_manual_entry(
                    m, request.POST.get("shift", "Jour"),
                    request.POST.get("entry_date") or date.today().strftime("%Y-%m-%d"),
                    _f("h_debut"), _f("h_fin"), _f("production"), _f("fuel"),
                    request.POST.get("period", "Journalière"), _f("fuel_price") or 1.5,
                    request.ge_user.get("user", "Système"),
                    voyages=_f("voyages"), facteur=_f("facteur"))
                manager = FleetManager(tid)

    try:
        rep = datetime.strptime(request.GET.get("date", ""), "%Y-%m-%d").date()
    except ValueError:
        rep = date.today()
    by_shift, tot = get_daily_summary(tid, rep.strftime("%Y-%m-%d"))
    history = get_manual_entries_history(tid, limit=60)
    from core.engineering import get_shift_incidents, get_incidents_daily_downtime
    incidents = get_shift_incidents(tid, limit=60)
    downtime = get_incidents_daily_downtime(tid, rep.strftime("%Y-%m-%d"))
    from core.engineering import get_availability_report
    try:
        av_end = datetime.strptime(request.GET.get("av_end", ""), "%Y-%m-%d").date()
    except ValueError:
        av_end = date.today()
    try:
        av_start = datetime.strptime(request.GET.get("av_start", ""), "%Y-%m-%d").date()
    except ValueError:
        av_start = av_end.replace(day=1)
    avail, avail_tot = get_availability_report(tid, av_start.strftime("%Y-%m-%d"), av_end.strftime("%Y-%m-%d"))
    av_active = bool(request.GET.get("av_start")) or (request.method == "POST" and request.POST.get("action") == "factors")
    dispo_idx = 5 if can_edit else 4
    machines = [{"id": m.id, "model": m.model, "type": m.type, "engine_hours": int(m.engine_hours),
                 "production": int(m.production_tonnes), "cons_jour": int(m.cons_jour)}
                for m in manager.machines]
    ctx = {"message": message, "computed": computed, "can_edit": can_edit,
           "machines": machines, "machine_ids": [m["id"] for m in machines],
           "by_shift": by_shift, "tot": tot, "history": history,
           "incidents": incidents, "downtime": downtime,
           "avail": avail, "avail_tot": avail_tot, "av_active": av_active, "dispo_idx": dispo_idx,
           "av_start": av_start.strftime("%Y-%m-%d"), "av_end": av_end.strftime("%Y-%m-%d"),
           "report_date": rep.strftime("%Y-%m-%d"), "today": date.today().strftime("%Y-%m-%d")}
    return render(request, "ingenierie.html", ctx)


# ---------------------------------------------------------------------------
# SST — santé & sécurité au travail
# ---------------------------------------------------------------------------
def sst_view(request):
    from core import sst as sstmod
    from core.staff import StaffManager
    from datetime import date
    tid = _tenant(request)
    message = None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        who = request.ge_user.get("user", "Système")
        if action == "entry":
            desc = (request.POST.get("description") or "").strip()
            if desc:
                sstmod.add_entry(tid, request.POST.get("type", "Autre"),
                                 request.POST.get("date") or date.today().isoformat(),
                                 (request.POST.get("lieu") or "").strip(),
                                 request.POST.get("gravite", "Faible"), desc, who)
                message = "Fiche SST enregistrée."
        elif action in ("evenement", "close_action", "heures", "permis", "close_permis", "cancel_permis"):
            from core import securite as sec
            P = request.POST
            ok, msg = True, None
            if action == "evenement":
                ok, msg = sec.add_evenement(tid, P, who)
            elif action == "close_action":
                sec.close_action(tid, P.get("rec_id")); msg = "Action clôturée."
            elif action == "heures":
                ok, msg = sec.set_heures(tid, P.get("mois"), P.get("effectif"), P.get("heures"), P.get("note"), who)
            elif action == "permis":
                ok, msg = sec.add_permis(tid, P, who)
            else:
                sec.close_permis(tid, P.get("rec_id"), who, "Annulé" if action == "cancel_permis" else "Clos")
                msg = "Permis annulé." if action == "cancel_permis" else "Permis clôturé."
            message = msg if ok else "⚠ " + msg
        elif action == "check":
            cond = (request.POST.get("conducteur") or "").strip()
            veh = (request.POST.get("vehicule") or "").strip()
            insp = request.POST.get("insp") == "on"
            t5 = request.POST.get("take5") == "on"
            fr = request.POST.get("frein") == "on"
            if cond and veh and (insp or t5 or fr):
                sstmod.add_check(tid, cond, request.POST.get("matricule") or None, veh,
                                 insp, t5, fr, (request.POST.get("notes") or "").strip(),
                                 request.POST.get("date") or date.today().isoformat(), who)
                message = f"Contrôles enregistrés pour {cond}."
            else:
                message = "Indiquez le conducteur, le véhicule et au moins un contrôle."

    entries = sstmod.load_entries(tid)
    checks = sstmod.load_checks(tid)
    staff = StaffManager(tid).get_active_staff()
    ctx = {
        "message": message, "can_edit": can_edit,
        "types": sstmod.TYPES, "gravites": sstmod.GRAVITES,
        "entries": entries[:50], "checks": checks[:50],
        "checks_summary": sstmod.checks_summary(checks),
        "staff": [{"name": e.name, "matricule": e.matricule, "machine": e.assigned_machine} for e in staff],
        "nb_fiches": len(entries), "nb_checks": len(checks),
        "nb_incidents": sum(1 for e in entries if "incident" in (e.get("type") or "").lower() or "accident" in (e.get("type") or "").lower()),
        "nb_recent": sstmod.count_recent(checks, ["date_controle", "ts"], 30),
        "today": date.today().isoformat(), "this_month": date.today().strftime("%Y-%m"),
    }
    from core import securite as sec
    from core import prestart
    ctx.update({"sec": sec.indicateurs(tid), "sec_classes": sec.CLASSES, "permis_types": sec.PERMIS_TYPES,
                "prestart": prestart.resume(tid)})
    return render(request, "sst.html", ctx)


# ---------------------------------------------------------------------------
# MESSAGERIE — messages, communiqués, bandeau
# ---------------------------------------------------------------------------
def messagerie_view(request):
    from core import messaging
    tid = _tenant(request)
    me = request.ge_user.get("user", "")
    is_admin = bool(request.ge_user.get("permissions", {}).get("admin"))
    message = None

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "send":
            body = (request.POST.get("body") or "").strip()
            to = request.POST.get("dest") or "__team__"
            if body:
                messaging.add_message(tid, me, to, body, "message")
                message = "Message envoyé."
        elif action == "communique" and is_admin:
            title = (request.POST.get("title") or "").strip()
            body = (request.POST.get("body") or "").strip()
            if body:
                block = (f"**{title}**\n\n" if title else "") + body
                messaging.add_message(tid, me, "__all__", block, "communique")
                message = "Communiqué publié."
        elif action == "banner" and is_admin:
            messaging.save_banner(tid, request.POST.get("banner_text", ""),
                                  request.POST.get("banner_active") == "on")
            message = "Bandeau mis à jour."

    all_msgs = messaging.load_messages(tid)
    visible = [m for m in all_msgs if messaging.visible_for_user(m, me)]
    visible.sort(key=lambda x: x.get("ts", ""), reverse=True)
    from core.auth import get_user_manager
    users = [u["user"] for u in get_user_manager().users_in_tenant(tid) if u["user"] != me]
    for m in visible:
        m["ts_fmt"] = m.get("ts", "")[:16].replace("T", " ")
        m["to_lbl"] = "Salon équipe" if m.get("to") == "__team__" else ("Toute l'entreprise" if m.get("to") == "__all__" else m.get("to"))
    ctx = {
        "message": message, "is_admin": is_admin, "me": me, "users": users,
        "communiques": [m for m in visible if m.get("kind") == "communique"][:15],
        "thread": [m for m in visible if m.get("kind") != "communique"][:40],
        "banner": messaging.load_banner(tid),
    }
    # La consultation de la messagerie remet le compteur d'alertes à zéro.
    try:
        messaging.mark_read(tid, me)
    except Exception:
        pass
    return render(request, "messagerie.html", ctx)


# ---------------------------------------------------------------------------
# VALIDATION OPÉRATEUR — chargement → déchargement
# ---------------------------------------------------------------------------
def validation_view(request):
    from core import operators
    tid = _tenant(request)
    me = request.ge_user.get("user", "")
    message = None

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "load":
            truck = request.POST.get("truck")
            if truck:
                operators.add_loading(tid, me, truck, request.POST.get("mineral_type", ""),
                                      request.POST.get("grade", ""), request.POST.get("destination", ""))
                message = f"Chargement validé pour {truck} — notification envoyée."
                # Option (Production › configuration) : chaque chargement validé compte comme un voyage.
                try:
                    from core import production as prod
                    pcfg = prod.load_config(tid)
                    if pcfg["voyages_depuis_validation"]:
                        code = prod.VALIDATION_MAP.get(request.POST.get("mineral_type", ""), "")
                        ok, msg, _r = prod.add_voyage(
                            tid, pcfg, FleetManager(tid).get(truck), None,
                            "Jour" if 6 <= datetime.now().hour < 18 else "Nuit",
                            "", "", code, request.POST.get("destination", ""), 1,
                            note="Validation opérateur — teneur : " + request.POST.get("grade", ""),
                            saisi_par=me, source_ref="validation")
                        message += (" Voyage compté en production." if ok else " ⚠ Voyage non compté : " + msg)
                except Exception:
                    pass
        elif action == "ack":
            if operators.acknowledge(tid, request.POST.get("notif_id"), me):
                message = "Ordre de déchargement acquitté."

    manager = FleetManager(tid)
    ctx = {
        "message": message,
        "trucks": [m.id for m in manager.machines if m.type in ("Dumper", "Camion")] or [m.id for m in manager.machines],
        "mineral_types": operators.MINERAL_TYPES, "grades": operators.GRADES,
        "pending": operators.pending(tid), "recent": operators.recent(tid, 40),
        "nb_pending": len(operators.pending(tid)),
    }
    return render(request, "validation.html", ctx)


# ---------------------------------------------------------------------------
# CONSOLE GESTIONNAIRE — plateforme SaaS (multi-entreprises)
# ---------------------------------------------------------------------------
def console_view(request):
    from core.auth import get_user_manager
    from datetime import date
    if request.ge_user.get("role") != "Gestionnaire":
        return _forbidden(request, "console")
    um = get_user_manager()
    message = request.session.pop("console_flash", None)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "dropbox_deconnecter":
            from core import dropbox_dest as _dbx
            _dbx.disconnect()
            message = "Dropbox déconnecté : les sauvegardes ne sont plus envoyées sur Dropbox."
        elif action == "create_client":
            from core import reseau as _rs
            profil = request.POST.get("profil")
            plan = (request.POST.get("plan") or "").strip().lower()
            name = (request.POST.get("name") or "").strip()
            adm_u = (request.POST.get("admin_user") or "").strip()
            adm_p = (request.POST.get("admin_pass") or "").strip()
            type_mine = normalize_mine_type(request.POST.get("type_mine"))
            if not name or not adm_u or not adm_p:
                message = "Nom d'entreprise, identifiant et mot de passe admin requis."
            elif not type_mine:
                message = "Le type de mine (ciel ouvert, souterraine ou carrière) est obligatoire."
            elif profil not in ("mine", "sous_traitant"):
                message = "Le type de compte (mine ou sous-traitant indépendant) est obligatoire."
            elif _rs.famille_du_plan(plan) != profil:
                message = "Le forfait « %s » n'appartient pas au %s." % (plan, _rs.FAMILLES[profil])
            elif um.get_user(adm_u):
                message = "Cet identifiant admin existe déjà."
            else:
                tid = storage.create_tenant(name, request.POST.get("tid") or None,
                                            plan,
                                            request.POST.get("subscription_end", ""),
                                            type_mine=type_mine,
                                            address=request.POST.get("address", ""),
                                            phone=request.POST.get("phone", ""),
                                            email=request.POST.get("email", ""),
                                            tax_id=request.POST.get("tax_id", ""),
                                            rccm=request.POST.get("rccm", ""))
                if not tid:
                    message = "Identifiant d'entreprise déjà utilisé ou invalide."
                else:
                    storage.update_tenant(tid, {"profil": profil})
                    if profil == "sous_traitant":
                        storage.save_tenant_json(tid, "finance_mine.json", {"mode": "sous_traitant", "tarifs": []})
                    um.add_user(adm_u, adm_p, "Administrateur", tenant_id=tid)
                    message = f"Espace client « {tid} » créé ({_rs.FAMILLES[profil]}) — l'admin {adm_u} peut se connecter."
                    um = get_user_manager()
        elif action == "forfaits":
            from core import reseau as _rs
            old = [f["plan"] for f in _rs.forfaits()]
            rows = [{"plan": request.POST.get("plan_%d" % i), "quota": request.POST.get("quota_%d" % i),
                     "famille": request.POST.get("famille_%d" % i)}
                    for i in range(int(request.POST.get("n_forfaits") or 0) + 1)]
            ok, message = _rs.save_forfaits(rows)
            if ok:  # forfait renommé : les entreprises qui l'avaient suivent le nouveau nom
                for i, old_name in enumerate(old):
                    new_name = (rows[i]["plan"] or "").strip().lower() if i < len(rows) else ""
                    if new_name and new_name != old_name:
                        for _t, _m in storage.get_tenants_registry().items():
                            if (_m.get("plan") or "").strip().lower() == old_name:
                                storage.update_tenant(_t, {"plan": new_name})
        elif action == "sauvegarder":
            from core import sauvegarde as _sv
            _sv.lancer_en_arriere_plan()
            message = ("Sauvegarde lancée en arrière-plan (avec envoi hors serveur si configuré). "
                       "Rechargez la page dans une minute pour voir le résultat.")
        elif action == "toggle_active":
            reg = storage.get_tenants_registry()
            t = storage.safe_tenant_id(request.POST.get("tid"))
            storage.set_tenant_active(t, not reg.get(t, {}).get("active", True))
            message = f"Statut de « {t} » modifié."
        elif action == "update":
            _q = (request.POST.get("max_sous_traitants") or "").strip()
            _upd = {
                "max_sous_traitants": ("" if _q == "auto" else _q) if _q != "" else None,
                "name": request.POST.get("name"), "plan": request.POST.get("plan"),
                "subscription_end": request.POST.get("subscription_end"),
                "email": request.POST.get("email"), "phone": request.POST.get("phone"),
                "rccm": request.POST.get("rccm"), "tax_id": request.POST.get("tax_id"),
            }
            _tm = normalize_mine_type(request.POST.get("type_mine"))
            if _tm:
                _upd["type_mine"] = _tm
            from core import reseau as _rs
            _t = request.POST.get("tid")
            _rec = storage.get_tenant_record(_t) or {}
            _prof = request.POST.get("profil") or ""
            _cur = storage.tenant_profil(_t)
            _new_prof = _prof if _prof in ("mine", "sous_traitant") else _cur
            _plan = (request.POST.get("plan") or "").strip().lower()
            if _rec.get("parent_tid") and _new_prof != "sous_traitant":
                message = "Un sous-traitant créé par une mine reste sous-traitant."
            elif _new_prof == "sous_traitant" and _cur == "mine" and _rs.children(_t):
                message = "Cette mine a des sous-traitants rattachés : détachez-les avant de la passer en sous-traitant."
            elif _plan and not _rec.get("parent_tid") and _rs.famille_du_plan(_plan) != _new_prof:
                message = "Le forfait « %s » n'appartient pas au %s." % (_plan, _rs.FAMILLES[_new_prof])
            else:
                if _prof in ("mine", "sous_traitant"):
                    _upd["profil"] = _prof
                    if _prof == "sous_traitant":
                        _fm = storage.load_tenant_json(storage.safe_tenant_id(_t), "finance_mine.json", {}) or {}
                        _fm["mode"] = "sous_traitant"
                        storage.save_tenant_json(storage.safe_tenant_id(_t), "finance_mine.json", _fm)
                storage.update_tenant(_t, _upd)
                message = "Fiche entreprise mise à jour."
        elif action == "delete":
            if (request.POST.get("confirm") or "").strip() == request.POST.get("tid"):
                ok, message = storage.delete_tenant_and_data(request.POST.get("tid"), um)
                um = get_user_manager()
            else:
                message = "La confirmation ne correspond pas à l'identifiant."

    from core import reseau as _reseau
    reg = storage.get_tenants_registry()
    counts = {}
    for u in um.users_db:
        if u.get("role") == "Gestionnaire":
            continue
        t = storage.safe_tenant_id(u.get("tenant_id", "default"))
        counts[t] = counts.get(t, 0) + 1
    tenants = []
    for tid, meta in reg.items():
        if tid == "__platform__":
            continue
        _tm = normalize_mine_type(meta.get("type_mine"))
        tenants.append({"id": tid, "name": meta.get("name", ""), "plan": meta.get("plan", ""),
                        "end": meta.get("subscription_end", "") or "—", "active": meta.get("active", True),
                        "rccm": meta.get("rccm", "") or "—", "email": meta.get("email", "") or meta.get("phone", "") or "—",
                        "type_mine": _tm, "type_label": MINE_TYPE_LABELS.get(_tm, "⚠ Non typé"),
                        "users": counts.get(tid, 0),
                        "parent": reg.get(meta.get("parent_tid") or "", {}).get("name", "") if meta.get("parent_tid") else "",
                        "profil": storage.tenant_profil(tid),
                        "compte": ("Sous-traitant parrainé" if meta.get("parent_tid") else
                                   "Sous-traitant indépendant" if storage.tenant_profil(tid) == "sous_traitant" else "Mine"),
                        "mines_clientes": [reg.get(l["parent"], {}).get("name", l["parent"]) for l in _reseau.links_of(tid) if l["type"] == "invite"],
                        "st_used": _reseau.usage(tid)[0] if _reseau.is_mine_account(tid) else None,
                        "st_max": _reseau.usage(tid)[1] if _reseau.is_mine_account(tid) else None})
    mine_type_choices = [{"value": k, "label": v} for k, v in MINE_TYPE_LABELS.items()]
    ctx = {"message": message, "me": request.ge_user.get("user"), "tenants": tenants,
           "editable": [t for t in tenants if t["id"] != "default"],
           "deletable": [t for t in tenants if t["id"] != "default"],
           "mine_type_choices": mine_type_choices,
           "forfaits": _reseau.forfaits(), "forfaits_mine": _reseau.forfaits("mine"),
           "forfaits_st": _reseau.forfaits("sous_traitant"),
           "sauvegardes": __import__("core.sauvegarde", fromlist=["x"]).list_backups(),
           "sauvegarde_info": __import__("core.sauvegarde", fromlist=["x"]).last_info(),
           "externe_ok": __import__("core.sauvegarde_externe", fromlist=["x"]).etat_config()[0],
           "externe_dest": __import__("core.sauvegarde_externe", fromlist=["x"]).destination(),
           "dropbox_configure": __import__("core.dropbox_dest", fromlist=["x"]).configured(),
           "dropbox_token": __import__("core.dropbox_dest", fromlist=["x"]).load_token() and {
               k: v for k, v in (__import__("core.dropbox_dest", fromlist=["x"]).load_token() or {}).items() if k in ("email", "connecte_le")},
           "dropbox_redirect": request.build_absolute_uri("/console/dropbox/retour"),
           "externe_manque": __import__("core.sauvegarde_externe", fromlist=["x"]).etat_config()[1],
           "today": date.today().isoformat(), "year_end": date.today().replace(month=12, day=31).isoformat()}
    return render(request, "console.html", ctx)


def console_dropbox_connect(request):
    """Lance l'autorisation Dropbox (Gestionnaire uniquement)."""
    from django.shortcuts import redirect as _redirect
    from core import dropbox_dest
    if (getattr(request, "ge_user", None) or {}).get("role") != "Gestionnaire":
        return _forbidden(request, "console")
    if not dropbox_dest.configured():
        request.session["console_flash"] = "Renseignez d'abord GE_DROPBOX_APP_KEY et GE_DROPBOX_APP_SECRET dans Coolify, puis redéployez."
        return _redirect("console")
    url, state = dropbox_dest.authorize_url(request.build_absolute_uri("/console/dropbox/retour"))
    request.session["dropbox_state"] = state
    return _redirect(url)


def console_dropbox_return(request):
    from django.shortcuts import redirect as _redirect
    from core import dropbox_dest
    if (getattr(request, "ge_user", None) or {}).get("role") != "Gestionnaire":
        return _forbidden(request, "console")
    state = request.session.pop("dropbox_state", None)
    if not state or request.GET.get("state") != state:
        request.session["console_flash"] = "Autorisation Dropbox refusée (lien expiré ou invalide). Recommencez."
    elif request.GET.get("error"):
        request.session["console_flash"] = "Autorisation Dropbox annulée."
    else:
        ok, msg = dropbox_dest.finish(request.GET.get("code", ""), request.build_absolute_uri("/console/dropbox/retour"))
        request.session["console_flash"] = msg + (" Cliquez sur « Sauvegarder maintenant » pour tester." if ok else "")
    return _redirect("console")


def console_backup_download(request, name):
    """Téléchargement d'une archive de sauvegarde — Gestionnaire uniquement."""
    from django.http import FileResponse, Http404
    from core import sauvegarde
    if (getattr(request, "ge_user", None) or {}).get("role") != "Gestionnaire":
        return _forbidden(request, "console")
    p = sauvegarde.path_for(name)
    if not p:
        raise Http404("Sauvegarde introuvable")
    return FileResponse(open(p, "rb"), as_attachment=True, filename=name)


# ---------------------------------------------------------------------------
# ASSISTANT — bot d'aide sur la plateforme (apprenable)
# ---------------------------------------------------------------------------
def assistant_ask(request):
    from django.http import JsonResponse
    from core.assistant import answer
    q = (request.POST.get("q") or "").strip()
    tid = _tenant(request)
    return JsonResponse({"answer": answer(tid, q)})


def assistant_teach(request):
    from django.http import JsonResponse
    from core.assistant import add_kb
    # Réservé à l'administrateur général du compte client (rôle Administrateur).
    if request.ge_user.get("role") != "Administrateur":
        return JsonResponse({"ok": False, "msg": "Réservé à l'administrateur général du compte."})
    q = (request.POST.get("q") or "").strip()
    a = (request.POST.get("a") or "").strip()
    if not q or not a:
        return JsonResponse({"ok": False, "msg": "Question et réponse requises."})
    add_kb(_tenant(request), q, a)
    return JsonResponse({"ok": True, "msg": "Merci, c'est appris ✔"})


# ---------------------------------------------------------------------------
# NOTIFICATIONS — PM dus, pannes, stock critique, messages (pour badge + voix)
# ---------------------------------------------------------------------------
def notifications_view(request):
    from django.http import JsonResponse
    tid = _tenant(request)
    me = request.ge_user.get("user", "")
    items = []
    if tid == "__platform__":
        return JsonResponse({"items": items, "count": 0})

    # Maintenance préventive (PM) — heures restantes avant prochaine PM
    try:
        for m in FleetManager(tid).machines:
            if str(m.status) == "Panne":
                items.append({"type": "panne", "level": "danger",
                              "text": f"Engin {m.id} en panne."})
                continue
            try:
                remaining = m.get_maintenance_status()
            except Exception:
                remaining = None
            if remaining is None:
                continue
            if remaining <= 0:
                items.append({"type": "pm", "level": "danger",
                              "text": f"Maintenance PM DÉPASSÉE pour {m.id} ({abs(int(remaining))} h de retard)."})
            elif remaining <= 25:
                items.append({"type": "pm", "level": "warning",
                              "text": f"Maintenance PM bientôt due pour {m.id} (dans {int(remaining)} h)."})
    except Exception:
        pass

    # Stock critique
    try:
        from core.stock import StockStore
        for it in StockStore(tid).get_low_stock_items():
            items.append({"type": "stock", "level": "warning",
                          "text": f"Stock bas : {it['nom']} ({it['quantite']} {it.get('unite','')} ≤ seuil {it['seuil_min']})."})
    except Exception:
        pass

    # Messages non-lus
    try:
        from core.messaging import unread_count
        n = unread_count(tid, me)
        if n:
            items.append({"type": "message", "level": "info",
                          "text": f"{n} nouveau(x) message(s) dans la messagerie."})
    except Exception:
        pass

    return JsonResponse({"items": items, "count": len(items)})


# ---------------------------------------------------------------------------
# Routage des onglets
# ---------------------------------------------------------------------------
def _normalize_plan_mine(body):
    """Nettoie le plan reçu du client (bornage + limites)."""
    def _num(v, lo, hi, fb):
        try:
            n = float(v)
        except (TypeError, ValueError):
            return fb
        if n < lo:
            n = lo
        if n > hi:
            n = hi
        return n

    def _txt(v, mx):
        s = "" if v is None else str(v)
        return s[:mx]

    def _periods(arr):
        out = []
        if isinstance(arr, list):
            for p in arr[:400]:
                if not isinstance(p, dict):
                    continue
                out.append({
                    "start": _txt(p.get("start"), 20),
                    "end": _txt(p.get("end"), 20),
                    "label": _txt(p.get("label"), 40),
                    "target": _num(p.get("target"), 0, 1e9, 0),
                })
        return out

    return {
        "label": _txt(body.get("label"), 160) or "Plan",
        "metric": "tonnes",
        "unit": "t",
        "site": _txt(body.get("site"), 160),
        "startDate": _txt(body.get("startDate"), 20),
        "endDate": _txt(body.get("endDate"), 20),
        "totalTarget": _num(body.get("totalTarget"), 0, 1e9, 0),
        "months": _periods(body.get("months")),
        "weeks": _periods(body.get("weeks")),
    }


def planification_view(request):
    """Planification & Suivi (Mine) — plan court/long terme + suivi tonnes planifiées vs réelles."""
    from core.db import get_connection
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    message = ""
    from core import plan_mensuel as pm, kpi
    pm_month = (request.GET.get("pm") or request.POST.get("pm_month") or date.today().strftime("%Y-%m"))[:7]
    if request.method == "POST" and can_edit and request.POST.get("action") == "plan_mensuel":
        pm.save_plan(tid, pm_month, {k: request.POST.get(k) for k, _l, _u in pm.FIELDS} | {"note": request.POST.get("note")})
        if request.POST.get("planned_submitted"):
            kpi.save_planned_month(tid, pm_month, request.POST.getlist("planned"))
        message = "Plan de %s enregistré." % pm_month
    elif request.method == "POST" and can_edit:
        try:
            body = json.loads(request.POST.get("plan_json") or "")
        except (ValueError, TypeError):
            body = None
        if isinstance(body, dict):
            storage.save_tenant_json(tid, "planification", _normalize_plan_mine(body))
            message = "Plan enregistré."

    plan = storage.load_tenant_json(tid, "planification", None)

    # Réel = production par voyage (tonnes comptées une seule fois, sur les camions).
    # À défaut de voyages saisis : saisies par engin (Données ingénierie), signalées.
    actuals = {}
    actuals_source = "aucune"
    try:
        from core import production as prod
        if prod.has_voyages(tid):
            actuals = prod.daily_tonnes(tid)
            actuals_source = "voyages"
    except Exception:
        actuals = {}
    if actuals_source != "voyages":
        try:
            with get_connection(tid) as conn:
                cur = conn.execute(
                    "SELECT entry_date, COALESCE(SUM(production_tonnes),0) AS t "
                    "FROM manual_entries GROUP BY entry_date"
                )
                for row in cur.fetchall():
                    d = str(row["entry_date"] or "")[:10]
                    if d:
                        actuals[d] = actuals.get(d, 0) + (row["t"] or 0)
            if actuals:
                actuals_source = "saisies_engins"
        except Exception:
            actuals = {}

    ctx = {
        "plan_json": mark_safe(json.dumps(plan).replace("</", "<\\/")),
        "actuals_json": mark_safe(json.dumps(actuals).replace("</", "<\\/")),
        "can_edit": can_edit,
        "message": message,
        "actuals_source": actuals_source,
        "pm_month": pm_month,
        "pm_fields": [{"key": k, "label": l, "unit": u, "value": v if v is not None else ""}
                      for (k, l, u), v in ((f, pm.get_plan(tid, pm_month)[f[0]]) for f in pm.FIELDS)
                      if not (_profil(request) == "sous_traitant" and k in ("teneur", "traite_t"))],
        "pm_sous_traitant": _profil(request) == "sous_traitant",
        "pm_note": pm.get_plan(tid, pm_month)["note"],
        "pm": pm.suivi(tid, pm_month),
        "pm_machines": [{"id": m.id, "type": m.type, "model": m.model,
                         "checked": (kpi.load_planned(tid).get(pm_month) is None) or (m.id in kpi.load_planned(tid).get(pm_month))}
                        for m in FleetManager(tid).machines],
        "pm_planned_defined": kpi.load_planned(tid).get(pm_month) is not None,
    }
    return render(request, "planification.html", ctx)


def programme_poste_view(request):
    """Programme de poste de la mine : pelles par front, camions par pelle, tirs, auxiliaires."""
    from core import programme_poste as pp
    from core.staff import StaffManager
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    who = request.ge_user.get("user", "Système")
    jour = (request.GET.get("date") or request.POST.get("date") or date.today().isoformat())[:10]
    poste = pp._poste(request.GET.get("poste") or request.POST.get("poste")) or "Jour"
    message = None
    if request.method == "POST" and can_edit:
        P = request.POST
        a = P.get("action")
        ok, msg = False, "Action inconnue."
        if a == "creer":
            src = None
            if P.get("copier"):
                prev = pp.precedent(tid, jour, poste)
                src = prev["id"] if prev else None
            ok, msg, _pid = pp.creer(tid, jour, poste, P.get("superviseur"), who, src)
        elif a == "ligne":
            ok, msg = pp.ajouter_ligne(tid, P.get("pid"), P)
        elif a == "suppr_ligne":
            ok, msg = pp.supprimer_ligne(tid, P.get("lid"))
        elif a == "statut_ligne":
            ok, msg = pp.statut_ligne(tid, P.get("lid"), P.get("statut"))
        elif a == "entete":
            ok, msg = pp.maj_entete(tid, P.get("pid"), P.get("superviseur"), P.get("notes"))
        elif a in ("publier", "cloturer", "supprimer"):
            ok, msg = pp.changer_statut(tid, P.get("pid"), a)
        if ok:
            from django.shortcuts import redirect
            from urllib.parse import urlencode
            request.session["pp_msg"] = msg
            return redirect("/app/programme-poste/?" + urlencode({"date": jour, "poste": poste}))
        message = "⚠ " + msg
    message = message or request.session.pop("pp_msg", None)
    prog = pp.get(tid, jour, poste)
    machines = FleetManager(tid).machines
    try:
        staff = [e.name for e in StaffManager(tid).get_active_staff()]
    except Exception:
        staff = []
    groupes = []
    if prog:
        for cle, lib in pp.CATEGORIES:
            groupes.append({"cle": cle, "titre": lib, "lignes": [l for l in prog["lignes"] if l["categorie"] == cle]})
    liste_pannes = pp.pannes(tid, jour, poste)
    sans_rep = pp.pannes_sans_reparation(liste_pannes, (prog or {}).get("lignes"))
    for pa in liste_pannes:
        pa["sans_reparation"] = pa["engin"] in sans_rep
    ctx = {
        "pannes": liste_pannes, "nb_sans_rep": len(sans_rep),
        "jour": jour, "poste": poste, "postes": pp.POSTES, "prog": prog, "groupes": groupes,
        "categories": pp.CATEGORIES, "statuts": [(k, pp.STATUT_LABELS[k]) for k in pp.STATUTS_LIGNE],
        "statut_labels": pp.STATUT_LABELS, "precedent": pp.precedent(tid, jour, poste),
        "machines": [{"id": m.id, "type": m.type, "model": m.model} for m in machines],
        "pelles": [l["engin"] for l in (prog or {}).get("lignes", []) if l["categorie"] == "chargement" and l["statut"] != "annule"],
        "staff": staff, "can_edit": can_edit and not (prog and prog["statut"] == "cloture"), "message": message,
    }
    return render(request, "programme_poste.html", ctx)


def _besoins_load(tid):
    return storage.load_tenant_json(tid, "besoins", []) or []


def _besoins_save(tid, data):
    storage.save_tenant_json(tid, "besoins", data)


def _besoins_save_files(tid, bid, files):
    import os
    import re as _re
    import time as _time
    from datetime import datetime as _dt
    out = []
    d = os.path.join(storage.tenant_dir(tid), "besoins")
    os.makedirs(d, exist_ok=True)
    for f in (files or [])[:10]:
        safe = _re.sub(r"[^\w.\-]+", "_", f.name or "fichier")[-80:]
        fname = "%d_%d_%s" % (bid, int(_time.time() * 1000) % 100000, safe)
        with open(os.path.join(d, fname), "wb") as out_f:
            for chunk in f.chunks():
                out_f.write(chunk)
        out.append({"name": (f.name or "fichier")[:200], "file": fname,
                    "at": _dt.now().isoformat(timespec="seconds")})
    return out


_BESOIN_TYPES = {"Matériel", "Pièce", "Consommable", "Carburant", "Service", "Autre"}
_BESOIN_PRIOS = {"normal", "urgent", "critique"}


def besoins_view(request):
    from datetime import datetime as _dt
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    actor = request.ge_user.get("username") or request.ge_user.get("name") or ""
    besoins = _besoins_load(tid)

    if request.method == "POST" and can_edit:
        action = request.POST.get("action") or ""
        now = _dt.now().isoformat(timespec="seconds")
        if action == "create":
            designation = (request.POST.get("designation") or "").strip()[:400]
            if designation:
                nid = max([int(b.get("id", 0)) for b in besoins], default=0) + 1
                typ = request.POST.get("type") or "Matériel"
                if typ not in _BESOIN_TYPES:
                    typ = "Matériel"
                prio = request.POST.get("priorite") or "normal"
                if prio not in _BESOIN_PRIOS:
                    prio = "normal"
                try:
                    qte = float(request.POST.get("quantite") or 0)
                except (ValueError, TypeError):
                    qte = 0
                rec = {
                    "id": nid, "numero": "EB-%s-%04d" % (tid, len(besoins) + 1),
                    "createdAt": now, "createdBy": actor,
                    "site": (request.POST.get("site") or "")[:160], "type": typ,
                    "designation": designation, "quantite": qte,
                    "unite": (request.POST.get("unite") or "")[:40], "priorite": prio,
                    "justification": (request.POST.get("justification") or "")[:3000],
                    "statut": "nouveau", "assignee": "", "verificateur": "", "validateur": "",
                    "attachments": _besoins_save_files(tid, nid, request.FILES.getlist("files")),
                    "history": [{"at": now, "by": actor, "action": "création"}],
                }
                besoins.insert(0, rec)
                _besoins_save(tid, besoins)
        elif action in ("assign", "execute", "verify", "validate", "reject", "attach"):
            try:
                bid = int(request.POST.get("id") or 0)
            except (ValueError, TypeError):
                bid = 0
            for b in besoins:
                if int(b.get("id", 0)) == bid:
                    if action == "attach":
                        b.setdefault("attachments", []).extend(
                            _besoins_save_files(tid, bid, request.FILES.getlist("files")))
                    else:
                        label = ""
                        if action == "assign":
                            b["assignee"] = (request.POST.get("assignee") or "")[:120]
                            b["statut"] = "assigne"; label = "allouée à " + b["assignee"]
                        elif action == "execute":
                            b["statut"] = "traite"; label = "exécutée (marquée faite)"
                        elif action == "verify":
                            b["verificateur"] = actor; b["statut"] = "verifie"; label = "vérifiée"
                        elif action == "validate":
                            b["validateur"] = actor; b["statut"] = "valide"; label = "validée"
                        elif action == "reject":
                            b["statut"] = "rejete"; label = "rejetée"
                        b.setdefault("history", []).append(
                            {"at": now, "by": actor, "action": label,
                             "comment": (request.POST.get("comment") or "")[:1000]})
                    break
            _besoins_save(tid, besoins)
        return redirect(reverse("tab", args=["besoins"]))

    for b in besoins:
        b["is_open"] = b.get("statut") not in ("valide", "rejete")
    ctx = {"besoins": besoins, "can_edit": can_edit,
           "nb_open": sum(1 for b in besoins if b.get("statut") not in ("valide", "rejete"))}
    return render(request, "besoins.html", ctx)


def besoins_file_view(request, bid, idx):
    import os
    from django.http import FileResponse, Http404
    tid = _tenant(request)
    for b in _besoins_load(tid):
        if int(b.get("id", 0)) == int(bid):
            atts = b.get("attachments") or []
            if 0 <= int(idx) < len(atts):
                p = os.path.join(storage.tenant_dir(tid), "besoins", atts[int(idx)].get("file", ""))
                if os.path.exists(p):
                    return FileResponse(open(p, "rb"), filename=atts[int(idx)].get("name") or "fichier")
    raise Http404("Pièce jointe introuvable")


def tenant_logo_view(request):
    """Sert le logo de l'entreprise abonnée (branding par tenant)."""
    from django.http import FileResponse, Http404
    tid = _tenant(request)
    p = storage.tenant_logo_path(tid)
    if not p:
        raise Http404("Logo introuvable")
    resp = FileResponse(open(p, "rb"))
    resp["Cache-Control"] = "private, max-age=300"
    return resp


# ---------------------------------------------------------------------------
# Sous-traitants & location de machines
# Paiement mensuel = tarif × usage réel − back-charges · bénéfice net
# ---------------------------------------------------------------------------
_ST_UNITS = {"jour", "heure", "metre", "forfait"}


def _st_load(tid, name):
    return storage.load_tenant_json(tid, name, []) or []


def _st_save(tid, name, data):
    storage.save_tenant_json(tid, name, data)


def _st_next_id(rows):
    return (max([int(r.get("id", 0)) for r in rows], default=0)) + 1


def _st_num(v, fb=0.0):
    try:
        n = float(v)
        return n if n >= 0 else 0.0
    except (TypeError, ValueError):
        return fb


def _st_period_ok(p):
    import re as _re
    p = str(p or "")[:7]
    return p if _re.match(r"^\d{4}-\d{2}$", p) else ""


def _st_save_file(tid, django_file):
    import os
    import re as _re
    import time as _time
    d = os.path.join(storage.tenant_dir(tid), "backcharges")
    os.makedirs(d, exist_ok=True)
    safe = _re.sub(r"[^\w.\-]+", "_", django_file.name or "fichier")[-80:]
    fname = "%d_%s" % (int(_time.time() * 1000) % 100000000, safe)
    with open(os.path.join(d, fname), "wb") as out:
        for chunk in django_file.chunks():
            out.write(chunk)
    return fname


def soustraitants_view(request):
    from datetime import datetime as _dt
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    actor = request.ge_user.get("username") or request.ge_user.get("name") or ""

    period = _st_period_ok(request.GET.get("period")) or _dt.now().strftime("%Y-%m")
    subs = _st_load(tid, "soustraitants")
    machines = _st_load(tid, "st_machines")
    usage = _st_load(tid, "st_usage")
    charges = _st_load(tid, "st_backcharges")

    if request.method == "POST" and can_edit:
        action = request.POST.get("action") or ""
        period = _st_period_ok(request.POST.get("period")) or period

        if action == "sub_save":
            name = (request.POST.get("name") or "").strip()[:160]
            if name:
                sid = request.POST.get("id")
                rec = {"name": name, "contact": (request.POST.get("contact") or "")[:160],
                       "phone": (request.POST.get("phone") or "")[:60], "email": (request.POST.get("email") or "")[:160],
                       "note": (request.POST.get("note") or "")[:1000]}
                if sid:
                    for s in subs:
                        if str(s.get("id")) == str(sid):
                            s.update(rec)
                            break
                else:
                    rec["id"] = _st_next_id(subs)
                    subs.insert(0, rec)
                _st_save(tid, "soustraitants", subs)
        elif action == "sub_delete":
            sid = request.POST.get("id")
            subs = [s for s in subs if str(s.get("id")) != str(sid)]
            machines = [m for m in machines if str(m.get("subId")) != str(sid)]
            charges = [c for c in charges if str(c.get("subId")) != str(sid)]
            _st_save(tid, "soustraitants", subs)
            _st_save(tid, "st_machines", machines)
            _st_save(tid, "st_backcharges", charges)
        elif action == "mac_save":
            label = (request.POST.get("label") or "").strip()[:160]
            sub_id = request.POST.get("subId")
            if label and sub_id:
                unit = request.POST.get("unit") if request.POST.get("unit") in _ST_UNITS else "jour"
                mid = request.POST.get("id")
                rec = {"subId": int(sub_id), "label": label, "model": (request.POST.get("model") or "")[:120],
                       "rate": _st_num(request.POST.get("rate")), "unit": unit}
                if mid:
                    for m in machines:
                        if str(m.get("id")) == str(mid):
                            m.update(rec)
                            break
                else:
                    rec["id"] = _st_next_id(machines)
                    machines.insert(0, rec)
                _st_save(tid, "st_machines", machines)
        elif action == "mac_delete":
            mid = request.POST.get("id")
            machines = [m for m in machines if str(m.get("id")) != str(mid)]
            usage = [u for u in usage if str(u.get("machineId")) != str(mid)]
            _st_save(tid, "st_machines", machines)
            _st_save(tid, "st_usage", usage)
        elif action == "usage_save":
            for m in machines:
                key = "usage_%s" % m.get("id")
                if key in request.POST:
                    qty = _st_num(request.POST.get(key))
                    found = False
                    for u in usage:
                        if str(u.get("machineId")) == str(m.get("id")) and u.get("period") == period:
                            u["quantity"] = qty
                            found = True
                            break
                    if not found:
                        usage.append({"machineId": m.get("id"), "period": period, "quantity": qty})
            _st_save(tid, "st_usage", usage)
        elif action == "bc_save":
            label = (request.POST.get("label") or "").strip()[:200]
            if label:
                scope = request.POST.get("scope") if request.POST.get("scope") in ("subcontractor", "enterprise") else "subcontractor"
                sub_id = request.POST.get("subId")
                f = request.FILES.get("attachment")
                rec = {"id": _st_next_id(charges), "scope": scope,
                       "subId": (int(sub_id) if (scope == "subcontractor" and sub_id) else None),
                       "period": period, "label": label, "amount": _st_num(request.POST.get("amount")),
                       "note": (request.POST.get("note") or "")[:1000],
                       "file": (_st_save_file(tid, f) if f else ""), "createdBy": actor,
                       "createdAt": _dt.now().isoformat(timespec="seconds")}
                if rec["scope"] == "subcontractor" and rec["subId"] is None:
                    pass
                else:
                    charges.insert(0, rec)
                    _st_save(tid, "st_backcharges", charges)
        elif action == "bc_delete":
            cid = request.POST.get("id")
            charges = [c for c in charges if str(c.get("id")) != str(cid)]
            _st_save(tid, "st_backcharges", charges)
        elif action == "alloc_save":
            mid = request.POST.get("machineId")
            sub = request.POST.get("subId")
            owners = storage.load_tenant_json(tid, "machine_owners", {}) or {}
            if mid:
                if sub:
                    try:
                        owners[str(mid)] = int(sub)
                    except (TypeError, ValueError):
                        owners.pop(str(mid), None)
                else:
                    owners.pop(str(mid), None)
                storage.save_tenant_json(tid, "machine_owners", owners)

        return redirect(reverse("tab", args=["soustraitants"]) + "?period=" + period)

    # --- Calcul de l'état de paiement pour la période ---
    usage_by_m = {}
    for u in usage:
        if u.get("period") == period:
            usage_by_m[str(u.get("machineId"))] = u
    charges_period = [c for c in charges if c.get("period") == period]
    charges_by_sub = {}
    ent_charges = []
    ent_back = 0.0
    for c in charges_period:
        if c.get("scope") == "enterprise":
            ent_charges.append(c)
            ent_back += _st_num(c.get("amount"))
        else:
            charges_by_sub.setdefault(str(c.get("subId")), []).append(c)

    tot_gross = tot_subback = tot_net = 0.0
    statement = []
    for s in subs:
        s_machines = []
        for m in machines:
            if str(m.get("subId")) != str(s.get("id")):
                continue
            u = usage_by_m.get(str(m.get("id")))
            qty = _st_num(u.get("quantity")) if u else 0.0
            rate = _st_num(m.get("rate"))
            gross = rate if m.get("unit") == "forfait" else rate * qty
            s_machines.append({"label": m.get("label"), "unit": m.get("unit"), "rate": rate,
                               "quantity": qty, "gross": gross})
        gross_total = sum(x["gross"] for x in s_machines)
        bch = charges_by_sub.get(str(s.get("id")), [])
        back_total = sum(_st_num(c.get("amount")) for c in bch)
        net = gross_total - back_total
        tot_gross += gross_total
        tot_subback += back_total
        tot_net += net
        statement.append({"id": s.get("id"), "name": s.get("name"), "phone": s.get("phone"),
                          "machines": s_machines, "gross_total": gross_total,
                          "back_charges": bch, "back_total": back_total, "net": net})

    # Relevé d'usage (machines actives) pré-rempli pour la période
    usage_rows = []
    for m in machines:
        u = usage_by_m.get(str(m.get("id")))
        usage_rows.append({"id": m.get("id"), "label": m.get("label"), "subName": _st_sub_name(subs, m.get("subId")),
                           "unit": m.get("unit"), "rate": _st_num(m.get("rate")),
                           "quantity": (_st_num(u.get("quantity")) if u else 0.0)})

    for m in machines:
        m["subName"] = _st_sub_name(subs, m.get("subId"))
    for c in charges_period:
        c["subName"] = ("Entreprise" if c.get("scope") == "enterprise" else _st_sub_name(subs, c.get("subId")))

    # Allocation : machines de la flotte (table SQLite) + propriétaire sous-traitant
    owners = storage.load_tenant_json(tid, "machine_owners", {}) or {}
    fleet_machines = []
    try:
        from core.db import get_connection
        with get_connection(tid) as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, model, type FROM machines ORDER BY id")
            for r in cur.fetchall():
                mid = str(r["id"])
                oid = owners.get(mid)
                fleet_machines.append({
                    "id": r["id"], "label": (r["model"] or r["id"]), "type": r["type"],
                    "ownerId": oid, "ownerName": (_st_sub_name(subs, oid) if oid else ""),
                })
    except Exception:
        fleet_machines = []

    ctx = {
        "period": period, "can_edit": can_edit, "subs": subs, "machines": machines,
        "usage_rows": usage_rows, "statement": statement, "charges_period": charges_period,
        "ent_charges": ent_charges, "fleet_machines": fleet_machines,
        "tot_gross": tot_gross, "tot_subback": tot_subback, "tot_net": tot_net,
        "ent_back": ent_back, "tot_costs": tot_net + ent_back,
    }
    return render(request, "soustraitants.html", ctx)


def _st_sub_name(subs, sub_id):
    for s in subs:
        if str(s.get("id")) == str(sub_id):
            return s.get("name")
    return "—"


def st_file_view(request, cid):
    import os
    from django.http import FileResponse, Http404
    tid = _tenant(request)
    for c in _st_load(tid, "st_backcharges"):
        if str(c.get("id")) == str(cid) and c.get("file"):
            p = os.path.join(storage.tenant_dir(tid), "backcharges", c.get("file"))
            if os.path.exists(p):
                return FileResponse(open(p, "rb"))
    raise Http404("Justificatif introuvable")


def souterrain_view(request):
    """Exploitation souterraine : chantiers (stopes) + production par abattage."""
    from core import exploitation_souterraine as ug
    from datetime import date
    tid = _tenant(request)
    message = None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        who = request.ge_user.get("user", "Système")
        if action == "chantier":
            nom = (request.POST.get("nom") or "").strip()
            if nom:
                ug.add_chantier(tid, nom, (request.POST.get("niveau") or "").strip(),
                                request.POST.get("methode", "Autre"),
                                request.POST.get("statut", ug.STATUTS[0]),
                                request.POST.get("tonnage_vise") or 0,
                                (request.POST.get("note") or "").strip(), who)
                message = f"Chantier « {nom} » enregistré."
            else:
                message = "Indiquez le nom du chantier."
        elif action == "abattage":
            cid = request.POST.get("chantier_id") or ""
            cnom = ""
            for c in ug.load_chantiers(tid):
                if c.get("id") == cid:
                    cnom = c.get("nom")
                    break
            tonnage = request.POST.get("tonnage") or 0
            if cid and float(tonnage or 0) > 0:
                ug.add_abattage(tid, request.POST.get("date") or date.today().isoformat(),
                                cid, cnom, request.POST.get("methode", ""),
                                tonnage, request.POST.get("teneur") or 0,
                                request.POST.get("cycles") or 0, request.POST.get("tirs") or 0,
                                (request.POST.get("note") or "").strip(), who)
                message = f"Relevé d'abattage enregistré ({cnom})."
            else:
                message = "Choisissez un chantier et un tonnage valide."
        elif action == "statut":
            ug.update_chantier_statut(tid, request.POST.get("chantier_id") or "",
                                      request.POST.get("statut", ""))
            message = "Statut du chantier mis à jour."
        elif action == "del_chantier":
            ug.delete_chantier(tid, request.POST.get("chantier_id") or "")
            message = "Chantier supprimé."
        elif action == "del_abattage":
            ug.delete_abattage(tid, request.POST.get("rec_id") or "")
            message = "Relevé supprimé."

    month = (request.GET.get("month") or date.today().strftime("%Y-%m"))
    chantiers = ug.load_chantiers(tid)
    abattage = ug.load_abattage(tid)
    sums = ug.summary(tid, month)
    ctx = {
        "message": message, "can_edit": can_edit,
        "methodes": ug.METHODES, "statuts": ug.STATUTS,
        "chantiers": chantiers, "abattage": abattage[:80],
        "sums": sums, "month": month, "today": date.today().isoformat(),
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "exploitation_souterraine.html", ctx)


def carriere_view(request):
    """Carrière : extraction → concassage → stocks granulats → pesée/ventes."""
    from core import carriere as car
    from datetime import date
    tid = _tenant(request)
    message = None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        who = request.ge_user.get("user", "Système")
        gl = car.granulos(tid)
        if action == "production":
            car.add_production(
                tid, request.POST.get("date") or date.today().isoformat(),
                (request.POST.get("front") or "").strip(),
                request.POST.get("volume_bcm") or 0,
                request.POST.get("explosif_kg") or 0,
                request.POST.get("gasoil_l") or 0,
                (request.POST.get("note") or "").strip(), who)
            message = "Tir d'abattage enregistré."
        elif action == "concassage":
            par = {g: request.POST.get("g_" + str(i)) for i, g in enumerate(gl)}
            car.add_concassage(
                tid, request.POST.get("date") or date.today().isoformat(),
                request.POST.get("tout_venant") or 0,
                request.POST.get("temps_marche") or 0,
                par, (request.POST.get("note") or "").strip(), who)
            message = "Poste de concassage enregistré."
        elif action == "vente":
            produit = request.POST.get("produit") or ""
            car.add_vente(
                tid, request.POST.get("date") or date.today().isoformat(),
                (request.POST.get("client") or "").strip(), produit,
                request.POST.get("tare") or 0, request.POST.get("brut") or 0,
                request.POST.get("prix_unitaire") or 0,
                (request.POST.get("bl_numero") or "").strip(),
                (request.POST.get("note") or "").strip(), who)
            message = "Ticket de pesée / vente enregistré."
        elif action == "config":
            gnew = [g.strip() for g in (request.POST.get("granulos") or "").splitlines() if g.strip()]
            seuils = {}
            for i, g in enumerate(gnew):
                seuils[g] = request.POST.get("seuil_" + str(i)) or 0
            car.save_config(tid, granulos=gnew, seuils=seuils)
            message = "Granulométries et seuils mis à jour."
        elif action == "del_production":
            car.delete_production(tid, request.POST.get("rec_id") or "")
            message = "Tir supprimé."
        elif action == "del_concassage":
            car.delete_concassage(tid, request.POST.get("rec_id") or "")
            message = "Poste de concassage supprimé."
        elif action == "del_vente":
            car.delete_vente(tid, request.POST.get("rec_id") or "")
            message = "Ticket supprimé."

    month = (request.GET.get("month") or date.today().strftime("%Y-%m"))
    cfg = car.load_config(tid)
    sums = car.summary(tid, month)
    seuils_list = [{"granulo": g, "seuil": cfg.get("seuils", {}).get(g, 0)} for g in cfg["granulos"]]
    ctx = {
        "message": message, "can_edit": can_edit,
        "granulos": cfg["granulos"], "seuils_list": seuils_list,
        "production": car.load_production(tid)[:60],
        "concassage": car.load_concassage(tid)[:60],
        "ventes": car.load_ventes(tid)[:80],
        "sums": sums, "month": month, "today": date.today().isoformat(),
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "carriere.html", ctx)


# ---------------------------------------------------------------------------
# PRODUCTION — production par voyage (minerai / stérile, provenance → destination)
# ---------------------------------------------------------------------------
TRUCK_TYPES = ("Dumper", "Camion")


def production_view(request):
    """Production par voyage : saisie, synthèse minerai / stérile, ratio, teneur, onces."""
    from core import production as prod
    from datetime import date
    tid = _tenant(request)
    message, error = None, None
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    manager = FleetManager(tid)
    machines = manager.machines
    trucks = [m for m in machines if m.type in TRUCK_TYPES] or list(machines)
    loaders = [m for m in machines if m.type not in TRUCK_TYPES]
    cfg = prod.load_config(tid)
    who = request.ge_user.get("user", "Système")

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        if action == "voyage":
            ok, msg, _rec = prod.add_voyage(
                tid, cfg, manager.get(request.POST.get("camion_id") or ""),
                request.POST.get("date"), request.POST.get("poste"),
                request.POST.get("chargeur_id"), request.POST.get("provenance"),
                request.POST.get("materiau"), request.POST.get("destination"),
                request.POST.get("nb_voyages"), request.POST.get("pesee"),
                request.POST.get("teneur"), request.POST.get("note"), who)
            if ok:
                message = "Voyage enregistré — " + msg
            else:
                error = msg
        elif action == "del_voyage":
            prod.delete_voyage(tid, request.POST.get("rec_id") or "")
            message = "Saisie supprimée."
        elif action == "config_materiaux":
            mats = []
            for i, m in enumerate(cfg["materiaux"]):
                if request.POST.get("del_%d" % i):
                    continue
                mats.append({"code": m["code"],
                             "label": (request.POST.get("label_%d" % i) or m["label"]).strip()[:60],
                             "classe": request.POST.get("classe_%d" % i) if request.POST.get("classe_%d" % i) in prod.CLASSES else m["classe"],
                             "densite": prod._num(request.POST.get("densite_%d" % i))})
            new_label = (request.POST.get("new_label") or "").strip()[:60]
            if new_label:
                code = "".join(c if c.isalnum() else "_" for c in new_label.lower())[:30].strip("_") or "materiau"
                base, k = code, 2
                while any(m["code"] == code for m in mats):
                    code, k = "%s_%d" % (base, k), k + 1
                classe = request.POST.get("new_classe") if request.POST.get("new_classe") in prod.CLASSES else "sterile"
                mats.append({"code": code, "label": new_label, "classe": classe,
                             "densite": prod._num(request.POST.get("new_densite"))})
            cfg["materiaux"] = mats
            cfg["voyages_depuis_validation"] = bool(request.POST.get("voyages_depuis_validation"))
            prod.save_config(tid, cfg)
            message = "Matériaux et densités enregistrés."
        elif action == "config_facteurs":
            facteurs = {}
            for t in trucks:
                f = {}
                for j, m in enumerate(cfg["materiaux"]):
                    v = prod._num(request.POST.get("f_%s_%d" % (t.id, j)))
                    if v and v > 0:
                        f[m["code"]] = v
                if f:
                    facteurs[t.id] = f
            cfg["facteurs"] = facteurs
            prod.save_config(tid, cfg)
            message = "Facteurs de charge enregistrés."
        cfg = prod.load_config(tid)

    start, end = prod.period_bounds(request.GET.get("month"), request.GET.get("start"), request.GET.get("end"))
    sums = prod.summary(tid, cfg, start, end)
    labels = {m["code"]: m["label"] for m in cfg["materiaux"]}
    voyages = prod.list_voyages(tid, start, end, limit=300)
    for v in voyages:
        v["materiau_label"] = labels.get(v["materiau"], v["materiau"])
        v["base_label"] = prod.BASE_LABELS.get(v["base_tonnage"], v["base_tonnage"])
    facteurs_rows = []
    for t in trucks:
        f = cfg["facteurs"].get(t.id, {})
        facteurs_rows.append({"id": t.id, "model": t.model, "capacity": t.capacity,
                              "cells": [{"name": "f_%s_%d" % (t.id, j), "value": f.get(m["code"]) or ""}
                                        for j, m in enumerate(cfg["materiaux"])]})
    ctx = {
        "message": message, "error": error, "can_edit": can_edit,
        "today": date.today().isoformat(), "month": request.GET.get("month") or start[:7],
        "start": start, "end": end, "sums": sums, "voyages": voyages,
        "trucks": trucks, "loaders": loaders, "postes": prod.POSTES,
        "materiaux": cfg["materiaux"], "classes": [(c, prod.CLASSE_LABELS[c]) for c in prod.CLASSES],
        "provenances": cfg["provenances"], "destinations": cfg["destinations"],
        "facteurs_rows": facteurs_rows, "voyages_depuis_validation": cfg["voyages_depuis_validation"],
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "production.html", ctx)


# ---------------------------------------------------------------------------
# USINE — stocks ROM, traitement, coulées, réconciliation mine → usine
# ---------------------------------------------------------------------------
def usine_view(request):
    from core import usine
    from core import plan_mensuel as pm
    from core.kpi import month_bounds
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    who = request.ge_user.get("user", "Système")
    message, error = None, None
    if request.method == "POST" and can_edit:
        a, P = request.POST.get("action"), request.POST
        ok, msg = True, None
        if a == "poste":
            ok, msg = usine.add_poste(tid, P.get("date"), P.get("poste"), P.get("stock"), P.get("tonnes"),
                                      P.get("teneur_tete"), P.get("teneur_residus"),
                                      P.get("heures_marche"), P.get("heures_arret"), P.get("note"), who)
        elif a == "coulee":
            ok, msg = usine.add_coulee(tid, P.get("date"), P.get("numero"), P.get("poids_brut_g"),
                                       P.get("titre_pm"), P.get("note"), who)
        elif a == "ajustement":
            ok, msg = usine.add_ajustement(tid, P.get("date"), P.get("stock"), P.get("tonnes"),
                                           P.get("teneur"), P.get("note"), who)
        elif a == "delete":
            usine.delete(tid, P.get("table"), P.get("rec_id"))
            msg = "Saisie supprimée."
        if ok:
            message = msg
        else:
            error = msg
    month = (request.GET.get("month") or date.today().strftime("%Y-%m"))[:7]
    start, end = month_bounds(month)
    syn = usine.synthese(tid, start, min(end, date.today().isoformat()) if start <= date.today().isoformat() else end)
    plan = pm.get_plan(tid, month)
    ctx = {
        "message": message, "error": error, "can_edit": can_edit, "month": month,
        "start": start, "end": end, "today": date.today().isoformat(), "s": syn,
        "plan_traite": plan.get("traite_t"), "postes": usine.POSTES,
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "usine.html", ctx)


# ---------------------------------------------------------------------------
# RENTABILITÉ — coûts réels, mode propriétaire (coût/oz, AISC) ou sous-traitant (facturation)
# ---------------------------------------------------------------------------
def rentabilite_view(request):
    from core import finance_mine as fm
    from core.market import get_exchange_rates
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    who = request.ge_user.get("user", "Système")
    month = (request.GET.get("month") or request.POST.get("month") or date.today().strftime("%Y-%m"))[:7]
    message, error = None, None
    if request.method == "POST" and can_edit:
        a, P = request.POST.get("action"), request.POST
        ok, msg = True, None
        cfg = fm.load_config(tid)
        if a == "mode":
            cfg["mode"] = P.get("mode") if P.get("mode") in fm.MODES else ""
            fm.save_config(tid, cfg)
            msg = "Mode enregistré."
        elif a == "cout":
            ok, msg = fm.add_cout(tid, month, P.get("categorie"), P.get("montant"), P.get("note"), who)
        elif a == "vente":
            ok, msg = fm.add_vente(tid, P.get("date"), P.get("onces"), P.get("grammes"), P.get("prix_usd_oz"),
                                   P.get("taux_fcfa"), P.get("acheteur"), P.get("note"), who)
        elif a == "tarif":
            prix = fm._num(P.get("prix"), 0)
            if P.get("base") in fm.BASES and prix is not None:
                import uuid as _u
                cfg["tarifs"].append({"id": _u.uuid4().hex[:8], "libelle": (P.get("libelle") or fm.BASES[P.get("base")])[:80],
                                      "base": P.get("base"), "prix": prix, "client": (P.get("client") or "")[:80]})
                fm.save_config(tid, cfg)
                msg = "Tarif ajouté."
            else:
                ok, msg = False, "Choisissez une base de facturation et un prix."
        elif a == "del_tarif":
            cfg["tarifs"] = [t for t in cfg["tarifs"] if t["id"] != P.get("rec_id")]
            fm.save_config(tid, cfg)
            msg = "Tarif supprimé."
        elif a == "delete":
            fm.delete(tid, P.get("table"), P.get("rec_id"))
            msg = "Saisie supprimée."
        if ok:
            message = msg
        else:
            error = msg
    s = fm.synthese(tid, month)
    cat_labels = {k: l for k, l, _t in fm.CATEGORIES}
    for c in s["couts"]:
        c["cat_label"] = cat_labels.get(c["categorie"], c["categorie"])
    ctx = {
        "message": message, "error": error, "can_edit": can_edit, "month": month, "s": s,
        "modes": list(fm.MODES.items()), "categories": fm.CATEGORIES, "bases": list(fm.BASES.items()),
        "tarifs": fm.load_config(tid)["tarifs"], "today": date.today().isoformat(),
        "taux_indicatif": round(get_exchange_rates().get("CFA") or 0, 2),
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "rentabilite.html", ctx)


# ---------------------------------------------------------------------------
# EXPLOSIFS — registre du magasin et tirs
# ---------------------------------------------------------------------------
def explosifs_view(request):
    from core import explosifs as ex
    from core.kpi import month_bounds
    tid = _tenant(request)
    can_edit = request.ge_user.get("permissions", {}).get("can_modify_data", False) is not False
    who = request.ge_user.get("user", "Système")
    month = (request.GET.get("month") or date.today().strftime("%Y-%m"))[:7]
    cfg = ex.load_config(tid)
    message, error = None, None
    if request.method == "POST" and can_edit:
        a, P = request.POST.get("action"), request.POST
        ok, msg = True, None
        if a == "mouvement":
            ok, msg = ex.add_mouvement(tid, cfg, P, who)
        elif a == "tir":
            ok, msg = ex.add_tir(tid, P, who)
        elif a == "seuils":
            for i, pr in enumerate(cfg["produits"]):
                pr["seuil"] = ex._num(P.get("seuil_%d" % i), 0)
            ex.save_config(tid, cfg)
            msg = "Seuils d'alerte enregistrés."
        if ok:
            message = msg
        else:
            error = msg
        cfg = ex.load_config(tid)
    start, end = month_bounds(month)
    tirs_rows, tirs_recent, tirs_tot = ex.tirs(tid, cfg, start, end)
    ctx = {
        "message": message, "error": error, "can_edit": can_edit, "month": month, "start": start, "end": end,
        "today": date.today().isoformat(), "produits": cfg["produits"], "stocks": ex.stocks(tid, cfg),
        "registre": ex.registre(tid, cfg, start, end), "tirs": tirs_rows, "tirs_recent": tirs_recent,
        "tirs_tot": tirs_tot, "types_mvt": [(k, v[0]) for k, v in ex.MOUVEMENTS.items()],
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "explosifs.html", ctx)


# ---------------------------------------------------------------------------
# RÉSEAU — la mine rattache ses sous-traitants et reçoit leurs données
# ---------------------------------------------------------------------------
def reseau_view(request):
    from core import reseau
    from core.auth import get_user_manager
    tid = _tenant(request)
    user = request.ge_user
    is_admin = user.get("role") == "Administrateur" or bool(user.get("permissions", {}).get("can_add_users"))
    message, error = None, None
    month = (request.GET.get("month") or date.today().strftime("%Y-%m"))[:7]
    est_st = _profil(request) == "sous_traitant"
    new_code = None
    if request.method == "POST" and is_admin:
        a, P = request.POST.get("action"), request.POST
        ok, msg = None, None
        if not est_st and a == "create":
            ok, msg, _t = reseau.create_sous_traitant(
                tid, get_user_manager(), P.get("name"), P.get("admin_user"), P.get("admin_pass"),
                P.get("email"), P.get("phone"), P.get("rccm"), P.get("activite"))
        elif not est_st and a in ("suspend", "reactivate"):
            ok, msg = reseau.set_active(tid, P.get("child"), a == "reactivate")
        elif not est_st and a == "invite":
            ok, msg, new_code = reseau.create_invitation(tid, user.get("user", ""))
        elif not est_st and a == "revoke":
            ok, msg = reseau.revoke_invitation(tid, P.get("code"))
        elif not est_st and a == "detacher":
            ok, msg = reseau.detacher(tid, P.get("child"))
        elif est_st and a == "accept":
            ok, msg = reseau.accept_invitation(tid, P.get("code"))
        elif est_st and a == "engins":
            tous = P.get("tous") == "1"
            ok, msg = reseau.set_engins(tid, P.get("parent"), None if tous else P.getlist("engins"))
        elif est_st and a == "quitter":
            ok, msg = reseau.detacher(P.get("parent"), tid)
        if ok is not None:
            message, error = (msg, None) if ok else (None, msg)

    if est_st:
        from core.db import get_connection
        try:
            with get_connection(tid) as conn:
                engins = [dict(r) for r in conn.execute("SELECT id, model, type FROM machines ORDER BY id").fetchall()]
        except Exception:
            engins = []
        mines = reseau.mes_mines(tid)
        for m_ in mines:
            m_["tous"] = m_["engins"] is None
            m_["sel"] = set(m_["engins"] or [])
        ctx = {"message": message, "error": error, "is_admin": is_admin, "est_st": True,
               "mines": mines, "engins": engins,
               "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request))}
        return render(request, "reseau.html", ctx)

    rows, tot = reseau.consolidation(tid, month)
    detail = None
    st = request.GET.get("st")
    if st and reseau.is_child(tid, st):
        detail = next((r for r in rows if r["id"] == st), None)
    ctx = {
        "message": message, "error": error, "is_admin": is_admin, "est_st": False, "month": month,
        "rows": rows, "tot": tot, "detail": detail, "new_code": new_code,
        "invitations": reseau.list_invitations(tid) if is_admin else [],
        "billing_ok": storage.is_tenant_billing_ok(tid),
        "quota_used": reseau.usage(tid)[0], "quota_max": reseau.usage(tid)[1],
        "plan": storage.get_tenant_record(tid).get("plan") or "standard",
        "sub_end": storage.get_tenant_record(tid).get("subscription_end") or "",
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "reseau.html", ctx)


def heures_engins_view(request):
    """Heures par engin et par mois : reprise d'un tableau Excel, dumpers créés, contrat à l'heure."""
    from core import heures_engins as he
    from datetime import date
    tid = _tenant(request)
    perms = request.ge_user.get("permissions", {}) or {}
    can_edit = perms.get("can_modify_data", False) is not False
    voit_ca = bool(perms.get("finance"))
    peut_creer = bool(perms.get("maintenance"))
    who = request.ge_user.get("user", "Système")
    message = error = apercu = None
    source = ""

    def _num(v):
        n = he._nombre(v)
        return n if n is not None and n >= 0 else None

    def _an(v):
        return int(v) if str(v or "").isdigit() and 2000 <= int(v) <= 2100 else None

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        if action == "analyser":
            f, texte = request.FILES.get("fichier"), request.POST.get("texte") or ""
            try:
                if f:
                    if f.size > he.MAX_OCTETS:
                        raise ValueError("Fichier trop lourd (5 Mo maximum).")
                    feuilles, source = he.lire_xlsx(f.read()), f.name
                elif texte.strip():
                    feuilles, source = he.lire_texte(texte), "Tableau collé"
                else:
                    raise ValueError("Choisissez un fichier Excel ou collez le tableau.")
                blocs, ignores = he.analyser(feuilles, _an(request.POST.get("annee")))
                if not blocs:
                    error = ("Ce fichier ne contient que des tableaux de métrage : ils vont dans le volet forage." if ignores else
                             "Aucun tableau d'heures reconnu. Il faut une case « MOIS », les engins à droite et les mois en dessous.")
                elif any(not b["annee"] for b in blocs):
                    error = "L'année n'est pas écrite dans le titre du tableau : indiquez-la, puis relancez."
                else:
                    apercu = he.apercu(tid, blocs)
                    if apercu is None:
                        error = "Aucune heure trouvée dans ce tableau."
                    else:
                        apercu["ignores"] = ignores
            except ValueError as e:
                error = str(e)
        elif action == "enregistrer":
            try:
                donnees = json.loads(request.POST.get("donnees") or "[]")
            except ValueError:
                donnees = []
            creer = {}
            if peut_creer:
                for i in request.POST.getlist("creer"):
                    if i.isdigit() and request.POST.get("nom_" + i):
                        creer[request.POST["nom_" + i]] = {"modele": (request.POST.get("modele_" + i) or "").strip()[:60],
                                                           "capacite": _num(request.POST.get("capacite_" + i)) or 0}
            ok, msg = he.enregistrer(tid, donnees, creer, FleetManager(tid), request.POST.get("source"), who,
                                     priorite=request.POST.get("priorite") == "1")
            message, error = (msg, None) if ok else (None, msg)
        elif action == "taux" and voit_ca and _an(request.POST.get("annee")):
            taux = {request.POST["nom_" + i]: _num(request.POST.get("taux_" + i)) for i in request.POST.getlist("ligne") if request.POST.get("nom_" + i)}
            he.enregistrer_taux(tid, int(request.POST["annee"]), taux, request.POST.get("devise"))
            message = "Taux horaires %s enregistrés." % request.POST["annee"]
        elif action == "supprimer" and _an(request.POST.get("annee")):
            n = he.supprimer_annee(tid, int(request.POST["annee"]))
            message = "Totaux repris de %s supprimés (%d). Les saisies de poste ne changent pas." % (request.POST["annee"], n)

    annees = he.annees_disponibles(tid)
    annee = _an(request.GET.get("annee")) or _an(request.POST.get("annee")) or (annees[0] if annees else date.today().year)
    ctx = {
        "message": message, "error": error, "can_edit": can_edit, "voit_ca": voit_ca, "peut_creer": peut_creer,
        "apercu": apercu, "source": source, "annees": annees, "annee": annee, "syn": he.synthese(tid, annee),
        "devises": list(he.DEVISES.items()), "annee_texte": str(annee), "annee_prec": str(annee - 1),
        "nav_tabs": authorized_tabs(request.ge_user, _mine_type(request), _profil(request)),
    }
    return render(request, "heures_engins.html", ctx)


_VIEW_BY_SLUG = {
    "dashboard": dashboard_view,
    "planification": planification_view,
    "programme-poste": programme_poste_view,
    "besoins": besoins_view,
    "cycles": cycles_view,
    "production": production_view,
    "heures-engins": heures_engins_view,
    "usine": usine_view,
    "souterrain": souterrain_view,
    "carriere": carriere_view,
    "carburant": carburant_view,
    "maintenance": maintenance_view,
    "stock": stock_view,
    "finance": finance_view,
    "rentabilite": rentabilite_view,
    "soustraitants": soustraitants_view,
    "reseau": reseau_view,
    "carte": carte_view,
    "ingenierie": ingenierie_view,
    "sst": sst_view,
    "explosifs": explosifs_view,
    "messagerie": messagerie_view,
    "validation": validation_view,
    "rh": rh_view,
    "pointage": pointage_view,
    "marche-or": marche_or_view,
    "admin": admin_view,
}


def tab_view(request, slug):
    user = request.ge_user
    tab = TAB_BY_SLUG.get(slug)
    if not tab or not can_access(user, slug, _mine_type(request), _profil(request)):
        return _forbidden(request, slug)
    view = _VIEW_BY_SLUG.get(slug)
    if view:
        return view(request)
    return render(request, "placeholder.html", {"tab": tab})


def _forbidden(request, slug):
    user = getattr(request, "ge_user", None)
    tabs = authorized_tabs(user, _mine_type(request), _profil(request)) if user else []
    return render(request, "forbidden.html", {"slug": slug, "nav_tabs": tabs}, status=403)
