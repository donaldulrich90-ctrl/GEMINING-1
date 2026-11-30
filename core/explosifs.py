"""Registre des explosifs et des tirs — GEMining.

Registre réglementaire du magasin : chaque mouvement est daté, signé (magasinier,
boutefeu) et référencé (bon de livraison, bon de sortie).
  Mouvements : réception, sortie (vers un tir), retour au magasin, destruction,
  ajustement d'inventaire (+ ou −).
  Stock d'un produit = réceptions − sorties + retours − destructions ± ajustements.

Tirs : date, bloc / zone, nombre de trous, mètres forés, volume abattu (BCM) ou
tonnage, charge prévue (plan de tir).
  Consommé d'un tir = sorties − retours rattachées à ce tir (produits en kg).
  Facteur de poudre = kg consommés ÷ BCM (ou ÷ t) ; écart consommé / prévu.
Alertes : stock négatif, stock sous le seuil, tir dont le consommé dépasse le prévu.
"""
import uuid
from datetime import date, datetime

from . import storage
from .db import get_connection

CONFIG_FILE = "explosifs_config.json"

PRODUITS_DEFAUT = [
    {"code": "anfo", "label": "ANFO (vrac)", "unite": "kg", "seuil": None},
    {"code": "emulsion", "label": "Émulsion (vrac)", "unite": "kg", "seuil": None},
    {"code": "cartouche", "label": "Cartouches / amorces", "unite": "kg", "seuil": None},
    {"code": "booster", "label": "Boosters", "unite": "u", "seuil": None},
    {"code": "detonateur", "label": "Détonateurs", "unite": "u", "seuil": None},
    {"code": "cordeau", "label": "Cordeau détonant", "unite": "m", "seuil": None},
]
MOUVEMENTS = {
    "reception": ("Réception", 1),
    "sortie": ("Sortie vers tir", -1),
    "retour": ("Retour au magasin", 1),
    "destruction": ("Destruction", -1),
    "ajustement": ("Ajustement d'inventaire", 1),   # quantité signée
}


def _txt(v, mx=200):
    return ("" if v is None else str(v)).strip()[:mx]


def _num(v, lo=None):
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        n = float(str(v).replace(",", ".").replace(" ", ""))
        return None if (lo is not None and n < lo) else n
    except (TypeError, ValueError):
        return None


def _d(v):
    try:
        return datetime.strptime(_txt(v, 10), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return date.today().isoformat()


def _ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS explosifs_mouvements (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, produit TEXT NOT NULL, type TEXT NOT NULL,
        quantite REAL NOT NULL, reference TEXT DEFAULT '', tir_id TEXT DEFAULT '',
        boutefeu TEXT DEFAULT '', magasinier TEXT DEFAULT '', note TEXT DEFAULT '',
        saisi_par TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS tirs (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, numero TEXT DEFAULT '', zone TEXT DEFAULT '',
        nb_trous REAL, metres_fores REAL, volume_bcm REAL, tonnes REAL,
        charge_prevue_kg REAL, boutefeu TEXT DEFAULT '', note TEXT DEFAULT '',
        saisi_par TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


# ---------------------------------------------------------------------------
# Configuration (produits & seuils)
# ---------------------------------------------------------------------------
def load_config(tid):
    c = storage.load_tenant_json(tid, CONFIG_FILE, {}) or {}
    prods = c.get("produits") if isinstance(c.get("produits"), list) and c.get("produits") else [dict(p) for p in PRODUITS_DEFAUT]
    out = []
    for p in prods:
        if isinstance(p, dict) and _txt(p.get("code"), 30):
            out.append({"code": _txt(p.get("code"), 30), "label": _txt(p.get("label"), 60) or p.get("code"),
                        "unite": p.get("unite") if p.get("unite") in ("kg", "u", "m") else "kg",
                        "seuil": _num(p.get("seuil"), 0)})
    return {"produits": out}


def save_config(tid, cfg):
    storage.save_tenant_json(tid, CONFIG_FILE, cfg)


# ---------------------------------------------------------------------------
# Saisies
# ---------------------------------------------------------------------------
def add_mouvement(tid, cfg, P, who):
    prod = next((p for p in cfg["produits"] if p["code"] == P.get("produit")), None)
    typ = P.get("type")
    q = _num(P.get("quantite"))
    if not prod or typ not in MOUVEMENTS or q is None or q == 0:
        return False, "Indiquez le produit, le type de mouvement et une quantité."
    if typ != "ajustement" and q < 0:
        return False, "La quantité doit être positive (seul l'ajustement d'inventaire peut être négatif)."
    if typ in ("sortie", "retour") and not _txt(P.get("tir_id"), 40):
        return False, "Une sortie ou un retour doit être rattaché à un tir (créez le tir d'abord)."
    if typ in ("sortie", "destruction"):
        st = {s["code"]: s["stock"] for s in stocks(tid, cfg)}
        if q > (st.get(prod["code"]) or 0) + 1e-9:
            return False, "Stock insuffisant : %s %s disponibles." % (st.get(prod["code"]) or 0, prod["unite"])
    if typ in ("reception", "sortie", "destruction") and not _txt(P.get("reference")):
        return False, "Indiquez la référence du bon (livraison, sortie ou procès-verbal de destruction)."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO explosifs_mouvements (id,date,produit,type,quantite,reference,tir_id,boutefeu,magasinier,note,saisi_par) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _d(P.get("date")), prod["code"], typ, q, _txt(P.get("reference"), 60),
                      _txt(P.get("tir_id"), 40), _txt(P.get("boutefeu"), 80), _txt(P.get("magasinier"), 80),
                      _txt(P.get("note"), 300), _txt(who, 60)))
    return True, "%s enregistré(e) : %s %s %s." % (MOUVEMENTS[typ][0], q, prod["unite"], prod["label"])


def add_tir(tid, P, who):
    if not _txt(P.get("zone")):
        return False, "Indiquez le bloc / la zone du tir."
    tid_new = uuid.uuid4().hex[:16]
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO tirs (id,date,numero,zone,nb_trous,metres_fores,volume_bcm,tonnes,charge_prevue_kg,boutefeu,note,saisi_par) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (tid_new, _d(P.get("date")), _txt(P.get("numero"), 40), _txt(P.get("zone")), _num(P.get("nb_trous"), 0),
                      _num(P.get("metres_fores"), 0), _num(P.get("volume_bcm"), 0), _num(P.get("tonnes"), 0),
                      _num(P.get("charge_prevue_kg"), 0), _txt(P.get("boutefeu"), 80), _txt(P.get("note"), 300), _txt(who, 60)))
    return True, "Tir enregistré. Rattachez-lui maintenant les sorties d'explosifs."


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def _mvts(tid):
    with get_connection(tid) as conn:
        _ensure(conn)
        return [dict(r) for r in conn.execute("SELECT * FROM explosifs_mouvements ORDER BY date, created_at")]


def stocks(tid, cfg):
    mv = _mvts(tid)
    out = []
    for p in cfg["produits"]:
        s = 0.0
        for m in mv:
            if m["produit"] == p["code"]:
                s += MOUVEMENTS.get(m["type"], ("", 0))[1] * (m["quantite"] or 0)
        out.append({**p, "stock": round(s, 2), "negatif": s < -1e-9,
                    "bas": p["seuil"] is not None and s < p["seuil"]})
    return out


def registre(tid, cfg, start, end):
    """Mouvements de la période avec solde courant par produit (ordre chronologique)."""
    labels = {p["code"]: p for p in cfg["produits"]}
    solde = {}
    rows = []
    for m in _mvts(tid):
        solde[m["produit"]] = solde.get(m["produit"], 0) + MOUVEMENTS.get(m["type"], ("", 0))[1] * (m["quantite"] or 0)
        if start <= m["date"] <= end:
            p = labels.get(m["produit"], {"label": m["produit"], "unite": ""})
            rows.append({**m, "produit_label": p["label"], "unite": p["unite"],
                         "type_label": MOUVEMENTS.get(m["type"], (m["type"], 0))[0],
                         "signe": MOUVEMENTS.get(m["type"], ("", 0))[1] * (m["quantite"] or 0),
                         "solde": round(solde[m["produit"]], 2)})
    return rows


def tirs(tid, cfg, start, end):
    unit = {p["code"]: p["unite"] for p in cfg["produits"]}
    mv = _mvts(tid)
    with get_connection(tid) as conn:
        _ensure(conn)
        rows = [dict(r) for r in conn.execute("SELECT * FROM tirs WHERE date >= ? AND date <= ? ORDER BY date DESC, created_at DESC", (start, end))]
        recent = [dict(r) for r in conn.execute("SELECT id, date, numero, zone FROM tirs ORDER BY date DESC, created_at DESC LIMIT 40")]
    tot_kg = tot_bcm = tot_kg_bcm = 0.0
    for t in rows:
        kg = det = 0.0
        for m in mv:
            if m["tir_id"] != t["id"] or m["type"] not in ("sortie", "retour"):
                continue
            q = (m["quantite"] or 0) * (1 if m["type"] == "sortie" else -1)
            if unit.get(m["produit"]) == "kg":
                kg += q
            elif m["produit"] == "detonateur":
                det += q
        t["kg"] = round(kg, 1)
        t["detonateurs"] = round(det)
        t["fp_bcm"] = round(kg / t["volume_bcm"], 3) if (t["volume_bcm"] and kg) else None
        t["fp_t"] = round(kg / t["tonnes"], 3) if (t["tonnes"] and kg) else None
        t["ecart_kg"] = round(kg - t["charge_prevue_kg"], 1) if t["charge_prevue_kg"] is not None else None
        t["depassement"] = t["ecart_kg"] is not None and t["ecart_kg"] > 0.5
        tot_kg += kg
        if t["volume_bcm"]:
            tot_bcm += t["volume_bcm"]
            tot_kg_bcm += kg
    return rows, recent, {"kg": round(tot_kg, 1), "bcm": round(tot_bcm, 1),
                          "fp_bcm": round(tot_kg_bcm / tot_bcm, 3) if tot_bcm and tot_kg_bcm else None,
                          "nb": len(rows), "depassements": sum(1 for t in rows if t["depassement"])}
