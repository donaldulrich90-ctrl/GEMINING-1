"""Prestart (fiches pré-démarrage des engins : LV, engins lourds, foreuses) dans le volet SST.

Le Prestart est une application de GOOD ENGINEERS vendue sur abonnement ; le portail y relie
l'entreprise par son identifiant de tenant GEMining. Ce module lit le résumé (fiches du jour,
défauts à traiter, fiches récentes avec leur lien d'impression au format papier) avec la clé de
service SERVICE_API_KEY, qui reste sur le serveur.

Sans abonnement, ou si le Prestart ne répond pas : actif = False, et les fiches papier vierges
restent proposées (mode manuel). Les contrôles conducteurs saisis à la main ne changent pas.
"""
import os
import time

PRESTART_BASE_URL = os.environ.get("PRESTART_BASE_URL", "https://prestart.faeststore.com").rstrip("/")
PORTAIL_BASE_URL = os.environ.get("PORTAIL_BASE_URL", "https://geportail.faeststore.com").rstrip("/")
TYPES = (("lv", "Véhicule léger (LV)"), ("engin", "Engin lourd"), ("foreuse", "Foreuse"))
NOMS_TYPES = dict(TYPES)
STATUTS = {"APTE": "Apte", "RESERVE": "Sous réserve", "INAPTE": "Inapte"}
DUREE_CACHE = 60  # secondes : la page SST ne rappelle pas le Prestart à chaque affichage
_cache = {}


def _lien(url):
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else ""


def _vierges(liens=None):
    liens = liens if isinstance(liens, dict) else {}
    return [{"type": t, "nom": nom, "url": _lien(liens.get(t)) or f"{PRESTART_BASE_URL}/imprimer?vierge={t}"}
            for t, nom in TYPES]


def _jour(iso):
    iso = str(iso or "")
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if len(iso) >= 10 and iso[4] == "-" else iso


def _ligne(f):
    return {
        "date": _jour(f.get("date")), "shift": f.get("shift") or "", "type": NOMS_TYPES.get(f.get("type"), f.get("type") or ""),
        "equipement": f.get("equipement") or "", "operateur": f.get("operateur") or "", "site": f.get("site_nom") or "",
        "statut": f.get("statut") or "", "statut_nom": STATUTS.get(f.get("statut"), f.get("statut") or ""),
        "defauts": [("★ " if p.get("critique") else "") + str(p.get("titre") or "") + (f" : {p.get('defaut')}" if p.get("defaut") else "")
                    for p in (f.get("points_nc") or [])],
        "traite_par": f.get("traite_par") or "", "impression": _lien(f.get("impression")),
    }


def resume(tid, jours=7, get=None):
    """Résumé Prestart d'un tenant pour la page SST (toujours un dict, jamais d'exception)."""
    base = {"actif": False, "erreur": None, "vierges": _vierges(), "portail": f"{PORTAIL_BASE_URL}/go/prestart/"}
    cle = os.environ.get("SERVICE_API_KEY", "")
    if not cle or not tid or tid == "default":
        return base
    memo = _cache.get(tid)
    if memo and memo[0] > time.time():
        return memo[1]
    try:
        if get is None:
            import requests
            get = requests.get
        r = get(f"{PRESTART_BASE_URL}/api/service/hse", params={"mine": tid, "jours": jours},
                headers={"X-Service-Key": cle}, timeout=4)
        try:
            j = r.json()
        except ValueError:
            j = {}
        if r.status_code == 404:
            out = {**base, "vierges": _vierges(j.get("vierges"))}
        elif r.status_code != 200:
            out = {**base, "erreur": j.get("erreur") or f"erreur {r.status_code}"}
        else:
            compte = j.get("compte") or {}
            ab = j.get("abonnement") or {}
            out = {**base, "actif": True, "jour": _jour(j.get("jour")), "total": j.get("total") or 0,
                   "aptes": compte.get("APTE", 0), "reserves": compte.get("RESERVE", 0), "inaptes": compte.get("INAPTE", 0),
                   "abonnement": ab.get("etat") or "actif", "jours_restants": ab.get("jours_restants"),
                   "ouverts": [_ligne(f) for f in (j.get("ouverts") or [])],
                   "recentes": [_ligne(f) for f in (j.get("recentes") or [])],
                   "vierges": _vierges(j.get("vierges"))}
    except Exception:  # noqa: BLE001 — réseau, délai dépassé : la page SST s'affiche quand même
        out = {**base, "erreur": "Prestart injoignable"}
    _cache[tid] = (time.time() + DUREE_CACHE, out)
    return out


# ---------------------------------------------------------------------------
# Maintenance : les défauts signalés par les opérateurs arrivent comme anomalies à confirmer.
#  - prise en charge : intervenant, engin de la flotte (correspondance exacte de l'identifiant),
#    date prévue ; la panne n'est déclarée que si l'atelier la confirme (l'engin est arrêté) ;
#  - réparation : engin remis en service s'il avait été mis en panne pour ce défaut, sinon
#    intervention ajoutée à l'historique ; défaut clôturé dans le Prestart (chef, volet SST).
# ---------------------------------------------------------------------------
import re as _re
from datetime import date as _date, datetime as _datetime

FICHE_ID = _re.compile(r"^[A-Za-z0-9-]{8,64}$")
DATE_ISO = _re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Refus(Exception):
    """Action refusée : le message est montré tel quel sur la page."""


def _appel(chemin, params=None, corps=None, http=None, delai=4):
    cle = os.environ.get("SERVICE_API_KEY", "")
    if http is None:
        import requests
        http = requests
    url = f"{PRESTART_BASE_URL}{chemin}"
    entetes = {"X-Service-Key": cle}
    r = http.get(url, params=params, headers=entetes, timeout=delai) if corps is None \
        else http.post(url, json=corps, headers=entetes, timeout=delai)
    try:
        j = r.json()
    except ValueError:
        j = {}
    return r.status_code, (j if isinstance(j, dict) else {})


def _moment(iso):
    try:
        return _datetime.fromisoformat(str(iso).replace("Z", "+00:00")).strftime("%d/%m/%Y à %H:%M")
    except (TypeError, ValueError):
        return ""


def _table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS prestart_maintenance (
        fiche_id TEXT PRIMARY KEY,
        machine_id TEXT,
        panne INTEGER DEFAULT 0,
        date_prevue TEXT,
        pris_par TEXT DEFAULT '',
        pris_le TEXT,
        repare_le TEXT)""")


def _liens(tid):
    from core.db import get_connection
    with get_connection(tid) as conn:
        _table(conn)
        rows = conn.execute("SELECT * FROM prestart_maintenance WHERE repare_le IS NULL").fetchall()
    return {r["fiche_id"]: dict(r) for r in rows}


def _noter(tid, fiche_id, **champs):
    from core.db import get_connection
    with get_connection(tid) as conn:
        _table(conn)
        conn.execute("INSERT OR IGNORE INTO prestart_maintenance (fiche_id) VALUES (?)", (fiche_id,))
        noms = sorted(champs)
        conn.execute("UPDATE prestart_maintenance SET " + ", ".join(f"{n} = ?" for n in noms) + " WHERE fiche_id = ?",
                     [champs[n] for n in noms] + [fiche_id])


def _anomalie(f):
    engin = f.get("engin") or {}
    points = [{"titre": str(p.get("titre") or ""), "defaut": str(p.get("defaut") or ""), "critique": bool(p.get("critique"))}
              for p in (f.get("points_nc") or [])]
    return {
        "id": f.get("id"), "type": NOMS_TYPES.get(f.get("type"), f.get("type") or ""),
        "equipement": f.get("equipement") or "", "numero": engin.get("numero") or f.get("equipement") or "",
        "modele": engin.get("modele") or "", "site": f.get("site_nom") or "",
        "inapte": f.get("statut") == "INAPTE", "points": points,
        "resume": " ; ".join(p["titre"] + (f" : {p['defaut']}" if p["defaut"] else "") for p in points) or "défaut signalé",
        "date": _jour(f.get("date")), "shift": f.get("shift") or "", "operateur": f.get("operateur") or "",
        "pec_par": f.get("pec_par") or "", "pec_le": _moment(f.get("pec_le")) if f.get("pec_le") else "",
        "pec_note": f.get("pec_note") or "", "impression": _lien(f.get("impression")),
    }


def anomalies(tid, http=None):
    """Défauts à traiter du tenant pour la page Maintenance (toujours un dict, jamais d'exception)."""
    out = {"actif": False, "erreur": None, "ouverts": [], "a_confirmer": 0, "inaptes": 0}
    if not os.environ.get("SERVICE_API_KEY") or not tid or tid == "default":
        return out
    try:
        code, j = _appel("/api/service/defauts", params={"mine": tid}, http=http)
    except Exception:  # noqa: BLE001 — réseau, délai dépassé : la page s'affiche quand même
        return {**out, "erreur": "Prestart injoignable"}
    if code == 404:
        return out
    if code != 200:
        return {**out, "erreur": j.get("erreur") or f"erreur {code}"}
    liens = _liens(tid)
    ouverts = []
    for f in j.get("ouverts") or []:
        if FICHE_ID.match(str(f.get("id") or "")):
            a = _anomalie(f)
            a["lien"] = liens.get(a["id"])
            ouverts.append(a)
    return {**out, "actif": True, "ouverts": ouverts,
            "a_confirmer": sum(1 for a in ouverts if not a["pec_par"]),
            "inaptes": sum(1 for a in ouverts if a["inapte"] and not a["pec_par"])}


def _ouverte(tid, fiche_id, http):
    r = anomalies(tid, http=http)
    if not r["actif"]:
        raise Refus(r["erreur"] or "Le Prestart n'est pas activé pour votre entreprise.")
    a = next((o for o in r["ouverts"] if o["id"] == fiche_id), None)
    if not a:
        raise Refus("Défaut introuvable ou déjà réparé.")
    return a


def _engin(fleet, machine_id):
    mid = (machine_id or "").strip()
    if not mid:
        return "", None
    m = fleet.get(mid)  # correspondance exacte de l'identifiant, jamais approchée
    if not m:
        raise Refus(f"Engin {mid} inconnu dans la flotte.")
    return mid, m


def _suivi(tid, fiche_id, action, par, note, http):
    code, j = _appel(f"/api/service/fiches/{fiche_id}/{action}", corps={"mine": tid, "par": par, "note": note}, http=http, delai=8)
    if code != 200:
        raise Refus(j.get("erreur") or f"Prestart : erreur {code}")
    _cache.pop(tid, None)  # le volet SST relit le Prestart


def prendre_en_charge(tid, fiche_id, par, note="", machine_id="", panne=False, date_prevue="", fleet=None, http=None):
    """Prise en charge d'un défaut par l'atelier. Renvoie le message de la page ; Refus si impossible."""
    par, note, date_prevue = (par or "").strip()[:80], (note or "").strip()[:400], (date_prevue or "").strip()
    if not FICHE_ID.match(fiche_id or ""):
        raise Refus("Fiche invalide.")
    if not par:
        raise Refus("Indiquez qui prend le défaut en charge.")
    if date_prevue and not DATE_ISO.match(date_prevue):
        raise Refus("Date prévue invalide.")
    mid, _ = _engin(fleet, machine_id)
    if panne and not mid:
        raise Refus("Choisissez l'engin de la flotte à déclarer en panne.")
    a = _ouverte(tid, fiche_id, http)
    if panne and (_liens(tid).get(fiche_id) or {}).get("panne"):
        raise Refus("La panne est déjà déclarée pour ce défaut.")
    parties = []
    if panne:
        parties.append(f"Panne confirmée sur {mid}")
    if date_prevue:
        parties.append(f"intervention prévue{f' sur {mid}' if mid and not panne else ''} le {_jour(date_prevue)}")
    elif mid and not panne:
        parties.append(f"intervention sur {mid}")
    if note:
        parties.append(note)
    texte = " — ".join(parties)
    _suivi(tid, fiche_id, "pec", par, texte[:1].upper() + texte[1:], http)
    if panne:
        fleet.report_breakdown(mid, f"Prestart : {a['resume']}"[:200])
    _noter(tid, fiche_id, machine_id=mid or None, panne=1 if panne else 0, date_prevue=date_prevue or None,
           pris_par=par, pris_le=_datetime.now().isoformat(timespec="seconds"))
    return f"Défaut de {a['equipement']} pris en charge" + (f" : {mid} déclaré en panne." if panne else ".")


def reparer(tid, fiche_id, par, note="", machine_id="", fleet=None, http=None):
    """Réparation : engin remis en service ou intervention à l'historique, défaut clôturé dans le Prestart."""
    par, note = (par or "").strip()[:80], (note or "").strip()[:400]
    if not FICHE_ID.match(fiche_id or ""):
        raise Refus("Fiche invalide.")
    if not par:
        raise Refus("Indiquez qui a réparé.")
    lien = _liens(tid).get(fiche_id) or {}
    mid, m = _engin(fleet, lien.get("machine_id") or machine_id)
    a = _ouverte(tid, fiche_id, http)
    _suivi(tid, fiche_id, "traiter", par, note or "Réparé", http)
    notes = f"Prestart {a['equipement']} — {a['resume']}" + (f" — {note}" if note else "")
    if m is not None and lien.get("panne") and m.status == "Panne":
        fleet.repair_machine(mid, par, notes)  # remise en service, panne close, historique « Réparation »
        message = f"{mid} réparé et remis en service ; défaut clôturé dans le Prestart."
    elif m is not None:
        fleet._save_maintenance_to_db(mid, "Réparation (Prestart)", _date.today(), par, m.engine_hours, notes)
        message = f"Réparation de {mid} ajoutée à l'historique ; défaut clôturé dans le Prestart."
    else:
        message = f"Défaut de {a['equipement']} réparé ; clôturé dans le Prestart."
    _noter(tid, fiche_id, machine_id=mid or None, repare_le=_datetime.now().isoformat(timespec="seconds"))
    return message
