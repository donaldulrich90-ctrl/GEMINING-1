"""Pointage biométrique (empreinte digitale) par pointeuses ZKTeco — protocole ADMS / PUSH.

Principe
--------
La pointeuse (boîtier mural) lit l'empreinte et garde les gabarits chez elle :
**aucune empreinte ne quitte l'appareil ni n'est stockée sur la plateforme.**
Elle envoie seulement « numéro d'utilisateur (PIN) + date/heure + mode de
vérification » au serveur, par HTTP(S), dès qu'elle a du réseau (elle garde
ses pointages en mémoire pendant les coupures).

Protocole (« iclock ») :
  GET  /iclock/cdata?SN=…            poignée de main → options texte
  POST /iclock/cdata?SN=…&table=ATTLOG   lignes « PIN\tAAAA-MM-JJ HH:MM:SS\tstatut\tvérif\t… »
  POST /iclock/cdata?SN=…&table=OPERLOG  utilisateurs (« USER PIN=…\tName=… »), gabarits ignorés
  GET  /iclock/getrequest?SN=…       commandes en attente → « OK » (aucune)

Rattachement :
  - une pointeuse (numéro de série SN) est déclarée par UNE entreprise ;
  - les pointages d'une pointeuse non déclarée sont mis en attente (registre
    plateforme) et importés automatiquement dès qu'elle est déclarée ;
  - le PIN est rattaché à un employé (champ « pin » de l'employé, à défaut le
    nombre du matricule : MAT-1001 → 1001).

Calcul des journées : les pointages sont appariés entrée → sortie (≤ 16 h,
un poste de nuit qui passe minuit reste sur le jour de l'entrée). Les doublons
à moins de 2 min sont ignorés. Rien n'est inventé : une sortie manquante reste
« sortie manquante », sans heures comptées.
"""
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from . import storage
from .db import get_connection

STATUTS = {0: "Entrée", 1: "Sortie", 2: "Sortie pause", 3: "Retour pause", 4: "Entrée heures sup", 5: "Sortie heures sup"}
VERIFS = {0: "Code", 1: "Empreinte", 2: "Badge", 3: "Code", 4: "Badge", 15: "Visage", 25: "Paume"}
ENTREES = {0, 3, 4}
SORTIES = {1, 2, 5}
MAX_SESSION_H = 16
DOUBLON_MIN = 2
EN_LIGNE_MIN = 10          # une pointeuse vue il y a moins de 10 min est « en ligne »
MAX_ATTENTE_PAR_SN = 50000
MAX_INCONNUS = 200          # garde-fou contre un remplissage par des numéros fantaisistes

_DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_SN_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")


def valid_sn(sn):
    return bool(sn) and bool(_SN_RE.match(str(sn)))


# ---------------------------------------------------------------------------
# Registre plateforme (quelle pointeuse appartient à quelle entreprise)
# ---------------------------------------------------------------------------
def _registry_path():
    return os.path.join(storage.data_root(), "pointeuses.db")


@contextmanager
def _registry():
    conn = sqlite3.connect(_registry_path(), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS devices (
            sn TEXT PRIMARY KEY, tid TEXT NOT NULL, nom TEXT DEFAULT '',
            ajoute_le TEXT, ajoute_par TEXT DEFAULT '',
            derniere_connexion TEXT DEFAULT '', ip TEXT DEFAULT '', nb_recus INTEGER DEFAULT 0)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS inconnus (
            sn TEXT PRIMARY KEY, premier_vu TEXT, dernier_vu TEXT, ip TEXT DEFAULT '', nb_lignes INTEGER DEFAULT 0)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS attente (
            id INTEGER PRIMARY KEY AUTOINCREMENT, sn TEXT NOT NULL, ligne TEXT NOT NULL, recu_le TEXT)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_attente_sn ON attente(sn)")
        yield conn
        conn.commit()
    finally:
        conn.close()


def device_tenant(sn):
    with _registry() as c:
        r = c.execute("SELECT tid FROM devices WHERE sn=?", (sn,)).fetchone()
        return r["tid"] if r else None


def list_devices(tid):
    now = datetime.now()
    with _registry() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM devices WHERE tid=? ORDER BY nom, sn", (tid,))]
    for r in rows:
        r["en_ligne"] = False
        try:
            vu = datetime.strptime(r["derniere_connexion"], "%Y-%m-%d %H:%M:%S")
            r["en_ligne"] = (now - vu) <= timedelta(minutes=EN_LIGNE_MIN)
        except (TypeError, ValueError):
            pass
    return rows


def add_device(tid, sn, nom="", par=""):
    """Déclare une pointeuse pour l'entreprise. Renvoie (ok, message)."""
    sn = (sn or "").strip().upper()
    if not valid_sn(sn):
        return False, "Numéro de série invalide (lettres et chiffres, 4 à 40 caractères)."
    with _registry() as c:
        r = c.execute("SELECT tid FROM devices WHERE sn=?", (sn,)).fetchone()
        if r and r["tid"] != tid:
            return False, "Cette pointeuse est déjà déclarée par une autre entreprise. Contactez le support."
        if r:
            c.execute("UPDATE devices SET nom=? WHERE sn=?", (nom.strip(), sn))
            return True, "Pointeuse mise à jour."
        c.execute("INSERT INTO devices (sn, tid, nom, ajoute_le, ajoute_par) VALUES (?,?,?,?,?)",
                  (sn, tid, nom.strip(), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), par))
        lignes = [x["ligne"] for x in c.execute("SELECT ligne FROM attente WHERE sn=? ORDER BY id", (sn,))]
        c.execute("DELETE FROM attente WHERE sn=?", (sn,))
        c.execute("DELETE FROM inconnus WHERE sn=?", (sn,))
    n = ingest_attlog(tid, sn, "\n".join(lignes)) if lignes else 0
    msg = "Pointeuse déclarée."
    if n:
        msg += f" {n} pointage(s) reçu(s) avant la déclaration ont été importés."
    return True, msg


def remove_device(tid, sn):
    with _registry() as c:
        c.execute("DELETE FROM devices WHERE sn=? AND tid=?", (sn, tid))


def touch_device(sn, ip, n=0):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _registry() as c:
        c.execute("UPDATE devices SET derniere_connexion=?, ip=?, nb_recus=nb_recus+? WHERE sn=?", (now, ip or "", n, sn))


def hold_unknown(sn, ip, body=""):
    """Pointeuse non déclarée : on garde ses lignes de pointage en attente."""
    if not valid_sn(sn):
        return
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lignes = [l for l in (body or "").splitlines() if l.strip()]
    with _registry() as c:
        connu = c.execute("SELECT 1 FROM inconnus WHERE sn=?", (sn,)).fetchone()
        if not connu and c.execute("SELECT COUNT(*) AS n FROM inconnus").fetchone()["n"] >= MAX_INCONNUS:
            return
        c.execute("""INSERT INTO inconnus (sn, premier_vu, dernier_vu, ip, nb_lignes) VALUES (?,?,?,?,0)
                     ON CONFLICT(sn) DO UPDATE SET dernier_vu=excluded.dernier_vu, ip=excluded.ip""",
                  (sn, now, now, ip or ""))
        if lignes:
            deja = c.execute("SELECT COUNT(*) AS n FROM attente WHERE sn=?", (sn,)).fetchone()["n"]
            place = max(0, MAX_ATTENTE_PAR_SN - deja)
            for l in lignes[:place]:
                c.execute("INSERT INTO attente (sn, ligne, recu_le) VALUES (?,?,?)", (sn, l[:300], now))
            c.execute("UPDATE inconnus SET nb_lignes=nb_lignes+? WHERE sn=?", (min(len(lignes), place), sn))


# ---------------------------------------------------------------------------
# Données de l'entreprise
# ---------------------------------------------------------------------------
def _ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS pointages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sn TEXT NOT NULL, pin TEXT NOT NULL, horodatage TEXT NOT NULL,
        statut INTEGER, verif INTEGER, source TEXT DEFAULT 'pointeuse',
        motif TEXT DEFAULT '', saisi_par TEXT DEFAULT '', recu_le TEXT,
        UNIQUE(sn, pin, horodatage))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pointages_h ON pointages(horodatage)")
    conn.execute("""CREATE TABLE IF NOT EXISTS pointeuse_users (
        sn TEXT NOT NULL, pin TEXT NOT NULL, nom TEXT DEFAULT '', maj_le TEXT,
        PRIMARY KEY (sn, pin))""")


def _int(v, default=None):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def parse_attlog(body):
    """→ liste de (pin, horodatage, statut, verif) valides."""
    out = []
    for line in (body or "").splitlines():
        f = line.strip().split("\t")
        if len(f) < 2:
            continue
        pin, ts = f[0].strip(), f[1].strip()
        if not pin or not _DT_RE.match(ts):
            continue
        out.append((pin[:32], ts, _int(f[2] if len(f) > 2 else None, 255), _int(f[3] if len(f) > 3 else None, None)))
    return out


def ingest_attlog(tid, sn, body):
    rows = parse_attlog(body)
    if not rows:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    with get_connection(tid) as conn:
        _ensure(conn)
        for pin, ts, st, vf in rows:
            cur = conn.execute("""INSERT OR IGNORE INTO pointages (sn, pin, horodatage, statut, verif, recu_le)
                                  VALUES (?,?,?,?,?,?)""", (sn, pin, ts, st, vf, now))
            n += cur.rowcount or 0
        conn.commit()
    return n


def ingest_operlog(tid, sn, body):
    """Mémorise les noms d'utilisateurs déclarés sur la pointeuse. Les gabarits
    d'empreinte (lignes « FP … ») sont ignorés : jamais stockés."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    with get_connection(tid) as conn:
        _ensure(conn)
        for line in (body or "").splitlines():
            line = line.strip()
            if not line.startswith("USER "):
                continue
            kv = {}
            for part in line[5:].split("\t"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    kv[k.strip()] = v.strip()
            pin = kv.get("PIN", "")[:32]
            if pin:
                conn.execute("""INSERT INTO pointeuse_users (sn, pin, nom, maj_le) VALUES (?,?,?,?)
                                ON CONFLICT(sn, pin) DO UPDATE SET nom=excluded.nom, maj_le=excluded.maj_le""",
                             (sn, pin, kv.get("Name", "")[:80], now))
                n += 1
        conn.commit()
    return n


def add_manual(tid, pin, horodatage, statut, motif, par):
    """Pointage corrigé à la main (sortie oubliée…) : motif obligatoire, tracé."""
    if not motif or not motif.strip():
        return False, "Le motif est obligatoire pour un pointage manuel."
    try:
        ts = datetime.strptime(horodatage.replace("T", " ")[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
    except (TypeError, ValueError, AttributeError):
        return False, "Date/heure invalide."
    with get_connection(tid) as conn:
        _ensure(conn)
        conn.execute("""INSERT OR IGNORE INTO pointages (sn, pin, horodatage, statut, verif, source, motif, saisi_par, recu_le)
                        VALUES ('MANUEL',?,?,?,NULL,'manuel',?,?,?)""",
                     (str(pin), ts, _int(statut, 255), motif.strip()[:200], par,
                      datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
    return True, "Pointage manuel enregistré (tracé avec le motif et votre nom)."


def load_punches(tid, start, end):
    """Pointages entre start et end inclus (dates), avec la veille de marge pour les postes de nuit."""
    a = (start - timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
    b = (end + timedelta(days=1)).strftime("%Y-%m-%d 23:59:59")
    with get_connection(tid) as conn:
        _ensure(conn)
        return [dict(r) for r in conn.execute(
            "SELECT * FROM pointages WHERE horodatage BETWEEN ? AND ? ORDER BY horodatage", (a, b))]


def device_users(tid):
    with get_connection(tid) as conn:
        _ensure(conn)
        return {r["pin"]: r["nom"] for r in conn.execute("SELECT pin, nom FROM pointeuse_users")}


# ---------------------------------------------------------------------------
# Employés ↔ PIN
# ---------------------------------------------------------------------------
def default_pin(matricule):
    m = re.search(r"(\d+)$", matricule or "")
    return str(int(m.group(1))) if m else ""


def pin_map(staff):
    """{pin: employé} — pin explicite de l'employé, sinon le nombre du matricule."""
    out = {}
    for e in staff:
        p = (getattr(e, "pin", "") or "").strip() or default_pin(e.matricule)
        if p and p not in out:
            out[p] = e
    return out


# ---------------------------------------------------------------------------
# Calcul des sessions / journées
# ---------------------------------------------------------------------------
def _dt(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def sessions_for(punches):
    """punches d'UN pin triés → sessions [{debut, fin|None, heures|None, jour, ...}]."""
    clean = []
    for p in punches:
        t = _dt(p["horodatage"])
        if clean and (t - clean[-1]["_t"]) < timedelta(minutes=DOUBLON_MIN) and p.get("statut") == clean[-1].get("statut"):
            continue
        q = dict(p); q["_t"] = t
        clean.append(q)
    out, ouvert = [], None

    def fermer(deb, fin):
        s = {"debut": deb["_t"], "fin": fin["_t"] if fin else None,
             "jour": (deb or fin)["_t"].date(),
             "manuel": (deb and deb.get("source") == "manuel") or (fin and fin.get("source") == "manuel"),
             "verif": VERIFS.get(deb.get("verif")) if deb else None}
        s["heures"] = round((fin["_t"] - deb["_t"]).total_seconds() / 3600, 2) if (deb and fin) else None
        out.append(s)

    for p in clean:
        st = p.get("statut")
        if ouvert is None:
            if st in SORTIES:
                out.append({"debut": None, "fin": p["_t"], "jour": p["_t"].date(), "heures": None,
                            "manuel": p.get("source") == "manuel", "verif": VERIFS.get(p.get("verif"))})
            else:
                ouvert = p
            continue
        if (p["_t"] - ouvert["_t"]) > timedelta(hours=MAX_SESSION_H):
            fermer(ouvert, None)
            ouvert = None if st in SORTIES else p
            if st in SORTIES:
                out.append({"debut": None, "fin": p["_t"], "jour": p["_t"].date(), "heures": None,
                            "manuel": p.get("source") == "manuel", "verif": VERIFS.get(p.get("verif"))})
            continue
        if st in ENTREES and ouvert.get("statut") in ENTREES and st != 255:
            # deux entrées explicites de suite : la première n'a pas de sortie
            fermer(ouvert, None)
            ouvert = p
            continue
        fermer(ouvert, p)
        ouvert = None
    if ouvert is not None:
        fermer(ouvert, None)
    return out


def load_config(tid):
    cfg = storage.load_tenant_json(tid, "pointage_config.json", None) or {}
    cfg.setdefault("horaires", {})          # {type de poste: "HH:MM"} — vide = pas de calcul de retard
    cfg.setdefault("tolerance_min", 10)
    return cfg


def save_config(tid, cfg):
    storage.save_tenant_json(tid, "pointage_config.json", cfg)


def _retard(debut, shift, cfg):
    h = (cfg.get("horaires") or {}).get(shift or "")
    if not debut or not h:
        return None
    try:
        hh, mm = [int(x) for x in h.split(":")[:2]]
    except (ValueError, AttributeError):
        return None
    prevu = debut.replace(hour=hh, minute=mm, second=0)
    if (debut - prevu) > timedelta(hours=8):      # poste de la veille / horaire décalé : pas de verdict
        return None
    minutes = int((debut - prevu).total_seconds() // 60)
    return minutes if minutes > int(cfg.get("tolerance_min") or 0) else 0


def journee(tid, staff, jour, cfg=None, now=None):
    """Feuille de présence d'un jour : une ligne par employé actif + pointages non rattachés."""
    cfg = cfg or load_config(tid)
    now = now or datetime.now()
    punches = load_punches(tid, jour, jour)
    pins = pin_map(staff)
    by_pin = {}
    for p in punches:
        by_pin.setdefault(p["pin"], []).append(p)
    rows = []
    for e in staff:
        pin = (getattr(e, "pin", "") or "").strip() or default_pin(e.matricule)
        sess = [s for s in sessions_for(by_pin.get(pin, [])) if s["jour"] == jour]
        debut = min((s["debut"] for s in sess if s["debut"]), default=None)
        fins = [s["fin"] for s in sess if s["fin"]]
        fin = max(fins) if fins else None
        heures = round(sum(s["heures"] for s in sess if s["heures"] is not None), 2) if any(s["heures"] is not None for s in sess) else None
        incomplet = any(s["heures"] is None for s in sess)
        if not sess:
            statut = "Absent" if jour < now.date() else "Pas encore pointé"
        elif incomplet and jour == now.date() and sess[-1]["fin"] is None:
            statut = "Présent"
        elif incomplet:
            statut = "Pointage incomplet"
        else:
            statut = "Complet"
        rows.append({"emp": e, "pin": pin, "debut": debut, "fin": fin, "heures": heures, "statut": statut,
                     "retard": _retard(debut, e.shift_type, cfg), "manuel": any(s["manuel"] for s in sess),
                     "verif": next((s["verif"] for s in sess if s.get("verif")), None), "n": len(sess)})
    users = device_users(tid)
    inconnus = []
    for pin, lst in by_pin.items():
        if pin in pins:
            continue
        jours = [p for p in lst if p["horodatage"][:10] == jour.strftime("%Y-%m-%d")]
        if jours:
            inconnus.append({"pin": pin, "nom": users.get(pin, ""), "n": len(jours),
                             "premier": jours[0]["horodatage"][11:16], "dernier": jours[-1]["horodatage"][11:16]})
    return rows, sorted(inconnus, key=lambda x: x["pin"])


def week_start(d):
    """Semaine minière : dimanche → samedi (comme les rapports hebdomadaires)."""
    return d - timedelta(days=(d.weekday() + 1) % 7)


def recap(tid, staff, start, end, heures_semaine=40):
    """Heures par employé sur la période + heures au-delà de 40 h par semaine (indicatif)."""
    punches = load_punches(tid, start, end)
    by_pin = {}
    for p in punches:
        by_pin.setdefault(p["pin"], []).append(p)
    out = []
    for e in staff:
        pin = (getattr(e, "pin", "") or "").strip() or default_pin(e.matricule)
        sess = [s for s in sessions_for(by_pin.get(pin, [])) if start <= s["jour"] <= end]
        jours = sorted({s["jour"] for s in sess})
        total = round(sum(s["heures"] or 0 for s in sess), 2)
        incomplets = sum(1 for s in sess if s["heures"] is None)
        sem = {}
        for s in sess:
            if s["heures"]:
                k = week_start(s["jour"])
                sem[k] = sem.get(k, 0) + s["heures"]
        sup = round(sum(max(0, h - heures_semaine) for h in sem.values()), 2)
        out.append({"emp": e, "pin": pin, "jours": len(jours), "heures": total, "incomplets": incomplets, "au_dela": sup})
    return out
