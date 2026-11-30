"""Production par voyage (mine à ciel ouvert) — GEMining.

L'enregistrement de base de la production est le VOYAGE (ou un lot de voyages
d'un même camion sur un poste) : provenance (fosse / bloc / front), matériau
(minerai / stérile), destination (ROM, stock, verse), camion, engin de
chargement, nombre de voyages et tonnage.

Règles :
  - les tonnes sont comptées sur les CAMIONS (une seule fois par voyage) ;
    l'engin de chargement est seulement renseigné, jamais additionné ;
  - tonnage, par ordre de priorité :
      1. pesée (pont bascule) saisie            -> base « pesee »
      2. voyages × facteur de charge configuré  -> base « facteur »
         (t/voyage par camion et par matériau)
      3. voyages × capacité nominale du camion  -> base « capacite » (signalé)
  - BCM = tonnes ÷ densité du matériau, uniquement si la densité est
    configurée (rien n'est inventé) ;
  - teneur (g/t) facultative : teneur moyenne pondérée et onces contenues
    calculées sur les seules tonnes de minerai dont la teneur est connue.

Données : table SQLite `voyages` du tenant (même base que les autres saisies)
et configuration JSON `production_config.json`.
"""
import uuid
from datetime import date, datetime, timedelta

from . import storage
from .db import get_connection

GRAMMES_PAR_ONCE = 31.1035

CLASSES = ("minerai", "sterile")
CLASSE_LABELS = {"minerai": "Minerai", "sterile": "Stérile"}

# Matériaux proposés par défaut (alignés sur la validation opérateur).
# Densités volontairement non renseignées : à saisir par le site.
MATERIAUX_DEFAUT = [
    {"code": "minerai_rom", "label": "Minerai (ROM)", "classe": "minerai", "densite": None},
    {"code": "minerai_ht", "label": "Minerai haute teneur", "classe": "minerai", "densite": None},
    {"code": "minerai_bt", "label": "Minerai basse teneur", "classe": "minerai", "densite": None},
    {"code": "sterile", "label": "Stérile", "classe": "sterile", "densite": None},
    {"code": "laterite", "label": "Latérite", "classe": "sterile", "densite": None},
]

# Libellés de la validation opérateur -> code matériau.
VALIDATION_MAP = {
    "Minerai (ROM)": "minerai_rom",
    "Haute teneur": "minerai_ht",
    "Basse teneur": "minerai_bt",
    "Stérile (Waste)": "sterile",
    "Latérite": "laterite",
}

POSTES = ["Jour", "Nuit"]

_CONFIG_FILE = "production_config.json"


# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------
def _num(v, default=None):
    try:
        if v is None or (isinstance(v, str) and v.strip() == ""):
            return default
        n = float(str(v).replace(",", "."))
        return n if n == n else default  # NaN
    except (TypeError, ValueError):
        return default


def _txt(v, mx=120):
    return ("" if v is None else str(v)).strip()[:mx]


def _iso(d):
    s = _txt(d, 10)
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except ValueError:
        return ""


def _ensure_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS voyages (
            id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            poste TEXT DEFAULT 'Jour',
            camion_id TEXT NOT NULL,
            chargeur_id TEXT DEFAULT '',
            provenance TEXT DEFAULT '',
            materiau TEXT NOT NULL,
            classe TEXT NOT NULL,
            destination TEXT DEFAULT '',
            nb_voyages REAL DEFAULT 1,
            tonnes_par_voyage REAL DEFAULT 0,
            tonnes REAL DEFAULT 0,
            base_tonnage TEXT DEFAULT 'facteur',
            teneur REAL,
            note TEXT DEFAULT '',
            source_ref TEXT DEFAULT '',
            saisi_par TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_voyages_date ON voyages(date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_voyages_camion ON voyages(camion_id)")


# ---------------------------------------------------------------------------
# Configuration : matériaux (classe, densité), facteurs de charge, listes
# ---------------------------------------------------------------------------
def load_config(tid):
    cfg = storage.load_tenant_json(tid, _CONFIG_FILE, None)
    if not isinstance(cfg, dict):
        cfg = {}
    mats = cfg.get("materiaux")
    if not isinstance(mats, list) or not mats:
        mats = [dict(m) for m in MATERIAUX_DEFAUT]
    clean = []
    for m in mats:
        if not isinstance(m, dict) or not _txt(m.get("code"), 40):
            continue
        d = _num(m.get("densite"))
        clean.append({
            "code": _txt(m.get("code"), 40),
            "label": _txt(m.get("label"), 60) or _txt(m.get("code"), 40),
            "classe": m.get("classe") if m.get("classe") in CLASSES else "sterile",
            "densite": d if d and d > 0 else None,
        })
    facteurs = cfg.get("facteurs") if isinstance(cfg.get("facteurs"), dict) else {}
    return {
        "materiaux": clean,
        # {camion_id: {code_materiau: t/voyage}}
        "facteurs": {str(k): {str(c): _num(v) for c, v in (f or {}).items() if _num(v)}
                     for k, f in facteurs.items() if isinstance(f, dict)},
        "provenances": [p for p in (cfg.get("provenances") or []) if _txt(p)][:200],
        "destinations": [p for p in (cfg.get("destinations") or []) if _txt(p)][:200],
        # Compter chaque chargement validé (onglet Validation) comme un voyage.
        "voyages_depuis_validation": bool(cfg.get("voyages_depuis_validation")),
    }


def save_config(tid, cfg):
    storage.save_tenant_json(tid, _CONFIG_FILE, cfg)


def materiau(cfg, code):
    for m in cfg["materiaux"]:
        if m["code"] == code:
            return m
    return None


def _remember(cfg, key, value):
    v = _txt(value)
    if v and v not in cfg[key]:
        cfg[key] = ([v] + cfg[key])[:200]
        return True
    return False


# ---------------------------------------------------------------------------
# Saisie
# ---------------------------------------------------------------------------
def tonnage(cfg, camion, code_materiau, nb_voyages, pesee=None):
    """(tonnes, t/voyage, base) — pesée > facteur de charge > capacité nominale."""
    nb = _num(nb_voyages, 0) or 0
    p = _num(pesee)
    if p is not None and p > 0:
        return round(p, 3), (round(p / nb, 3) if nb > 0 else 0), "pesee"
    cid = camion.id if camion is not None else ""
    f = (cfg["facteurs"].get(str(cid)) or {}).get(code_materiau)
    if f and f > 0:
        return round(nb * f, 3), f, "facteur"
    cap = _num(getattr(camion, "capacity", None), 0) or 0
    if cap > 0:
        return round(nb * cap, 3), cap, "capacite"
    return None, None, None


def add_voyage(tid, cfg, camion, date_iso, poste, chargeur_id, provenance, code_materiau,
               destination, nb_voyages, pesee=None, teneur=None, note="", saisi_par="",
               source_ref=""):
    """Enregistre un voyage (ou un lot). Retourne (ok, message, enregistrement)."""
    d = _iso(date_iso) or date.today().isoformat()
    if camion is None:
        return False, "Camion inconnu.", None
    mat = materiau(cfg, code_materiau)
    if not mat:
        return False, "Matériau inconnu.", None
    nb = _num(nb_voyages, 0) or 0
    if nb <= 0:
        return False, "Le nombre de voyages doit être supérieur à 0.", None
    t, tpv, base = tonnage(cfg, camion, mat["code"], nb, pesee)
    if t is None:
        return False, ("Tonnage impossible : pas de pesée, pas de facteur de charge "
                       "pour ce camion et ce matériau, et capacité du camion non renseignée."), None
    ten = _num(teneur)
    rec = {
        "id": uuid.uuid4().hex[:16], "date": d,
        "poste": poste if poste in POSTES else "Jour",
        "camion_id": camion.id, "chargeur_id": _txt(chargeur_id, 40),
        "provenance": _txt(provenance), "materiau": mat["code"], "classe": mat["classe"],
        "destination": _txt(destination), "nb_voyages": nb, "tonnes_par_voyage": tpv,
        "tonnes": t, "base_tonnage": base,
        "teneur": ten if (ten is not None and ten >= 0 and mat["classe"] == "minerai") else None,
        "note": _txt(note, 300), "source_ref": _txt(source_ref, 80), "saisi_par": _txt(saisi_par, 60),
    }
    with get_connection(tid) as conn:
        _ensure_table(conn)
        cols = list(rec.keys())
        conn.execute("INSERT INTO voyages (%s) VALUES (%s)" % (",".join(cols), ",".join("?" * len(cols))),
                     [rec[c] for c in cols])
    changed = _remember(cfg, "provenances", provenance) | _remember(cfg, "destinations", destination)
    if changed:
        save_config(tid, cfg)
    msg = "%s : %g voyage(s), %s t (%s)." % (camion.id, nb, _fmt(t), BASE_LABELS[base])
    return True, msg, rec


def delete_voyage(tid, vid):
    with get_connection(tid) as conn:
        _ensure_table(conn)
        conn.execute("DELETE FROM voyages WHERE id = ?", (_txt(vid, 40),))


BASE_LABELS = {"pesee": "pesée", "facteur": "facteur de charge", "capacite": "capacité nominale"}


def _fmt(v, nd=1):
    if v is None:
        return "—"
    s = ("{:,.%df}" % nd).format(v).replace(",", " ").replace(".", ",")
    return s


# ---------------------------------------------------------------------------
# Lecture & synthèse
# ---------------------------------------------------------------------------
def list_voyages(tid, start, end, limit=None):
    with get_connection(tid) as conn:
        _ensure_table(conn)
        sql = "SELECT * FROM voyages WHERE date >= ? AND date <= ? ORDER BY date DESC, created_at DESC"
        params = [start, end]
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def daily_tonnes(tid):
    """{date: tonnes totales (minerai + stérile)} — sert au suivi plan / réel."""
    with get_connection(tid) as conn:
        _ensure_table(conn)
        rows = conn.execute("SELECT date, SUM(tonnes) AS t FROM voyages GROUP BY date").fetchall()
        return {r["date"]: r["t"] or 0 for r in rows}


def has_voyages(tid):
    with get_connection(tid) as conn:
        _ensure_table(conn)
        return conn.execute("SELECT 1 FROM voyages LIMIT 1").fetchone() is not None


def summary(tid, cfg, start, end, engins=None):
    """Synthèse de la période [start, end] (dates AAAA-MM-JJ incluses).

    engins : None = tous les voyages ; sinon seuls les voyages dont le camion ou
    le chargeur fait partie de la liste (partage partiel avec une mine)."""
    recs = list_voyages(tid, start, end)
    if engins is not None:
        _keep = set(engins)
        recs = [r for r in recs if r.get("camion_id") in _keep or r.get("chargeur_id") in _keep]
    dens = {m["code"]: m["densite"] for m in cfg["materiaux"]}
    labels = {m["code"]: m["label"] for m in cfg["materiaux"]}

    tot = {"minerai": 0.0, "sterile": 0.0}
    voy = 0.0
    t_ten = 0.0          # tonnes de minerai avec teneur
    gram = 0.0           # grammes d'or contenus (t × g/t)
    bcm = 0.0
    t_bcm = 0.0          # tonnes converties en BCM (densité connue)
    t_capacite = 0.0     # tonnes basées sur la capacité nominale
    by_day, by_truck, by_src, by_dst, by_mat = {}, {}, {}, {}, {}

    def acc(dct, key, r):
        e = dct.setdefault(key or "—", {"cle": key or "—", "voyages": 0.0, "minerai": 0.0, "sterile": 0.0, "tonnes": 0.0})
        e["voyages"] += r["nb_voyages"] or 0
        e[r["classe"]] += r["tonnes"] or 0
        e["tonnes"] += r["tonnes"] or 0

    for r in recs:
        t = r["tonnes"] or 0
        tot[r["classe"]] = tot.get(r["classe"], 0) + t
        voy += r["nb_voyages"] or 0
        if r["classe"] == "minerai" and r["teneur"] is not None:
            t_ten += t
            gram += t * r["teneur"]
        dmat = dens.get(r["materiau"])
        if dmat:
            bcm += t / dmat
            t_bcm += t
        if r["base_tonnage"] == "capacite":
            t_capacite += t
        acc(by_day, r["date"], r)
        acc(by_truck, r["camion_id"], r)
        acc(by_src, r["provenance"], r)
        acc(by_dst, r["destination"], r)
        acc(by_mat, labels.get(r["materiau"], r["materiau"]), r)

    total = tot["minerai"] + tot["sterile"]
    for e in by_truck.values():
        e["t_par_voyage"] = round(e["tonnes"] / e["voyages"], 1) if e["voyages"] else None

    def rows(dct, key="tonnes", reverse=True):
        return sorted(dct.values(), key=lambda e: e[key], reverse=reverse)

    return {
        "start": start, "end": end, "nb_saisies": len(recs),
        "minerai": round(tot["minerai"], 1), "sterile": round(tot["sterile"], 1),
        "total": round(total, 1), "voyages": round(voy, 1),
        # Ratio de découverture = stérile ÷ minerai (None si pas de minerai).
        "ratio": round(tot["sterile"] / tot["minerai"], 2) if tot["minerai"] > 0 else None,
        "teneur": round(gram / t_ten, 2) if t_ten > 0 else None,
        "onces": round(gram / GRAMMES_PAR_ONCE, 1) if t_ten > 0 else None,
        "couverture_teneur_pct": round(t_ten / tot["minerai"] * 100) if tot["minerai"] > 0 else None,
        "bcm": round(bcm, 1) if t_bcm > 0 else None,
        "couverture_bcm_pct": round(t_bcm / total * 100) if total > 0 else None,
        "part_capacite_pct": round(t_capacite / total * 100) if total > 0 else 0,
        "par_jour": sorted(by_day.values(), key=lambda e: e["cle"]),
        "par_camion": rows(by_truck),
        "par_provenance": rows(by_src),
        "par_destination": rows(by_dst),
        "par_materiau": rows(by_mat),
    }


def period_bounds(month=None, start=None, end=None):
    """Période demandée : dates explicites, sinon le mois (AAAA-MM), sinon le mois courant."""
    s, e = _iso(start), _iso(end)
    if s and e and s <= e:
        return s, e
    m = _txt(month, 7)
    try:
        first = datetime.strptime(m + "-01", "%Y-%m-%d").date()
    except ValueError:
        first = date.today().replace(day=1)
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first.isoformat(), (nxt - timedelta(days=1)).isoformat()
