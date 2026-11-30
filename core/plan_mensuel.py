"""Plan mensuel de la mine et suivi réel / plan — GEMining.

Un plan par mois (AAAA-MM), stocké dans `plan_mensuel.json` :
  - tonnes de minerai et de stérile (le ratio de découverture en découle),
  - teneur planifiée (g/t) — les onces contenues en découlent,
  - tonnes traitées à l'usine (facultatif, pour la phase usine),
  - heures de marche cibles, disponibilité mécanique et UoA cibles (%).
Les engins planifiés du mois sont ceux de la page Performance
(`core.kpi`, fichier `engins_planifies.json`) : une seule source.

Suivi :
  - réel = production par voyage (`core.production`) et modèle de temps (`core.kpi`) ;
  - plan « à date » = plan du mois × jours écoulés ÷ jours du mois (linéaire) ;
  - semaines DIMANCHE → SAMEDI coupées aux bornes du mois, plan au prorata des jours.
Rien n'est inventé : un objectif non saisi reste vide et son écart n'est pas calculé.
"""
from datetime import date, datetime, timedelta

from . import storage
from .kpi import fleet_kpis, month_bounds
from .production import GRAMMES_PAR_ONCE, load_config as prod_config, summary as prod_summary

PLAN_FILE = "plan_mensuel.json"

FIELDS = [
    # (clé, libellé, unité)
    ("minerai_t", "Minerai", "t"),
    ("sterile_t", "Stérile", "t"),
    ("teneur", "Teneur planifiée", "g/t"),
    ("traite_t", "Tonnes traitées (usine)", "t"),
    ("heures_marche", "Heures de marche flotte", "h"),
    ("dispo_pct", "Disponibilité mécanique cible", "%"),
    ("uoa_pct", "UoA cible", "%"),
]


def _num(v):
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        n = float(str(v).replace(",", ".").replace(" ", ""))
        return n if n >= 0 else None
    except (TypeError, ValueError):
        return None


def _month(m):
    try:
        return datetime.strptime(str(m)[:7] + "-01", "%Y-%m-%d").strftime("%Y-%m")
    except (TypeError, ValueError):
        return date.today().strftime("%Y-%m")


def load_all(tid):
    data = storage.load_tenant_json(tid, PLAN_FILE, {}) or {}
    return data if isinstance(data, dict) else {}


def get_plan(tid, month):
    p = load_all(tid).get(_month(month)) or {}
    return {k: _num(p.get(k)) for k, _l, _u in FIELDS} | {"note": str(p.get("note") or "")[:300]}


def save_plan(tid, month, values):
    data = load_all(tid)
    entry = {k: _num(values.get(k)) for k, _l, _u in FIELDS}
    entry["note"] = str(values.get("note") or "").strip()[:300]
    data[_month(month)] = entry
    storage.save_tenant_json(tid, PLAN_FILE, data)


def derived(plan):
    """Valeurs dérivées du plan : total, ratio, onces contenues."""
    mi, st, te = plan.get("minerai_t"), plan.get("sterile_t"), plan.get("teneur")
    return {
        "total_t": (mi or 0) + (st or 0) if (mi is not None or st is not None) else None,
        "ratio": round(st / mi, 2) if (mi and st is not None) else None,
        "onces": round(mi * te / GRAMMES_PAR_ONCE, 1) if (mi is not None and te is not None) else None,
    }


def _weeks_in_month(first, last):
    """Semaines dimanche → samedi coupées aux bornes du mois."""
    out = []
    d = first
    while d <= last:
        end = min(last, d + timedelta(days=(5 - d.weekday()) % 7))  # samedi (weekday 5)
        out.append((d, end))
        d = end + timedelta(days=1)
    return out


def _cmp(plan_v, real_v, higher_is_better=True):
    if plan_v is None or real_v is None:
        return {"plan": plan_v, "reel": real_v, "ecart": None, "pct": None, "ok": None}
    ecart = real_v - plan_v
    pct = round(real_v / plan_v * 100, 1) if plan_v else None
    ok = (ecart >= 0) if higher_is_better else (ecart <= 0)
    return {"plan": round(plan_v, 2), "reel": round(real_v, 2), "ecart": round(ecart, 2), "pct": pct, "ok": ok}


def _traite(tid, start, end):
    """Tonnes alimentées à l'usine sur la période (None si aucune saisie usine)."""
    try:
        from .usine import synthese
        sy = synthese(tid, start, end)
        return sy["tonnes"] if sy["nb_postes"] else None
    except Exception:
        return None


def suivi(tid, month, today=None):
    """Plan du mois, réel à date et par semaine (dimanche → samedi)."""
    today = today or date.today()
    m = _month(month)
    start, end = month_bounds(m)
    first = datetime.strptime(start, "%Y-%m-%d").date()
    last = datetime.strptime(end, "%Y-%m-%d").date()
    n_days = (last - first).days + 1
    if today < first:
        elapsed = 0
    else:
        elapsed = (min(today, last) - first).days + 1
    frac = elapsed / n_days if n_days else 0

    plan = get_plan(tid, m)
    der = derived(plan)
    cfg = prod_config(tid)
    real_end = min(today, last).isoformat() if elapsed else start
    prod = prod_summary(tid, cfg, start, real_end) if elapsed else prod_summary(tid, cfg, start, start)
    k = (fleet_kpis(tid, start, end, today=today) or {}).get("fleet", {}) if elapsed else {}

    def pro(v):
        return v * frac if v is not None else None

    a_date = {
        "minerai": _cmp(pro(plan["minerai_t"]), prod["minerai"]),
        "sterile": _cmp(pro(plan["sterile_t"]), prod["sterile"]),
        "total": _cmp(pro(der["total_t"]), prod["total"]),
        "ratio": _cmp(der["ratio"], prod["ratio"], higher_is_better=False),
        "teneur": _cmp(plan["teneur"], prod["teneur"]),
        "onces": _cmp(pro(der["onces"]), prod["onces"]),
        "heures_marche": _cmp(pro(plan["heures_marche"]), k.get("marche")),
        "dispo": _cmp(plan["dispo_pct"], k.get("dispo")),
        "uoa": _cmp(plan["uoa_pct"], k.get("uoa")),
        "traite": _cmp(pro(plan["traite_t"]), _traite(tid, start, real_end) if elapsed else None),
    }
    # Projection fin de mois au rythme actuel (linéaire).
    proj = {}
    if elapsed:
        for key, real in (("minerai", prod["minerai"]), ("sterile", prod["sterile"]), ("total", prod["total"])):
            proj[key] = round(real / elapsed * n_days, 1)

    semaines = []
    for ws, we in _weeks_in_month(first, last):
        days = (we - ws).days + 1
        f = days / n_days
        future = ws > today
        ps = prod_summary(tid, cfg, ws.isoformat(), min(we, today).isoformat()) if not future else None
        partial = (not future) and we > today
        if partial:  # semaine en cours : plan au prorata des jours écoulés
            f = ((today - ws).days + 1) / n_days
        plan_mi = plan["minerai_t"] * f if plan["minerai_t"] is not None else None
        plan_st = plan["sterile_t"] * f if plan["sterile_t"] is not None else None
        semaines.append({
            "du": ws.isoformat(), "au": we.isoformat(), "jours": days,
            "statut": "à venir" if future else ("en cours" if partial else "terminée"),
            "minerai": _cmp(plan_mi, ps["minerai"] if ps else None),
            "sterile": _cmp(plan_st, ps["sterile"] if ps else None),
            "ratio_reel": ps["ratio"] if ps else None,
            "teneur_reelle": ps["teneur"] if ps else None,
        })

    return {
        "month": m, "start": start, "end": end, "jours_mois": n_days, "jours_ecoules": elapsed,
        "plan": plan, "derive": der, "a_date": a_date, "projection": proj,
        "semaines": semaines, "prod": prod, "flotte": k,
        "plan_vide": all(plan[k] is None for k, _l, _u in FIELDS),
    }
