"""Stocks ROM, usine de traitement, coulées et réconciliation — GEMining.

Chaîne suivie :  MINE (voyages de minerai) → STOCKS (ROM pad, stock basse teneur,
concasseur…) → USINE (tonnes alimentées, teneur en tête, résidus) → COULÉES (lingots).

Stocks
  - Toute DESTINATION de voyages de minerai est un stock.
  - Entrées  = voyages de minerai vers ce stock (tonnes, teneur mine si saisie).
  - Sorties  = tonnes alimentées à l'usine depuis ce stock (saisie usine).
  - Ajustements = levé topographique / correction (tonnes + ou −).
  - Teneur du stock = moyenne pondérée des entrées à teneur connue (coût moyen) ;
    une sortie part à la teneur courante du stock.

Usine (par poste) : tonnes alimentées, stock d'origine, teneur en tête (labo),
teneur des résidus, heures de marche, heures d'arrêt.
  - Or alimenté (oz) = t × teneur en tête ÷ 31,1035
  - Récupération métallurgique = (tête − résidus) ÷ tête

Coulées : poids brut (g) × titre (‰) = or fin ; onces coulées = or fin ÷ 31,1035.

Réconciliation du mois :
  - onces livrées selon la MINE = sorties de stock × teneur mine du stock ;
  - onces alimentées selon l'USINE = tonnes × teneur en tête (labo) ;
  - facteur mine → usine = onces usine ÷ onces mine (1,00 = modèle juste) ;
  - récupération globale = onces coulées ÷ onces alimentées (sensible à l'or
    en circuit : à lire sur plusieurs mois).
Rien n'est inventé : une teneur manquante ⇒ indicateur « — » avec sa couverture.
"""
import uuid
from datetime import date, datetime

from .db import get_connection
from .production import GRAMMES_PAR_ONCE, _ensure_table as _ensure_voyages

POSTES = ["Jour", "Nuit"]


def _num(v, lo=None):
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        n = float(str(v).replace(",", ".").replace(" ", ""))
        if lo is not None and n < lo:
            return None
        return n
    except (TypeError, ValueError):
        return None


def _txt(v, mx=120):
    return ("" if v is None else str(v)).strip()[:mx]


def _iso(v):
    try:
        return datetime.strptime(_txt(v, 10), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return date.today().isoformat()


def _oz(t, g):
    return t * g / GRAMMES_PAR_ONCE


def _ensure(conn):
    _ensure_voyages(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS usine_postes (
            id TEXT PRIMARY KEY, date TEXT NOT NULL, poste TEXT DEFAULT 'Jour',
            stock TEXT DEFAULT '', tonnes REAL DEFAULT 0,
            teneur_tete REAL, teneur_residus REAL,
            heures_marche REAL, heures_arret REAL,
            note TEXT DEFAULT '', saisi_par TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS coulees (
            id TEXT PRIMARY KEY, date TEXT NOT NULL, numero TEXT DEFAULT '',
            poids_brut_g REAL DEFAULT 0, titre_pm REAL, or_fin_g REAL DEFAULT 0,
            note TEXT DEFAULT '', saisi_par TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS stock_ajustements (
            id TEXT PRIMARY KEY, date TEXT NOT NULL, stock TEXT NOT NULL,
            tonnes REAL DEFAULT 0, teneur REAL, note TEXT DEFAULT '',
            saisi_par TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


# ---------------------------------------------------------------------------
# Saisies
# ---------------------------------------------------------------------------
def add_poste(tid, d, poste, stock, tonnes, teneur_tete, teneur_residus, h_marche, h_arret, note, who):
    t = _num(tonnes, 0)
    if not t:
        return False, "Indiquez les tonnes alimentées."
    tt, tr = _num(teneur_tete, 0), _num(teneur_residus, 0)
    if tt is not None and tr is not None and tr > tt:
        return False, "La teneur des résidus ne peut pas dépasser la teneur en tête."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO usine_postes (id,date,poste,stock,tonnes,teneur_tete,teneur_residus,heures_marche,heures_arret,note,saisi_par) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _iso(d), poste if poste in POSTES else "Jour", _txt(stock), t, tt, tr,
                      _num(h_marche, 0), _num(h_arret, 0), _txt(note, 300), _txt(who, 60)))
    return True, "Poste usine enregistré : %s t alimentées." % _f(t, 1)


def add_coulee(tid, d, numero, poids_brut_g, titre_pm, note, who):
    pb, ti = _num(poids_brut_g, 0), _num(titre_pm, 0)
    if not pb:
        return False, "Indiquez le poids brut du lingot (g)."
    if ti is not None and ti > 1000:
        return False, "Le titre s'exprime en millièmes (‰), au maximum 1000."
    fin = pb * ti / 1000 if ti is not None else None
    if fin is None:
        return False, "Indiquez le titre (‰) pour calculer l'or fin."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO coulees (id,date,numero,poids_brut_g,titre_pm,or_fin_g,note,saisi_par) VALUES (?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _iso(d), _txt(numero, 40), pb, ti, fin, _txt(note, 300), _txt(who, 60)))
    return True, "Coulée enregistrée : %s g d'or fin (%s oz)." % (_f(fin, 1), _f(fin / GRAMMES_PAR_ONCE, 2))


def add_ajustement(tid, d, stock, tonnes, teneur, note, who):
    s, t = _txt(stock), _num(tonnes)
    if not s or not t:
        return False, "Indiquez le stock et les tonnes (+ ou −)."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO stock_ajustements (id,date,stock,tonnes,teneur,note,saisi_par) VALUES (?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _iso(d), s, t, _num(teneur, 0), _txt(note, 300), _txt(who, 60)))
    return True, "Ajustement de stock enregistré (%s : %+.1f t)." % (s, t)


def delete(tid, table, rid):
    if table not in ("usine_postes", "coulees", "stock_ajustements"):
        return
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("DELETE FROM %s WHERE id = ?" % table, (_txt(rid, 40),))


def _f(v, nd=1):
    return ("{:,.%df}" % nd).format(v).replace(",", " ").replace(".", ",")


# ---------------------------------------------------------------------------
# Stocks (simulation chronologique, teneur au coût moyen)
# ---------------------------------------------------------------------------
def _movements(conn, end):
    mv = []
    for r in conn.execute("SELECT date, destination s, tonnes t, teneur g FROM voyages "
                          "WHERE classe = 'minerai' AND date <= ?", (end,)).fetchall():
        mv.append((r["date"], 0, r["s"] or "—", r["t"] or 0, r["g"], "entree"))
    for r in conn.execute("SELECT date, stock s, tonnes t, teneur g FROM stock_ajustements WHERE date <= ?", (end,)).fetchall():
        mv.append((r["date"], 1, r["s"], r["t"] or 0, r["g"], "ajust"))
    for r in conn.execute("SELECT id, date, stock s, tonnes t FROM usine_postes WHERE date <= ?", (end,)).fetchall():
        mv.append((r["date"], 2, r["s"] or "—", r["t"] or 0, r["id"], "sortie"))
    mv.sort(key=lambda x: (x[0], x[1]))
    return mv


def stocks(tid, start, end, grades_out=None):
    """État des stocks sur [start, end] : ouverture, entrées, sorties, ajustements,
    clôture, teneur ; et onces sorties selon la mine (pour la réconciliation).
    grades_out (dict) reçoit {id poste usine: teneur mine de la sortie}."""
    with get_connection(tid) as conn:
        _ensure(conn)
        mv = _movements(conn, end)
    st = {}

    def S(name):
        return st.setdefault(name, {"stock": name, "t": 0.0, "t_g": 0.0, "g": 0.0, "ouv": 0.0, "ouv_g": None,
                                    "entrees": 0.0, "sorties": 0.0, "ajust": 0.0,
                                    "oz_sorties_mine": 0.0, "t_sorties_g": 0.0})
    for d, _o, name, t, g, kind in mv:
        s = S(name)
        in_period = d >= start
        if kind == "ajust" and t < 0:  # retrait (levé topo) à la teneur courante
            grade = s["g"] / s["t_g"] if s["t_g"] > 0 else None
            if grade is not None:
                part = min(-t, s["t_g"])
                s["g"] -= part * grade
                s["t_g"] -= part
            s["t"] += t
            if in_period:
                s["ajust"] += t
        elif kind in ("entree", "ajust"):
            s["t"] += t
            if g is not None and t > 0:
                s["t_g"] += t
                s["g"] += t * g
            if in_period:
                s["entrees" if kind == "entree" else "ajust"] += t
        else:  # sortie vers l'usine, à la teneur courante du stock
            grade = s["g"] / s["t_g"] if s["t_g"] > 0 else None
            if grade is not None and s["t_g"] > 0:
                part = min(t, s["t_g"])
                s["g"] -= part * grade
                s["t_g"] -= part
            s["t"] -= t
            if grades_out is not None and grade is not None:
                grades_out[g] = grade  # g = id du poste usine
            if in_period:
                s["sorties"] += t
                if grade is not None:
                    s["oz_sorties_mine"] += _oz(t, grade)
                    s["t_sorties_g"] += t
        if not in_period:
            s["ouv"] = s["t"]
            s["ouv_g"] = (s["g"] / s["t_g"]) if s["t_g"] > 0 else None
    rows = []
    for s in st.values():
        rows.append({
            "stock": s["stock"], "ouverture": round(s["ouv"], 1),
            "entrees": round(s["entrees"], 1), "sorties": round(s["sorties"], 1),
            "ajustements": round(s["ajust"], 1), "cloture": round(s["t"], 1),
            "teneur": round(s["g"] / s["t_g"], 2) if s["t_g"] > 0 else None,
            "oz_stock": round(s["g"] / GRAMMES_PAR_ONCE, 1) if s["t_g"] > 0 else None,
            "negatif": s["t"] < -0.05,
            "oz_sorties_mine": s["oz_sorties_mine"], "t_sorties_g": s["t_sorties_g"],
        })
    rows.sort(key=lambda r: -r["cloture"])
    return rows


# ---------------------------------------------------------------------------
# Usine, coulées, réconciliation
# ---------------------------------------------------------------------------
def lists(tid, start, end):
    with get_connection(tid) as conn:
        _ensure(conn)
        postes = [dict(r) for r in conn.execute(
            "SELECT * FROM usine_postes WHERE date >= ? AND date <= ? ORDER BY date DESC, created_at DESC", (start, end))]
        coul = [dict(r) for r in conn.execute(
            "SELECT * FROM coulees WHERE date >= ? AND date <= ? ORDER BY date DESC, created_at DESC", (start, end))]
        ajust = [dict(r) for r in conn.execute(
            "SELECT * FROM stock_ajustements WHERE date >= ? AND date <= ? ORDER BY date DESC", (start, end))]
        mine_stocks = [r["s"] for r in conn.execute(
            "SELECT DISTINCT destination s FROM voyages WHERE classe='minerai' AND destination != ''")]
    return postes, coul, ajust, mine_stocks


def synthese(tid, start, end):
    postes, coul, ajust, mine_stocks = lists(tid, start, end)
    t = sum(p["tonnes"] or 0 for p in postes)
    t_tete = sum(p["tonnes"] or 0 for p in postes if p["teneur_tete"] is not None)
    oz_alim = sum(_oz(p["tonnes"] or 0, p["teneur_tete"]) for p in postes if p["teneur_tete"] is not None)
    t_rec = sum(p["tonnes"] or 0 for p in postes if p["teneur_tete"] and p["teneur_residus"] is not None)
    g_tete_rec = sum((p["tonnes"] or 0) * p["teneur_tete"] for p in postes if p["teneur_tete"] and p["teneur_residus"] is not None)
    g_res_rec = sum((p["tonnes"] or 0) * p["teneur_residus"] for p in postes if p["teneur_tete"] and p["teneur_residus"] is not None)
    h_m = sum(p["heures_marche"] or 0 for p in postes)
    h_a = sum(p["heures_arret"] or 0 for p in postes)
    or_fin = sum(c["or_fin_g"] or 0 for c in coul)
    oz_coul = or_fin / GRAMMES_PAR_ONCE
    grades_out = {}
    st = stocks(tid, start, end, grades_out)
    oz_mine = sum(s["oz_sorties_mine"] for s in st)
    t_sort_g = sum(s["t_sorties_g"] for s in st)
    # Facteur mine → usine sur les MÊMES postes : teneur en tête labo connue ET teneur mine de la sortie connue.
    both = [p for p in postes if p["teneur_tete"] is not None and grades_out.get(p["id"]) is not None]
    g_usine = sum((p["tonnes"] or 0) * p["teneur_tete"] for p in both)
    g_mine = sum((p["tonnes"] or 0) * grades_out[p["id"]] for p in both)
    t_both = sum(p["tonnes"] or 0 for p in both)
    return {
        "tonnes": round(t, 1), "nb_postes": len(postes),
        "teneur_tete": round(oz_alim * GRAMMES_PAR_ONCE / t_tete, 2) if t_tete else None,
        "couverture_tete_pct": round(t_tete / t * 100) if t else None,
        "oz_alimentees": round(oz_alim, 1) if t_tete else None,
        "recuperation_metal": round((g_tete_rec - g_res_rec) / g_tete_rec * 100, 1) if g_tete_rec else None,
        "couverture_rec_pct": round(t_rec / t * 100) if t else None,
        "heures_marche": round(h_m, 1), "heures_arret": round(h_a, 1),
        "debit_tph": round(t / h_m, 1) if h_m else None,
        "dispo_usine": round(h_m / (h_m + h_a) * 100, 1) if (h_m + h_a) else None,
        "nb_coulees": len(coul), "or_fin_g": round(or_fin, 1), "oz_coulees": round(oz_coul, 2),
        "recuperation_globale": round(oz_coul / oz_alim * 100, 1) if (oz_alim and coul) else None,
        "oz_livrees_mine": round(oz_mine, 1) if t_sort_g else None,
        "couverture_mine_pct": round(t_sort_g / t * 100) if t else None,
        "facteur_mine_usine": round(g_usine / g_mine, 3) if g_mine else None,
        "couverture_facteur_pct": round(t_both / t * 100) if t else None,
        "stocks": st, "postes": postes, "coulees": coul, "ajustements": ajust,
        "stock_names": sorted({s["stock"] for s in st if s["stock"] != "—"} | set(mine_stocks)),
    }
