"""Gestion du carburant — trois modes selon l'entreprise (FCFA, litres).

1. GRANDE MINE — « cuve_mine »
   Le gasoil est livré par des pétroliers (TotalEnergies, Vivo Energy/Shell, …)
   dans les cuves du site, puis distribué aux engins (et aux sous-traitants).
   - Volume à 15 °C : V15 = V × [1 − β × (T − 15)]  (β : coefficient de dilatation
     du gasoil, paramétrable ; on facture et on compte en volume corrigé)
   - Écart de livraison = (volume mesuré − volume du BL) ÷ volume du BL
   - Réconciliation de cuve :
       stock théorique = jauge d'ouverture + entrées − sorties
       écart = jauge de clôture − stock théorique ; % de l'écart sur les sorties
   - Coût des sorties au coût moyen pondéré (CMUP) du stock
   - Carburant distribué aux sous-traitants : litres et valeur à refacturer

2. SOUS-TRAITANT, CARBURANT FOURNI PAR LA MINE — « fourni_par_mine »
   La mine donne le gasoil ; le contrat fixe une NORME (L/h de marche ou L/t déplacée).
   - Allocation = norme × activité réelle du mois (heures H-mètre ou tonnes)
   - Surconsommation = max(0, litres reçus − allocation)
   - Retenue = surconsommation × prix de refacturation → déduite de l'attachement

3. SOUS-TRAITANT, ACHAT PROPRE — « achat_propre »
   Le sous-traitant achète son gasoil ; ses tarifs incluent le carburant avec une
   clause d'indexation (« rise and fall ») :
   - Prix moyen du mois = Σ montants ÷ Σ litres achetés
   - Ajustement = attachement × part carburant × (prix du mois − prix de base) ÷ prix de base
     (positif : à facturer en plus ; négatif : à déduire)

Commun : consommation par engin (L/h de marche, L/t transportée), comparaison à
une référence L/h par engin, coût du carburant par tonne. Rien n'est inventé :
sans jauge, pas de réconciliation ; sans heures, pas de L/h.
"""
import uuid
from datetime import date, datetime

from . import storage
from .db import get_connection
from .kpi import month_bounds

CONFIG_FILE = "carburant_config.json"
MODES = {
    "cuve_mine": "Grande mine — livraisons pétroliers, cuves du site",
    "fourni_par_mine": "Sous-traitant — carburant fourni par la mine (norme contractuelle)",
    "achat_propre": "Sous-traitant — achat propre (clause d'indexation)",
}
FOURNISSEURS_DEFAUT = ["TotalEnergies", "Vivo Energy (Shell)"]
NORMES = {"l_par_h": "L par heure de marche", "l_par_t": "L par tonne déplacée"}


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


def _d(v):
    try:
        return datetime.strptime(_txt(v, 10), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return date.today().isoformat()


def _ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS carb_entrees (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, type TEXT NOT NULL, fournisseur TEXT DEFAULT '',
        cuve TEXT DEFAULT '', bl TEXT DEFAULT '', volume_bl REAL, temperature REAL,
        volume_mesure REAL, volume_retenu REAL NOT NULL, prix_l REAL, montant REAL,
        note TEXT DEFAULT '', saisi_par TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS carb_sorties (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, cuve TEXT DEFAULT '', engin TEXT NOT NULL,
        litres REAL NOT NULL, horametre REAL, destinataire TEXT DEFAULT '',
        note TEXT DEFAULT '', saisi_par TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS carb_jaugeages (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, cuve TEXT NOT NULL, volume REAL NOT NULL,
        note TEXT DEFAULT '', saisi_par TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def load_config(tid):
    c = storage.load_tenant_json(tid, CONFIG_FILE, {}) or {}
    mode = c.get("mode") if c.get("mode") in MODES else ""
    if not mode:
        mode = "fourni_par_mine" if storage.tenant_profil(tid) == "sous_traitant" else "cuve_mine"
    cuves = [{"nom": _txt(x.get("nom"), 40), "capacite": _num(x.get("capacite"), 0)}
             for x in (c.get("cuves") or []) if isinstance(x, dict) and _txt(x.get("nom"))]
    refs = {str(k): _num(v, 0) for k, v in (c.get("ref_lh") or {}).items() if _num(v, 0)}
    return {
        "mode": mode,
        "fournisseurs": [f for f in (c.get("fournisseurs") or FOURNISSEURS_DEFAUT) if _txt(f)][:30],
        "cuves": cuves,
        "beta": _num(c.get("beta"), 0),                      # coefficient de dilatation (par °C)
        "tol_livraison_pct": _num(c.get("tol_livraison_pct"), 0),
        "tol_stock_pct": _num(c.get("tol_stock_pct"), 0),
        "ref_lh": refs,                                      # {engin: L/h de référence}
        "norme_type": c.get("norme_type") if c.get("norme_type") in NORMES else "l_par_h",
        "norme_valeur": _num(c.get("norme_valeur"), 0),
        "prix_refacturation": _num(c.get("prix_refacturation"), 0),
        "prix_base": _num(c.get("prix_base"), 0),
        "part_carburant_pct": _num(c.get("part_carburant_pct"), 0),
    }


def save_config(tid, cfg):
    storage.save_tenant_json(tid, CONFIG_FILE, cfg)


# ---------------------------------------------------------------------------
# Saisies
# ---------------------------------------------------------------------------
def volume_15(v, temperature, beta):
    """Volume ramené à 15 °C (None si la température ou β manque)."""
    if v is None or temperature is None or not beta:
        return None
    return v * (1 - beta * (temperature - 15))


def add_entree(tid, cfg, P, who):
    """Livraison pétrolier (cuve_mine), réception de la mine (fourni_par_mine) ou achat (achat_propre)."""
    typ = {"cuve_mine": "livraison", "fourni_par_mine": "reception_mine", "achat_propre": "achat"}[cfg["mode"]]
    v_bl, v_mes, t = _num(P.get("volume_bl"), 0), _num(P.get("volume_mesure"), 0), _num(P.get("temperature"))
    base = v_mes if v_mes else v_bl
    if not base:
        return False, "Indiquez le volume (du bon de livraison et/ou mesuré)."
    if typ == "livraison" and not _txt(P.get("bl")):
        return False, "Indiquez le numéro du bon de livraison."
    if typ == "livraison" and cfg["cuves"] and _txt(P.get("cuve")) not in [c["nom"] for c in cfg["cuves"]]:
        return False, "Choisissez la cuve de réception."
    v15 = volume_15(base, t, cfg["beta"]) if typ == "livraison" else None
    retenu = v15 if v15 else base
    prix = _num(P.get("prix_l"), 0)
    if typ in ("livraison", "achat") and not prix:
        return False, "Indiquez le prix unitaire (FCFA/L) de la facture."
    montant = retenu * prix if prix else None
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO carb_entrees (id,date,type,fournisseur,cuve,bl,volume_bl,temperature,volume_mesure,volume_retenu,prix_l,montant,note,saisi_par) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _d(P.get("date")), typ, _txt(P.get("fournisseur"), 60), _txt(P.get("cuve"), 40),
                      _txt(P.get("bl"), 40), v_bl, t, v_mes, retenu, prix, montant, _txt(P.get("note"), 300), _txt(who, 60)))
    msg = "%s : %s L" % ({"livraison": "Livraison enregistrée", "reception_mine": "Réception enregistrée", "achat": "Achat enregistré"}[typ], _f(retenu))
    if v15:
        msg += " (à 15 °C)"
    return True, msg + "."


def add_sortie(tid, cfg, P, who, machine_ids):
    l = _num(P.get("litres"), 0)
    eng = _txt(P.get("engin"), 60)
    if not l or not eng:
        return False, "Indiquez l'engin et les litres distribués."
    dest = _txt(P.get("destinataire"), 80)
    if not dest and eng not in machine_ids:
        return False, "Engin inconnu : choisissez un engin de la flotte, ou indiquez le sous-traitant destinataire."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO carb_sorties (id,date,cuve,engin,litres,horametre,destinataire,note,saisi_par) VALUES (?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _d(P.get("date")), _txt(P.get("cuve"), 40), eng, l, _num(P.get("horametre"), 0),
                      dest, _txt(P.get("note"), 300), _txt(who, 60)))
    return True, "Distribution enregistrée : %s L → %s%s." % (_f(l), eng, (" (" + dest + ")") if dest else "")


def add_jaugeage(tid, P, who):
    v, c = _num(P.get("volume"), 0), _txt(P.get("cuve"), 40)
    if v is None or not c:
        return False, "Indiquez la cuve et le volume jaugé."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO carb_jaugeages (id,date,cuve,volume,note,saisi_par) VALUES (?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _d(P.get("date")), c, v, _txt(P.get("note"), 300), _txt(who, 60)))
    return True, "Jaugeage enregistré : %s — %s L." % (c, _f(v))


def delete(tid, table, rid):
    if table in ("carb_entrees", "carb_sorties", "carb_jaugeages"):
        with get_connection(tid) as conn:
            _ensure(conn)
            conn.execute("DELETE FROM %s WHERE id = ?" % table, (_txt(rid, 40),))


def _f(v, nd=0):
    return ("{:,.%df}" % nd).format(v).replace(",", " ").replace(".", ",")


# ---------------------------------------------------------------------------
# Synthèse du mois
# ---------------------------------------------------------------------------
def synthese(tid, month, today=None):
    today = today or date.today()
    cfg = load_config(tid)
    start, end = month_bounds(month)
    eff = min(end, today.isoformat()) if start <= today.isoformat() else end
    with get_connection(tid) as conn:
        _ensure(conn)
        ent_all = [dict(r) for r in conn.execute("SELECT * FROM carb_entrees WHERE date <= ? ORDER BY date, created_at", (end,))]
        sor_all = [dict(r) for r in conn.execute("SELECT * FROM carb_sorties WHERE date <= ? ORDER BY date, created_at", (end,))]
        jau = [dict(r) for r in conn.execute("SELECT * FROM carb_jaugeages WHERE date <= ? ORDER BY date, created_at", (end,))]
        hours = {r["machine_id"]: r["h"] or 0 for r in conn.execute(
            "SELECT machine_id, SUM(hours_worked) h FROM manual_entries WHERE entry_date >= ? AND entry_date <= ? GROUP BY machine_id", (start, eff))}
        try:
            tonnes = {r["camion_id"]: r["t"] or 0 for r in conn.execute(
                "SELECT camion_id, SUM(tonnes) t FROM voyages WHERE date >= ? AND date <= ? GROUP BY camion_id", (start, eff))}
            t_tot = sum(tonnes.values())
        except Exception:
            tonnes, t_tot = {}, 0.0
    ent = [e for e in ent_all if e["date"] >= start]
    sor = [s for s in sor_all if s["date"] >= start]

    # CMUP chronologique (stock global, toutes cuves)
    vol = val = 0.0
    cout_sorties = {"propre": 0.0, "st": 0.0}
    mv = [(e["date"], 0, "e", e) for e in ent_all] + [(s["date"], 1, "s", s) for s in sor_all]
    mv.sort(key=lambda x: (x[0], x[1]))
    for d, _o, k, r in mv:
        if k == "e":
            vol += r["volume_retenu"] or 0
            val += r["montant"] or 0
        else:
            cmup = val / vol if vol > 0 else None
            l = r["litres"] or 0
            if cmup is not None:
                val -= l * cmup
            vol -= l
            if d >= start and cmup is not None:
                cout_sorties["st" if r["destinataire"] else "propre"] += l * cmup
    cmup_fin = val / vol if vol > 0 else None

    l_entrees = sum(e["volume_retenu"] or 0 for e in ent)
    montant_entrees = sum(e["montant"] or 0 for e in ent)
    l_sorties = sum(s["litres"] or 0 for s in sor)
    l_propres = sum(s["litres"] or 0 for s in sor if not s["destinataire"])

    # Écarts de livraison (BL vs mesuré)
    tol_l = cfg["tol_livraison_pct"]
    for e in ent:
        e["ecart_pct"] = round((e["volume_mesure"] - e["volume_bl"]) / e["volume_bl"] * 100, 2) if (e["volume_bl"] and e["volume_mesure"]) else None
        e["alerte"] = e["ecart_pct"] is not None and tol_l is not None and abs(e["ecart_pct"]) > tol_l

    # Réconciliation par cuve (jauge d'ouverture ≤ début, jauge de clôture = dernière du mois)
    recon = []
    tol_s = cfg["tol_stock_pct"]
    for c in sorted({j["cuve"] for j in jau} | {x["nom"] for x in cfg["cuves"]}):
        jc = [j for j in jau if j["cuve"] == c]
        ouv = [j for j in jc if j["date"] < start]
        ferm = [j for j in jc if start <= j["date"] <= end]
        if not ouv and ferm:
            ouv, ferm = [ferm[0]], ferm[1:]
        if not ouv or not ferm:
            recon.append({"cuve": c, "ok": False, "motif": "jaugeage d'ouverture et de clôture nécessaires"})
            continue
        j0, j1 = ouv[-1], ferm[-1]
        # Convention : jaugeage en début de journée, avant toute livraison ou distribution du jour.
        e_l = sum(e["volume_retenu"] or 0 for e in ent_all if e["cuve"] == c and j0["date"] <= e["date"] < j1["date"])
        s_l = sum(s["litres"] or 0 for s in sor_all if s["cuve"] == c and j0["date"] <= s["date"] < j1["date"])
        theo = j0["volume"] + e_l - s_l
        ecart = j1["volume"] - theo
        pct = round(ecart / s_l * 100, 2) if s_l else None
        recon.append({"cuve": c, "ok": True, "du": j0["date"], "au": j1["date"], "ouverture": j0["volume"],
                      "entrees": round(e_l), "sorties": round(s_l), "theorique": round(theo), "jauge": j1["volume"],
                      "ecart": round(ecart), "ecart_pct": pct,
                      "alerte": pct is not None and tol_s is not None and abs(pct) > tol_s})

    # Consommation par engin
    par_engin = {}
    for s in sor:
        if s["destinataire"]:
            continue
        par_engin[s["engin"]] = par_engin.get(s["engin"], 0) + (s["litres"] or 0)
    engins = []
    for e_id, l in sorted(par_engin.items(), key=lambda x: -x[1]):
        h = hours.get(e_id) or 0
        lh = round(l / h, 1) if h else None
        ref = cfg["ref_lh"].get(e_id)
        engins.append({"engin": e_id, "litres": round(l), "heures": round(h, 1), "lh": lh,
                       "lt": round(l / tonnes[e_id], 3) if tonnes.get(e_id) else None,
                       "ref": ref, "ecart_ref_pct": round((lh - ref) / ref * 100, 1) if (lh and ref) else None})

    # Distributions aux sous-traitants (grande mine)
    st = {}
    cmup_moy = (cout_sorties["st"] / sum(s["litres"] for s in sor if s["destinataire"])) if any(s["destinataire"] for s in sor) and cout_sorties["st"] else None
    for s in sor:
        if s["destinataire"]:
            st[s["destinataire"]] = st.get(s["destinataire"], 0) + (s["litres"] or 0)
    sous_traitants = [{"nom": k, "litres": round(v), "valeur": round(v * cmup_moy) if cmup_moy else None} for k, v in sorted(st.items())]

    res = {
        "month": month[:7], "start": start, "end": end, "mode": cfg["mode"], "mode_label": MODES[cfg["mode"]], "cfg": cfg,
        "entrees": ent, "sorties": sor, "jaugeages": [j for j in jau if j["date"] >= start],
        "l_entrees": round(l_entrees), "montant_entrees": round(montant_entrees),
        "prix_moyen": round(montant_entrees / l_entrees, 1) if (l_entrees and montant_entrees) else None,
        "l_sorties": round(l_sorties), "l_propres": round(l_propres),
        "cout_propres": round(cout_sorties["propre"]) if cout_sorties["propre"] else None,
        "cmup": round(cmup_fin, 1) if cmup_fin else None,
        "stock_theorique": round(vol), "recon": recon, "engins": engins, "sous_traitants": sous_traitants,
        "lh_flotte": round(l_propres / sum(hours.get(e, 0) for e in par_engin), 1) if sum(hours.get(e, 0) for e in par_engin) else None,
        "l_par_t": round(l_propres / t_tot, 3) if (t_tot and l_propres) else None,
        "nb_alertes_livraison": sum(1 for e in ent if e["alerte"]),
    }
    res["cout_par_t"] = round(res["cout_propres"] / t_tot) if (res["cout_propres"] and t_tot) else None

    if cfg["mode"] == "fourni_par_mine":
        activite = sum(hours.values()) if cfg["norme_type"] == "l_par_h" else t_tot
        recu = l_entrees
        alloc = cfg["norme_valeur"] * activite if (cfg["norme_valeur"] and activite) else None
        surc = max(0.0, recu - alloc) if alloc is not None else None
        res.update({"activite": round(activite, 1), "allocation": round(alloc) if alloc is not None else None,
                    "recu": round(recu), "surconsommation": round(surc) if surc is not None else None,
                    "retenue": round(surc * cfg["prix_refacturation"]) if (surc and cfg["prix_refacturation"]) else (0 if surc == 0 else None)})
    elif cfg["mode"] == "achat_propre":
        pm = res["prix_moyen"]
        pb, part = cfg["prix_base"], cfg["part_carburant_pct"]
        res.update({"variation_pct": round((pm - pb) / pb * 100, 2) if (pm and pb) else None})
    return res


def ajustement_attachement(tid, month, ca):
    """Ligne carburant à ajouter à l'attachement d'un sous-traitant : (libellé, montant) ou None.
    fourni_par_mine : − retenue de surconsommation ; achat_propre : ajustement d'indexation."""
    try:
        s = synthese(tid, month)
    except Exception:
        return None
    cfg = s["cfg"]
    if cfg["mode"] == "fourni_par_mine" and s.get("retenue"):
        return ("Retenue surconsommation carburant (%s L × %s FCFA)" % (_f(s["surconsommation"]), _f(cfg["prix_refacturation"])), -s["retenue"])
    if cfg["mode"] == "achat_propre" and s.get("prix_moyen") and cfg["prix_base"] and cfg["part_carburant_pct"] and ca:
        adj = ca * cfg["part_carburant_pct"] / 100 * (s["prix_moyen"] - cfg["prix_base"]) / cfg["prix_base"]
        return ("Ajustement carburant (prix %s vs base %s FCFA/L, part %s %%)" % (_f(s["prix_moyen"], 1), _f(cfg["prix_base"]), _f(cfg["part_carburant_pct"], 1)), round(adj))
    return None
