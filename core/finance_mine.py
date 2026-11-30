"""Rentabilité de la mine — deux modes par entreprise (FCFA, données réelles).

MODE « propriétaire » (la société exploite sa mine et vend l'or)
  - revenu = ventes d'or RÉELLES (onces × prix réalisé × taux), jamais un cours estimé ;
  - coût cash par once  = coûts « cash » du mois ÷ onces coulées ;
  - AISC par once        = (coûts cash + G&A + redevances + investissement de maintien) ÷ onces coulées ;
  - coût par tonne déplacée, par tonne de minerai, par tonne traitée.

MODE « sous-traitant » (la société travaille pour un donneur d'ordre)
  - chiffre d'affaires facturable = Σ tarif × quantité RÉELLE du mois :
      tonnes de minerai / de stérile / totales (production par voyage),
      BCM (seulement si les densités sont renseignées), heures de marche (H-mètre),
      forfait mensuel ;
  - marge = CA − coûts ; coût et prix par tonne.

Coûts : saisis par mois et par catégorie (FCFA). Le carburant est repris
automatiquement des RAVITAILLEMENTS (fuel_logs, convertis en FCFA) si aucun
montant « Carburant » n'est saisi pour le mois — on ne l'additionne jamais
deux fois.
"""
import uuid
from datetime import date, datetime

from . import storage
from .db import get_connection
from .kpi import fleet_kpis, month_bounds
from .production import GRAMMES_PAR_ONCE, load_config as prod_config, summary as prod_summary

CONFIG_FILE = "finance_mine.json"
MODES = {"proprietaire": "Mine propriétaire (vente d'or)", "sous_traitant": "Sous-traitant minier (facturation)"}

# (clé, libellé, type) — type « cash » : coût cash ; « aisc » : ajouté seulement à l'AISC.
CATEGORIES = [
    ("main_oeuvre", "Main d'œuvre", "cash"),
    ("carburant", "Carburant", "cash"),
    ("maintenance", "Maintenance & pièces", "cash"),
    ("explosifs_forage", "Explosifs & forage", "cash"),
    ("sous_traitance", "Sous-traitance", "cash"),
    ("usine", "Usine (réactifs, énergie)", "cash"),
    ("autres", "Autres coûts d'exploitation", "cash"),
    ("frais_generaux", "Frais généraux (G&A)", "aisc"),
    ("redevances", "Redevances & taxes minières", "aisc"),
    ("investissement_maintien", "Investissement de maintien", "aisc"),
]
CAT = {k: {"label": l, "type": t} for k, l, t in CATEGORIES}

BASES = {
    "tonne_minerai": "Tonne de minerai",
    "tonne_sterile": "Tonne de stérile",
    "tonne_totale": "Tonne déplacée (minerai + stérile)",
    "bcm": "BCM (m³ en place)",
    "heure_marche": "Heure de marche (engins)",
    "forfait": "Forfait mensuel",
}


def _num(v, lo=None):
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        n = float(str(v).replace(",", ".").replace(" ", ""))
        return None if (lo is not None and n < lo) else n
    except (TypeError, ValueError):
        return None


def _txt(v, mx=120):
    return ("" if v is None else str(v)).strip()[:mx]


def _ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS couts_mine (
        id TEXT PRIMARY KEY, mois TEXT NOT NULL, categorie TEXT NOT NULL,
        montant REAL DEFAULT 0, note TEXT DEFAULT '', saisi_par TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ventes_or (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, onces REAL DEFAULT 0,
        prix_usd_oz REAL DEFAULT 0, taux_fcfa REAL DEFAULT 0, montant REAL DEFAULT 0,
        acheteur TEXT DEFAULT '', note TEXT DEFAULT '', saisi_par TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def load_config(tid):
    c = storage.load_tenant_json(tid, CONFIG_FILE, {}) or {}
    tarifs = []
    for t in c.get("tarifs") or []:
        if isinstance(t, dict) and t.get("base") in BASES and _num(t.get("prix"), 0) is not None:
            tarifs.append({"id": _txt(t.get("id"), 20) or uuid.uuid4().hex[:8], "libelle": _txt(t.get("libelle"), 80),
                           "base": t["base"], "prix": _num(t.get("prix"), 0), "client": _txt(t.get("client"), 80)})
    mode = c.get("mode") if c.get("mode") in MODES else ""
    if not mode and storage.get_tenant_record(tid).get("profil") == "sous_traitant":
        mode = "sous_traitant"  # sous-traitant rattaché à une mine
    return {"mode": mode, "tarifs": tarifs}


def save_config(tid, cfg):
    storage.save_tenant_json(tid, CONFIG_FILE, cfg)


# ---------------------------------------------------------------------------
# Saisies
# ---------------------------------------------------------------------------
def add_cout(tid, mois, categorie, montant, note, who):
    m = _num(montant)
    if categorie not in CAT or m is None:
        return False, "Choisissez une catégorie et un montant."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO couts_mine (id,mois,categorie,montant,note,saisi_par) VALUES (?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _txt(mois, 7), categorie, m, _txt(note, 300), _txt(who, 60)))
    return True, "Coût enregistré : %s — %s FCFA." % (CAT[categorie]["label"], _f(m, 0))


def add_vente(tid, d, onces, grammes, prix_usd_oz, taux_fcfa, acheteur, note, who):
    oz = _num(onces, 0)
    if not oz and _num(grammes, 0):
        oz = _num(grammes, 0) / GRAMMES_PAR_ONCE
    px, tx = _num(prix_usd_oz, 0), _num(taux_fcfa, 0)
    if not oz or not px or not tx:
        return False, "Indiquez les onces (ou grammes d'or fin), le prix réalisé (USD/oz) et le taux (FCFA pour 1 USD)."
    mt = oz * px * tx
    try:
        dd = datetime.strptime(_txt(d, 10), "%Y-%m-%d").date().isoformat()
    except ValueError:
        dd = date.today().isoformat()
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO ventes_or (id,date,onces,prix_usd_oz,taux_fcfa,montant,acheteur,note,saisi_par) VALUES (?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], dd, oz, px, tx, mt, _txt(acheteur, 80), _txt(note, 300), _txt(who, 60)))
    return True, "Vente enregistrée : %s oz → %s FCFA." % (_f(oz, 2), _f(mt, 0))


def delete(tid, table, rid):
    if table not in ("couts_mine", "ventes_or"):
        return
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("DELETE FROM %s WHERE id = ?" % table, (_txt(rid, 40),))


def _f(v, nd=0):
    return ("{:,.%df}" % nd).format(v).replace(",", " ").replace(".", ",")


# ---------------------------------------------------------------------------
# Synthèse du mois
# ---------------------------------------------------------------------------
def _fuel_fcfa(conn, start, end):
    """Ravitaillements du mois (fuel_logs), convertis en FCFA. Seuls les relevés
    saisis en FCFA/XOF ou en USD sont convertis ; sinon on ne devine pas."""
    from .market import get_exchange_rates
    cfa = None
    total, n, skipped = 0.0, 0, 0
    for r in conn.execute("SELECT currency_used c, original_price p, litres l, total_usd u FROM fuel_logs "
                          "WHERE date(date) >= date(?) AND date(date) <= date(?)", (start, end)).fetchall():
        cur = (r["c"] or "USD").upper()
        if cur in ("XOF", "FCFA", "CFA") and r["p"]:
            total += (r["p"] or 0) * (r["l"] or 0)
            n += 1
        elif r["u"]:
            if cfa is None:
                cfa = get_exchange_rates().get("CFA")
            total += (r["u"] or 0) * cfa
            n += 1
        else:
            skipped += 1
    return total, n, skipped


def synthese(tid, month, today=None):
    today = today or date.today()
    start, end = month_bounds(month)
    eff_end = min(end, today.isoformat()) if start <= today.isoformat() else end
    cfg = load_config(tid)
    with get_connection(tid) as conn:
        _ensure(conn)
        couts = [dict(r) for r in conn.execute("SELECT * FROM couts_mine WHERE mois = ? ORDER BY created_at DESC", (month[:7],))]
        ventes = [dict(r) for r in conn.execute("SELECT * FROM ventes_or WHERE date >= ? AND date <= ? ORDER BY date DESC", (start, end))]
        try:
            fuel_auto, fuel_n, fuel_skip = _fuel_fcfa(conn, start, end)
        except Exception:
            fuel_auto, fuel_n, fuel_skip = 0.0, 0, 0

    par_cat = {k: 0.0 for k in CAT}
    for c in couts:
        par_cat[c["categorie"]] = par_cat.get(c["categorie"], 0) + (c["montant"] or 0)
    carburant_source = "saisi"
    carb = None
    try:
        from .carburant_gestion import synthese as carb_syn
        carb = carb_syn(tid, month[:7], today=today)
        if not (carb["entrees"] or carb["sorties"]):
            carb = None
    except Exception:
        carb = None
    if not any(c["categorie"] == "carburant" for c in couts):
        if carb is not None:
            if carb["mode"] == "cuve_mine":
                par_cat["carburant"] = carb["cout_propres"] or 0
                carburant_source = "gestion_cuves"
            elif carb["mode"] == "achat_propre":
                par_cat["carburant"] = carb["montant_entrees"] or 0
                carburant_source = "achats"
            else:
                par_cat["carburant"] = 0
                carburant_source = "fourni_mine"
        elif fuel_n:
            par_cat["carburant"] = fuel_auto
            carburant_source = "ravitaillements"
    cash = sum(v for k, v in par_cat.items() if CAT[k]["type"] == "cash")
    aisc_add = sum(v for k, v in par_cat.items() if CAT[k]["type"] == "aisc")
    total = cash + aisc_add

    prod = prod_summary(tid, prod_config(tid), start, eff_end)
    flotte = (fleet_kpis(tid, start, eff_end) or {}).get("fleet", {})
    try:
        from .usine import synthese as usine_syn
        us = usine_syn(tid, start, eff_end)
    except Exception:
        us = {"tonnes": 0, "oz_coulees": 0, "nb_coulees": 0}
    oz_coul = us.get("oz_coulees") or 0

    def per(v, q):
        return round(v / q) if (q and v) else None

    res = {
        "month": month[:7], "start": start, "end": end, "mode": cfg["mode"], "mode_label": MODES.get(cfg["mode"], ""),
        "couts": couts, "ventes": ventes,
        "par_categorie": [{"key": k, "label": CAT[k]["label"], "type": CAT[k]["type"], "montant": round(par_cat[k])} for k, _l, _t in CATEGORIES],
        "carburant_source": carburant_source, "carburant_auto": round(fuel_auto), "carburant_n": fuel_n, "carburant_ignores": fuel_skip,
        "cout_cash": round(cash), "cout_total": round(total),
        "t_deplacees": prod["total"], "t_minerai": prod["minerai"], "bcm": prod["bcm"],
        "t_traitees": us.get("tonnes") or 0, "oz_coulees": oz_coul, "heures_marche": flotte.get("marche"),
        "cout_t_deplacee": per(total, prod["total"]), "cout_t_minerai": per(total, prod["minerai"]),
        "cout_t_traitee": per(total, us.get("tonnes")), "cout_bcm": per(total, prod["bcm"]),
    }
    if cfg["mode"] == "proprietaire":
        rev = sum(v["montant"] or 0 for v in ventes)
        oz_v = sum(v["onces"] or 0 for v in ventes)
        res.update({
            "revenu": round(rev), "oz_vendues": round(oz_v, 2),
            "prix_moyen_usd": round(sum((v["onces"] or 0) * (v["prix_usd_oz"] or 0) for v in ventes) / oz_v, 2) if oz_v else None,
            "cash_cost_oz": per(cash, oz_coul), "aisc_oz": per(total, oz_coul),
            "marge": round(rev - total), "marge_pct": round((rev - total) / rev * 100, 1) if rev else None,
        })
    elif cfg["mode"] == "sous_traitant":
        qty = {"tonne_minerai": prod["minerai"], "tonne_sterile": prod["sterile"], "tonne_totale": prod["total"],
               "bcm": prod["bcm"], "heure_marche": flotte.get("marche"), "forfait": 1}
        lignes, ca = [], 0.0
        for t in cfg["tarifs"]:
            q = qty.get(t["base"])
            mt = q * t["prix"] if q is not None else None
            ca += mt or 0
            lignes.append({**t, "base_label": BASES[t["base"]], "quantite": q, "montant": round(mt) if mt is not None else None})
        try:
            from .carburant_gestion import ajustement_attachement
            adj = ajustement_attachement(tid, month[:7], ca)
        except Exception:
            adj = None
        if adj:
            lignes.append({"id": "", "libelle": adj[0], "base": "carburant", "base_label": "Carburant", "client": "",
                           "prix": None, "quantite": None, "montant": adj[1], "auto": True})
            ca += adj[1]
        res.update({
            "lignes_facture": lignes, "ca": round(ca),
            "marge": round(ca - total), "marge_pct": round((ca - total) / ca * 100, 1) if ca else None,
            "prix_t_deplacee": per(ca, prod["total"]),
        })
    return res
