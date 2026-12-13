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
