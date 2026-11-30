"""Modèle de temps et indicateurs de flotte — GEMining.

Tous les indicateurs sont calculés à partir des SAISIES DATÉES (jamais des
compteurs cumulés de la fiche engin) :
  - heures de marche : `manual_entries.hours_worked` (H-mètre fin − début) ;
  - arrêts : `shift_incidents` (Données ingénierie › Pannes et arrêts) ;
  - tonnes : production par voyage (`voyages`), sinon saisies par engin.

Modèle de temps (par engin PLANIFIÉ, sur la période) :

    Heures calendrier (C)   = 24 h × jours où l'engin est planifié
      − Maintenance (M)     = pannes + arrêts non programmés + arrêts programmés
    = Heures disponibles (D)
      − Attente (S)         = attentes opérationnelles + autres arrêts
      − Non justifié        = D − S − marche (temps non expliqué par les saisies)
    = Heures de marche (W)

    Disponibilité mécanique = D ÷ C
    UoA (utilisation de la disponibilité) = W ÷ D
    Utilisation effective (EU) = W ÷ C
    MTBF = W ÷ nombre de pannes ; MTTR = heures de panne ÷ nombre de pannes

Engins planifiés : liste par mois (AAAA-MM) dans `engins_planifies.json`.
Un mois sans liste ⇒ toute la flotte est considérée comme planifiée (signalé).
La période est bornée à aujourd'hui (pas d'heures calendrier pour l'avenir).
"""
from datetime import date, datetime, timedelta

from . import storage
from .db import get_connection

PLANNED_FILE = "engins_planifies.json"

# Types d'arrêt (Données ingénierie) -> catégorie du modèle de temps.
CAT_PANNE = "panne"              # maintenance non programmée
CAT_MAINT_PROG = "maint_prog"    # maintenance programmée
CAT_ATTENTE = "attente"          # engin disponible mais à l'arrêt
INCIDENT_CATEGORIES = {
    "Panne": CAT_PANNE,
    "Arrêt non programmé": CAT_PANNE,
    "Arrêt programmé": CAT_MAINT_PROG,
    "Attente (opérationnelle)": CAT_ATTENTE,
    "Autre": CAT_ATTENTE,
}


def _d(s):
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def _pct(num, den):
    return round(num / den * 100, 1) if den and den > 0 else None


# ---------------------------------------------------------------------------
# Engins planifiés (par mois)
# ---------------------------------------------------------------------------
def load_planned(tid):
    data = storage.load_tenant_json(tid, PLANNED_FILE, {}) or {}
    return {k: [str(x) for x in v] for k, v in data.items() if isinstance(v, list)}


def save_planned_month(tid, month, ids):
    data = load_planned(tid)
    data[str(month)[:7]] = sorted({str(i) for i in ids if str(i).strip()})
    storage.save_tenant_json(tid, PLANNED_FILE, data)


def clear_planned_month(tid, month):
    data = load_planned(tid)
    data.pop(str(month)[:7], None)
    storage.save_tenant_json(tid, PLANNED_FILE, data)


# ---------------------------------------------------------------------------
# Calcul
# ---------------------------------------------------------------------------
def fleet_kpis(tid, start, end, today=None, engins=None):
    """Indicateurs de flotte sur [start, end]. Retourne un dict (flotte + engins).

    engins : liste d'identifiants à retenir (None = tous) — sert au partage
    d'une partie de la flotte d'un sous-traitant avec une mine donnée."""
    today = today or date.today()
    s, e = _d(start), _d(end)
    if not s or not e or e < s:
        return None
    e_eff = min(e, today)
    planned_cfg = load_planned(tid)

    with get_connection(tid) as conn:
        machines = [dict(r) for r in conn.execute(
            "SELECT id, model, type, status FROM machines ORDER BY id").fetchall()]
        if engins is not None:
            _keep = set(engins)
            machines = [m for m in machines if m["id"] in _keep]
        worked = {}
        prod_entries = {}
        for r in conn.execute(
                "SELECT machine_id, entry_date, COALESCE(hours_worked,0) h, COALESCE(production_tonnes,0) t "
                "FROM manual_entries WHERE entry_date >= ? AND entry_date <= ?", (start, end)).fetchall():
            worked.setdefault(r["machine_id"], {})
            worked[r["machine_id"]][r["entry_date"][:10]] = worked[r["machine_id"]].get(r["entry_date"][:10], 0) + (r["h"] or 0)
            prod_entries[r["machine_id"]] = prod_entries.get(r["machine_id"], 0) + (r["t"] or 0)
        incidents = [dict(r) for r in conn.execute(
            "SELECT machine_id, entry_date, incident_type, COALESCE(duration_hours,0) h "
            "FROM shift_incidents WHERE entry_date >= ? AND entry_date <= ?", (start, end)).fetchall()]
        voy_truck, voy_loader, has_voy = {}, {}, False
        try:
            conn.execute("SELECT 1 FROM voyages LIMIT 1")
            for r in conn.execute(
                    "SELECT camion_id, chargeur_id, SUM(tonnes) t, SUM(nb_voyages) n FROM voyages "
                    "WHERE date >= ? AND date <= ? GROUP BY camion_id, chargeur_id", (start, end)).fetchall():
                has_voy = True
                a = voy_truck.setdefault(r["camion_id"], {"t": 0.0, "n": 0.0})
                a["t"] += r["t"] or 0
                a["n"] += r["n"] or 0
                if r["chargeur_id"]:
                    voy_loader[r["chargeur_id"]] = voy_loader.get(r["chargeur_id"], 0) + (r["t"] or 0)
        except Exception:
            has_voy = False

    ids = [m["id"] for m in machines]
    months_missing = set()

    def planned_on(mid, day):
        lst = planned_cfg.get(day.strftime("%Y-%m"))
        if lst is None:
            months_missing.add(day.strftime("%Y-%m"))
            return True
        return mid in lst

    rows = []
    fl = {k: 0.0 for k in ("C", "panne", "maint_prog", "attente", "W", "W_hors_plan", "n_pannes")}
    for m in machines:
        mid = m["id"]
        planned_days = {d.isoformat() for d in _days(s, e_eff) if planned_on(mid, d)}
        C = 24.0 * len(planned_days)
        cat = {CAT_PANNE: 0.0, CAT_MAINT_PROG: 0.0, CAT_ATTENTE: 0.0}
        n_pannes = 0
        for i in incidents:
            if i["machine_id"] != mid or i["entry_date"][:10] not in planned_days:
                continue
            c = INCIDENT_CATEGORIES.get(i["incident_type"], CAT_ATTENTE)
            cat[c] += i["h"] or 0
            if c == CAT_PANNE:
                n_pannes += 1
        w_days = worked.get(mid, {})
        W = sum(h for d, h in w_days.items() if d in planned_days)
        W_hors = sum(h for d, h in w_days.items() if d not in planned_days)
        M = cat[CAT_PANNE] + cat[CAT_MAINT_PROG]
        D = max(0.0, C - M)
        non_justifie = D - cat[CAT_ATTENTE] - W
        is_truck = m["type"] in ("Dumper", "Camion")
        if has_voy:
            tonnes = (voy_truck.get(mid) or {}).get("t", 0.0) if is_truck else voy_loader.get(mid, 0.0)
            src = "voyages"
        else:
            tonnes = prod_entries.get(mid, 0.0)
            src = "saisies"
        rows.append({
            "id": mid, "model": m["model"], "type": m["type"], "statut": m["status"],
            "jours_planifies": len(planned_days),
            "calendrier": round(C, 1), "pannes_h": round(cat[CAT_PANNE], 1),
            "maint_prog_h": round(cat[CAT_MAINT_PROG], 1), "disponible": round(D, 1),
            "attente_h": round(cat[CAT_ATTENTE], 1), "marche": round(W, 1),
            "non_justifie": round(non_justifie, 1), "hors_plan_h": round(W_hors, 1),
            "dispo": _pct(D, C), "uoa": _pct(W, D), "eu": _pct(W, C),
            "n_pannes": n_pannes,
            "mtbf": round(W / n_pannes, 1) if n_pannes else None,
            "mttr": round(cat[CAT_PANNE] / n_pannes, 1) if n_pannes else None,
            "tonnes": round(tonnes, 1), "tonnes_source": src,
            "voyages": round((voy_truck.get(mid) or {}).get("n", 0.0), 1) if is_truck else None,
            "tph": round(tonnes / W, 1) if W > 0 and tonnes else None,
        })
        fl["C"] += C
        fl["panne"] += cat[CAT_PANNE]
        fl["maint_prog"] += cat[CAT_MAINT_PROG]
        fl["attente"] += cat[CAT_ATTENTE]
        fl["W"] += W
        fl["W_hors_plan"] += W_hors
        fl["n_pannes"] += n_pannes

    M = fl["panne"] + fl["maint_prog"]
    D = max(0.0, fl["C"] - M)
    planned_rows = [r for r in rows if r["jours_planifies"] > 0]
    fleet = {
        "start": start, "end": end, "end_effectif": e_eff.isoformat(),
        "jours": (e_eff - s).days + 1 if e_eff >= s else 0,
        "engins": len(machines), "engins_planifies": len(planned_rows),
        "calendrier": round(fl["C"], 1), "pannes_h": round(fl["panne"], 1),
        "maint_prog_h": round(fl["maint_prog"], 1), "disponible": round(D, 1),
        "attente_h": round(fl["attente"], 1), "marche": round(fl["W"], 1),
        "non_justifie": round(D - fl["attente"] - fl["W"], 1),
        "hors_plan_h": round(fl["W_hors_plan"], 1),
        "dispo": _pct(D, fl["C"]), "uoa": _pct(fl["W"], D), "eu": _pct(fl["W"], fl["C"]),
        "n_pannes": int(fl["n_pannes"]),
        "mtbf": round(fl["W"] / fl["n_pannes"], 1) if fl["n_pannes"] else None,
        "mttr": round(fl["panne"] / fl["n_pannes"], 1) if fl["n_pannes"] else None,
        "mois_sans_plan": sorted(months_missing),
        "tonnes_source": "voyages" if has_voy else "saisies",
    }
    rows.sort(key=lambda r: (r["jours_planifies"] == 0, -(r["uoa"] or -1), r["id"]))
    return {"fleet": fleet, "rows": rows, "machine_ids": ids}


def month_bounds(month=None):
    """(premier jour, dernier jour) du mois AAAA-MM (mois courant par défaut)."""
    try:
        first = datetime.strptime(str(month)[:7] + "-01", "%Y-%m-%d").date()
    except (TypeError, ValueError):
        first = date.today().replace(day=1)
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first.isoformat(), (nxt - timedelta(days=1)).isoformat()
