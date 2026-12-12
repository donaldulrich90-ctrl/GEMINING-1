"""Programme de poste (mine) : qui va où, avec quoi, pendant le poste.

Un programme par date et par poste (Jour / Nuit). Chaque ligne est une
affectation d'une des quatre catégories :
  - chargement : une pelle / chargeuse sur un front (gradin, pattern), minerai ou stérile ;
  - camion     : un camion affecté à une pelle, avec sa destination (concasseur, stock, verse) ;
  - tir        : un pattern à tirer pendant le poste, heure prévue, périmètre d'évacuation ;
  - auxiliaire : bull, niveleuse, arroseuse… et sa zone de travail.

Cycle : brouillon → publié → clôturé. Un programme clôturé est figé.
Les conflits internes (un engin affecté deux fois, un camion rattaché à une
pelle absente du programme, un chargement sur un pattern tiré pendant le
poste) sont signalés. La comparaison avec les positions des foreuses se fait
dans le portail, qui voit les deux applications.
"""
import uuid
from datetime import datetime

from .db import get_connection

POSTES = ("Jour", "Nuit")
CATEGORIES = [
    ("chargement", "Pelles / chargeuses par front"),
    ("camion", "Camions par pelle"),
    ("tir", "Zones de tir"),
    ("auxiliaire", "Engins auxiliaires"),
]
CAT_LABELS = dict(CATEGORIES)
MATERIAUX = ("minerai", "sterile")
STATUTS_LIGNE = ("prevu", "en_cours", "termine", "annule")
STATUT_LABELS = {"prevu": "Prévu", "en_cours": "En cours", "termine": "Terminé", "annule": "Annulé",
                 "brouillon": "Brouillon", "publie": "Publié", "cloture": "Clôturé"}


def _txt(v, mx=200):
    return ("" if v is None else str(v)).strip()[:mx]


def _d(v):
    try:
        return datetime.strptime(_txt(v, 10), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def _poste(v):
    v = _txt(v, 10).lower()
    return {"jour": "Jour", "day": "Jour", "nuit": "Nuit", "night": "Nuit"}.get(v)


def _ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS programmes_poste (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, poste TEXT NOT NULL,
        statut TEXT NOT NULL DEFAULT 'brouillon', superviseur TEXT DEFAULT '', notes TEXT DEFAULT '',
        cree_par TEXT DEFAULT '', publie_le TEXT DEFAULT '', cloture_le TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(date, poste))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS programme_poste_lignes (
        id TEXT PRIMARY KEY, programme_id TEXT NOT NULL, categorie TEXT NOT NULL,
        engin TEXT DEFAULT '', operateur TEXT DEFAULT '', emplacement TEXT DEFAULT '', pattern TEXT DEFAULT '',
        materiau TEXT DEFAULT '', destination TEXT DEFAULT '', pelle TEXT DEFAULT '',
        heure TEXT DEFAULT '', perimetre TEXT DEFAULT '', consignes TEXT DEFAULT '', hse TEXT DEFAULT '',
        statut TEXT NOT NULL DEFAULT 'prevu', ordre INTEGER DEFAULT 0,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


def _row(r):
    return dict(r) if r is not None else None


def get(tid, jour, poste):
    """Programme (avec ses lignes) pour une date et un poste, ou None."""
    jour, poste = _d(jour), _poste(poste)
    if not jour or not poste:
        return None
    with get_connection(tid) as conn:
        _ensure(conn)
        p = _row(conn.execute("SELECT * FROM programmes_poste WHERE date=? AND poste=?", (jour, poste)).fetchone())
        if not p:
            return None
        p["lignes"] = [dict(r) for r in conn.execute(
            "SELECT * FROM programme_poste_lignes WHERE programme_id=? ORDER BY "
            "CASE categorie WHEN 'chargement' THEN 1 WHEN 'camion' THEN 2 WHEN 'tir' THEN 3 ELSE 4 END, ordre, created_at",
            (p["id"],)).fetchall()]
    p["statut_label"] = STATUT_LABELS.get(p["statut"], p["statut"])
    for l in p["lignes"]:
        l["statut_label"] = STATUT_LABELS.get(l["statut"], l["statut"])
    p["conflits"] = conflits_internes(p["lignes"])
    return p


def _programme(conn, pid):
    return _row(conn.execute("SELECT * FROM programmes_poste WHERE id=?", (_txt(pid, 40),)).fetchone())


def creer(tid, jour, poste, superviseur, who, copier_depuis=None):
    """Crée le programme du poste ; peut recopier les affectations d'un autre programme."""
    jour, poste = _d(jour), _poste(poste)
    if not jour or not poste:
        return False, "Indiquez la date et le poste (Jour ou Nuit).", None
    with get_connection(tid) as conn:
        _ensure(conn)
        if conn.execute("SELECT 1 FROM programmes_poste WHERE date=? AND poste=?", (jour, poste)).fetchone():
            return False, "Un programme existe déjà pour ce poste.", None
        pid = uuid.uuid4().hex[:16]
        conn.execute("INSERT INTO programmes_poste (id,date,poste,superviseur,cree_par) VALUES (?,?,?,?,?)",
                     (pid, jour, poste, _txt(superviseur, 80), _txt(who, 60)))
        n = 0
        if copier_depuis:
            src = _programme(conn, copier_depuis)
            if src:
                for r in conn.execute("SELECT * FROM programme_poste_lignes WHERE programme_id=? AND statut<>'annule'",
                                      (src["id"],)).fetchall():
                    conn.execute(
                        "INSERT INTO programme_poste_lignes (id,programme_id,categorie,engin,operateur,emplacement,pattern,"
                        "materiau,destination,pelle,heure,perimetre,consignes,hse,ordre) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (uuid.uuid4().hex[:16], pid, r["categorie"], r["engin"], r["operateur"], r["emplacement"],
                         r["pattern"], r["materiau"], r["destination"], r["pelle"], "" if r["categorie"] == "tir" else r["heure"],
                         r["perimetre"], r["consignes"], r["hse"], r["ordre"]))
                    n += 1
    return True, ("Programme créé (%d affectation(s) reprise(s))." % n if copier_depuis else "Programme créé."), pid


def precedent(tid, jour, poste):
    """Dernier programme avant ce poste (pour le recopier)."""
    jour, poste = _d(jour), _poste(poste)
    if not jour or not poste:
        return None
    rang = 0 if poste == "Jour" else 1
    with get_connection(tid) as conn:
        _ensure(conn)
        r = conn.execute(
            "SELECT id, date, poste FROM programmes_poste WHERE date < ? OR (date = ? AND ? = 1 AND poste = 'Jour') "
            "ORDER BY date DESC, CASE poste WHEN 'Nuit' THEN 1 ELSE 0 END DESC LIMIT 1", (jour, jour, rang)).fetchone()
    return _row(r)


def _modifiable(conn, pid):
    p = _programme(conn, pid)
    if not p:
        return None, "Programme introuvable."
    if p["statut"] == "cloture":
        return None, "Programme clôturé : il ne peut plus être modifié."
    return p, None


def ajouter_ligne(tid, pid, P):
    cat = _txt(P.get("categorie"), 20)
    if cat not in CAT_LABELS:
        return False, "Catégorie inconnue."
    engin, pattern, empl = _txt(P.get("engin"), 40), _txt(P.get("pattern"), 60), _txt(P.get("emplacement"), 120)
    if cat == "tir":
        if not pattern:
            return False, "Indiquez le pattern à tirer."
    elif not engin:
        return False, "Indiquez l'engin."
    if cat == "chargement" and not (empl or pattern):
        return False, "Indiquez le front (gradin / emplacement) ou le pattern de la pelle."
    if cat == "camion" and not _txt(P.get("pelle"), 40):
        return False, "Indiquez la pelle à laquelle le camion est affecté."
    mat = _txt(P.get("materiau"), 10)
    with get_connection(tid) as conn:
        _ensure(conn)
        p, err = _modifiable(conn, pid)
        if err:
            return False, err
        ordre = conn.execute("SELECT COALESCE(MAX(ordre),0)+1 FROM programme_poste_lignes WHERE programme_id=?", (p["id"],)).fetchone()[0]
        conn.execute(
            "INSERT INTO programme_poste_lignes (id,programme_id,categorie,engin,operateur,emplacement,pattern,materiau,"
            "destination,pelle,heure,perimetre,consignes,hse,ordre) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex[:16], p["id"], cat, engin, _txt(P.get("operateur"), 80), empl, pattern,
             mat if mat in MATERIAUX else "", _txt(P.get("destination"), 80), _txt(P.get("pelle"), 40),
             _txt(P.get("heure"), 5), _txt(P.get("perimetre"), 120), _txt(P.get("consignes"), 500),
             _txt(P.get("hse"), 300), ordre))
    return True, "%s : affectation ajoutée." % CAT_LABELS[cat]


def supprimer_ligne(tid, lid):
    with get_connection(tid) as conn:
        _ensure(conn)
        r = conn.execute("SELECT programme_id FROM programme_poste_lignes WHERE id=?", (_txt(lid, 40),)).fetchone()
        if not r:
            return False, "Affectation introuvable."
        p, err = _modifiable(conn, r["programme_id"])
        if err:
            return False, err
        if p["statut"] != "brouillon":
            return False, "Programme publié : annulez l'affectation au lieu de la supprimer."
        conn.execute("DELETE FROM programme_poste_lignes WHERE id=?", (_txt(lid, 40),))
    return True, "Affectation supprimée."


def statut_ligne(tid, lid, statut):
    if statut not in STATUTS_LIGNE:
        return False, "Statut inconnu."
    with get_connection(tid) as conn:
        _ensure(conn)
        r = conn.execute("SELECT programme_id FROM programme_poste_lignes WHERE id=?", (_txt(lid, 40),)).fetchone()
        if not r:
            return False, "Affectation introuvable."
        _p, err = _modifiable(conn, r["programme_id"])
        if err:
            return False, err
        conn.execute("UPDATE programme_poste_lignes SET statut=? WHERE id=?", (statut, _txt(lid, 40)))
    return True, "Statut mis à jour : %s." % STATUT_LABELS[statut]


def changer_statut(tid, pid, action):
    """publier | cloturer | rouvrir (clôturé → publié, impossible) | supprimer (brouillon seulement)."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_connection(tid) as conn:
        _ensure(conn)
        p = _programme(conn, pid)
        if not p:
            return False, "Programme introuvable."
        if action == "publier":
            if p["statut"] != "brouillon":
                return False, "Seul un brouillon peut être publié."
            if not conn.execute("SELECT 1 FROM programme_poste_lignes WHERE programme_id=?", (p["id"],)).fetchone():
                return False, "Ajoutez au moins une affectation avant de publier."
            conn.execute("UPDATE programmes_poste SET statut='publie', publie_le=? WHERE id=?", (now, p["id"]))
            return True, "Programme publié."
        if action == "cloturer":
            if p["statut"] != "publie":
                return False, "Publiez le programme avant de le clôturer."
            conn.execute("UPDATE programmes_poste SET statut='cloture', cloture_le=? WHERE id=?", (now, p["id"]))
            return True, "Programme clôturé."
        if action == "supprimer":
            if p["statut"] != "brouillon":
                return False, "Seul un brouillon peut être supprimé."
            conn.execute("DELETE FROM programme_poste_lignes WHERE programme_id=?", (p["id"],))
            conn.execute("DELETE FROM programmes_poste WHERE id=?", (p["id"],))
            return True, "Brouillon supprimé."
    return False, "Action inconnue."


def maj_entete(tid, pid, superviseur, notes):
    with get_connection(tid) as conn:
        _ensure(conn)
        p, err = _modifiable(conn, pid)
        if err:
            return False, err
        conn.execute("UPDATE programmes_poste SET superviseur=?, notes=? WHERE id=?",
                     (_txt(superviseur, 80), _txt(notes, 1000), p["id"]))
    return True, "Programme mis à jour."


def cle_pattern(v):
    """Pattern comparable : majuscules, sans espaces."""
    return "".join(_txt(v, 60).upper().split())


def cle_emplacement(v):
    return " ".join(_txt(v, 120).lower().split())


def conflits_internes(lignes):
    """Incohérences dans le programme de la mine lui-même."""
    out = []
    actives = [l for l in lignes if l.get("statut") != "annule"]
    vus = {}
    for l in actives:
        e = _txt(l.get("engin"), 40).upper()
        if e and l["categorie"] != "tir":
            vus.setdefault(e, []).append(l)
    for e, ls in vus.items():
        if len(ls) > 1:
            out.append({"niveau": "attention", "texte": "%s est affecté %d fois dans ce poste." % (ls[0]["engin"], len(ls))})
    pelles = {_txt(l.get("engin"), 40).upper() for l in actives if l["categorie"] == "chargement"}
    for l in actives:
        if l["categorie"] == "camion" and _txt(l.get("pelle"), 40).upper() not in pelles:
            out.append({"niveau": "attention",
                        "texte": "Camion %s rattaché à %s, qui n'a pas de front dans ce programme." % (l["engin"], l["pelle"])})
    tirs = {cle_pattern(l.get("pattern")): l for l in actives if l["categorie"] == "tir" and l.get("pattern")}
    for l in actives:
        k = cle_pattern(l.get("pattern"))
        if l["categorie"] in ("chargement", "auxiliaire") and k and k in tirs:
            t = tirs[k]
            out.append({"niveau": "critique",
                        "texte": "%s travaille sur le pattern %s, prévu au tir%s." % (
                            l["engin"], l["pattern"], (" à " + t["heure"]) if t.get("heure") else "")})
    return out


def pour_service(tid, jour, poste):
    """Programme publié ou clôturé, sous forme simple pour le portail (None si absent ou brouillon)."""
    p = get(tid, jour, poste)
    if not p or p["statut"] == "brouillon":
        return None
    champs = ("categorie", "engin", "operateur", "emplacement", "pattern", "materiau", "destination", "pelle",
              "heure", "perimetre", "consignes", "hse", "statut")
    return {"statut": p["statut"], "superviseur": p["superviseur"], "notes": p["notes"], "poste": p["poste"],
            "lignes": [{k: l.get(k) or "" for k in champs} for l in p["lignes"] if l.get("statut") != "annule"],
            "conflits": p["conflits"]}
