"""Sécurité : événements classés, taux de fréquence, permis de travail — GEMining.

Événements (classification usuelle des mines) :
  fatalite, lti (accident avec arrêt), rwi (travail restreint), mti (soins médicaux),
  fai (premiers soins), presqu_accident, degat_materiel, environnement.

Taux (par million d'heures travaillées, heures saisies par mois) :
  LTIFR = LTI (+ décès) × 1 000 000 ÷ heures travaillées
  TRIFR = (décès + LTI + RWI + MTI) × 1 000 000 ÷ heures travaillées
  Taux de gravité = jours perdus × 1 000 ÷ heures travaillées
Sans heures travaillées saisies, les taux ne sont pas calculés (rien n'est inventé).

Permis de travail : numéro, type, zone, validité ; un permis encore ouvert
après sa fin de validité est signalé.
"""
import uuid
from datetime import date, datetime, timedelta

from .db import get_connection

CLASSES = [
    ("fatalite", "Décès", True),
    ("lti", "Accident avec arrêt (LTI)", True),
    ("rwi", "Accident avec travail restreint (RWI)", True),
    ("mti", "Accident avec soins médicaux (MTI)", True),
    ("fai", "Premiers soins (FAI)", False),
    ("presqu_accident", "Presqu'accident", False),
    ("degat_materiel", "Dégât matériel", False),
    ("environnement", "Incident environnemental", False),
]
CLASS_LABELS = {k: l for k, l, _r in CLASSES}
RECORDABLE = {k for k, _l, r in CLASSES if r}

PERMIS_TYPES = ["Travail à chaud", "Espace confiné", "Travail en hauteur", "Consignation électrique",
                "Excavation / fouille", "Levage", "Tir / explosifs", "Autre"]


def _txt(v, mx=200):
    return ("" if v is None else str(v)).strip()[:mx]


def _num(v, lo=0):
    try:
        n = float(str(v).replace(",", ".").replace(" ", ""))
        return n if n >= lo else None
    except (TypeError, ValueError):
        return None


def _d(v, default=None):
    try:
        return datetime.strptime(_txt(v, 10), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return default


def _ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS evenements_securite (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, classe TEXT NOT NULL, lieu TEXT DEFAULT '',
        personne TEXT DEFAULT '', jours_perdus REAL DEFAULT 0, description TEXT DEFAULT '',
        cause TEXT DEFAULT '', action TEXT DEFAULT '', responsable TEXT DEFAULT '',
        echeance TEXT DEFAULT '', statut TEXT DEFAULT 'Ouverte', saisi_par TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS heures_travaillees (
        mois TEXT PRIMARY KEY, effectif REAL, heures REAL NOT NULL, note TEXT DEFAULT '',
        saisi_par TEXT DEFAULT '')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS permis_travail (
        id TEXT PRIMARY KEY, numero TEXT DEFAULT '', type TEXT NOT NULL, zone TEXT DEFAULT '',
        description TEXT DEFAULT '', demandeur TEXT DEFAULT '', autorise_par TEXT DEFAULT '',
        debut TEXT NOT NULL, fin TEXT NOT NULL, statut TEXT DEFAULT 'Ouvert',
        cloture_par TEXT DEFAULT '', cloture_le TEXT DEFAULT '', saisi_par TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


# ---------------------------------------------------------------------------
# Saisies
# ---------------------------------------------------------------------------
def add_evenement(tid, P, who):
    d = _d(P.get("date"))
    if not d or P.get("classe") not in CLASS_LABELS or not _txt(P.get("description")):
        return False, "Indiquez la date, la classe et la description de l'événement."
    jp = _num(P.get("jours_perdus")) or 0
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO evenements_securite (id,date,classe,lieu,personne,jours_perdus,description,cause,action,responsable,echeance,statut,saisi_par) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], d, P.get("classe"), _txt(P.get("lieu")), _txt(P.get("personne"), 80), jp,
                      _txt(P.get("description"), 1000), _txt(P.get("cause"), 500), _txt(P.get("action"), 500),
                      _txt(P.get("responsable"), 80), _d(P.get("echeance"), "") or "",
                      "Ouverte" if _txt(P.get("action")) else "Sans action", _txt(who, 60)))
    return True, "Événement enregistré : %s." % CLASS_LABELS[P.get("classe")]


def close_action(tid, rid):
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("UPDATE evenements_securite SET statut='Close' WHERE id=?", (_txt(rid, 40),))


def set_heures(tid, mois, effectif, heures, note, who):
    h = _num(heures)
    m = _txt(mois, 7)
    if not h or len(m) != 7:
        return False, "Indiquez le mois et les heures travaillées (toutes équipes, sous-traitants inclus)."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT OR REPLACE INTO heures_travaillees (mois,effectif,heures,note,saisi_par) VALUES (?,?,?,?,?)",
                     (m, _num(effectif), h, _txt(note, 200), _txt(who, 60)))
    return True, "Heures travaillées de %s enregistrées." % m


def add_permis(tid, P, who):
    deb, fin = _d(P.get("debut")), _d(P.get("fin"))
    if P.get("type") not in PERMIS_TYPES or not deb or not fin or fin < deb:
        return False, "Indiquez le type et une période de validité correcte (fin ≥ début)."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("INSERT INTO permis_travail (id,numero,type,zone,description,demandeur,autorise_par,debut,fin,saisi_par) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex[:16], _txt(P.get("numero"), 40), P.get("type"), _txt(P.get("zone")),
                      _txt(P.get("description"), 500), _txt(P.get("demandeur"), 80), _txt(P.get("autorise_par"), 80),
                      deb, fin, _txt(who, 60)))
    return True, "Permis enregistré."


def close_permis(tid, rid, who, statut="Clos"):
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("UPDATE permis_travail SET statut=?, cloture_par=?, cloture_le=? WHERE id=?",
                     ("Annulé" if statut == "Annulé" else "Clos", _txt(who, 60), date.today().isoformat(), _txt(rid, 40)))


# ---------------------------------------------------------------------------
# Indicateurs
# ---------------------------------------------------------------------------
def _rate(n, h, base=1_000_000):
    return round(n * base / h, 2) if h else None


def indicateurs(tid, today=None):
    """Mois en cours, 12 mois glissants, jours sans LTI, actions et permis."""
    today = today or date.today()
    m0 = today.strftime("%Y-%m")
    # 12 mois glissants, mois en cours inclus : du 1er du mois M-11 à aujourd'hui.
    k = today.year * 12 + (today.month - 1) - 11
    start12 = date(k // 12, k % 12 + 1, 1)
    with get_connection(tid) as conn:
        _ensure(conn)
        ev = [dict(r) for r in conn.execute("SELECT * FROM evenements_securite ORDER BY date DESC, created_at DESC")]
        hrs = {r["mois"]: dict(r) for r in conn.execute("SELECT * FROM heures_travaillees")}
        permis = [dict(r) for r in conn.execute("SELECT * FROM permis_travail ORDER BY debut DESC, created_at DESC")]

    def window(evs, months):
        h = sum(hrs[m]["heures"] for m in months if m in hrs)
        months_missing = [m for m in months if m not in hrs]
        n_lti = sum(1 for e in evs if e["classe"] in ("lti", "fatalite"))
        n_rec = sum(1 for e in evs if e["classe"] in RECORDABLE)
        jp = sum(e["jours_perdus"] or 0 for e in evs)
        return {"heures": h, "lti": n_lti, "recordables": n_rec, "jours_perdus": jp,
                "ltifr": _rate(n_lti, h), "trifr": _rate(n_rec, h), "gravite": _rate(jp, h, 1000),
                "mois_sans_heures": months_missing,
                "par_classe": [{"cle": k, "label": l, "n": sum(1 for e in evs if e["classe"] == k)} for k, l, _r in CLASSES]}

    months12 = []
    d = start12
    while d <= today:
        months12.append(d.strftime("%Y-%m"))
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    ev_m = [e for e in ev if e["date"][:7] == m0]
    ev_12 = [e for e in ev if e["date"][:7] >= months12[0]]
    last_lti = next((e["date"] for e in ev if e["classe"] in ("lti", "fatalite")), None)
    jours_sans_lti = (today - datetime.strptime(last_lti, "%Y-%m-%d").date()).days if last_lti else None
    for p in permis:
        p["expire"] = p["statut"] == "Ouvert" and p["fin"] < today.isoformat()
    for e in ev:
        e["classe_label"] = CLASS_LABELS.get(e["classe"], e["classe"])
        e["en_retard"] = e["statut"] == "Ouverte" and e["echeance"] and e["echeance"] < today.isoformat()
    return {
        "mois": window(ev_m, [m0]), "douze_mois": window(ev_12, months12), "periode12": (months12[0], m0),
        "jours_sans_lti": jours_sans_lti, "dernier_lti": last_lti,
        "actions_ouvertes": [e for e in ev if e["statut"] == "Ouverte"],
        "actions_en_retard": sum(1 for e in ev if e["en_retard"]),
        "evenements": ev[:80], "heures": sorted(hrs.values(), key=lambda r: r["mois"], reverse=True)[:24],
        "permis": permis[:80], "permis_ouverts": sum(1 for p in permis if p["statut"] == "Ouvert"),
        "permis_expires": sum(1 for p in permis if p["expire"]),
    }
