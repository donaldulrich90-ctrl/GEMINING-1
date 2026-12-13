"""Prestart dans le volet SST : lecture du résumé (sans réseau : appels simulés)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.pop("SERVICE_API_KEY", None)
from core import prestart  # noqa: E402


class Rep:
    def __init__(self, code, data):
        self.status_code, self._data = code, data

    def json(self):
        return self._data


appels = []


def faux_get(reponse):
    def get(url, params=None, headers=None, timeout=None):
        appels.append((url, params, headers, timeout))
        if isinstance(reponse, Exception):
            raise reponse
        return reponse
    return get


# 1. sans clé de service : mode manuel seulement, aucun appel
r = prestart.resume("mine-a", get=faux_get(Rep(200, {})))
assert r["actif"] is False and r["erreur"] is None and not appels
assert [v["type"] for v in r["vierges"]] == ["lv", "engin", "foreuse"] and r["vierges"][0]["url"].endswith("/imprimer?vierge=lv")

os.environ["SERVICE_API_KEY"] = "cle"
# 2. entreprise abonnée
donnees = {
    "jour": "2026-12-13", "total": 3, "compte": {"APTE": 1, "RESERVE": 1, "INAPTE": 1},
    "abonnement": {"etat": "grace", "jours_restants": 5},
    "ouverts": [{"date": "2026-12-13", "shift": "Jour", "type": "engin", "equipement": "T-7", "operateur": "Kaboré", "site_nom": "Fosse Nord",
                 "statut": "INAPTE", "points_nc": [{"titre": "Freins", "critique": True, "defaut": "Pédale molle"}],
                 "impression": "https://prestart.faeststore.com/imprimer?t=abc.def"}],
    "recentes": [], "vierges": {"lv": "https://p/imprimer?vierge=lv&m=XYZ", "engin": "javascript:alert(1)"},
}
r = prestart.resume("mine-b", get=faux_get(Rep(200, donnees)))
url, params, headers, timeout = appels[-1]
assert url.endswith("/api/service/hse") and params == {"mine": "mine-b", "jours": 7} and headers == {"X-Service-Key": "cle"} and timeout
assert r["actif"] and (r["total"], r["aptes"], r["reserves"], r["inaptes"]) == (3, 1, 1, 1) and r["jour"] == "13/12/2026"
assert r["abonnement"] == "grace" and r["jours_restants"] == 5
o = r["ouverts"][0]
assert o["type"] == "Engin lourd" and o["statut_nom"] == "Inapte" and o["defauts"] == ["★ Freins : Pédale molle"] and o["site"] == "Fosse Nord"
assert o["impression"].startswith("https://") and r["vierges"][0]["url"].endswith("&m=XYZ")
assert r["vierges"][1]["url"].startswith("https://"), "un lien qui n'est pas http(s) est remplacé"
# 3. mis en cache une minute
n = len(appels)
prestart.resume("mine-b", get=faux_get(Rep(500, {})))
assert len(appels) == n
# 4. sans abonnement (404) et Prestart en panne
r = prestart.resume("mine-c", get=faux_get(Rep(404, {"code": "absent", "vierges": {"lv": "https://p/imprimer?vierge=lv"}})))
assert r["actif"] is False and r["erreur"] is None and r["vierges"][0]["url"] == "https://p/imprimer?vierge=lv"
r = prestart.resume("mine-d", get=faux_get(OSError("réseau coupé")))
assert r["actif"] is False and r["erreur"] == "Prestart injoignable"
r = prestart.resume("mine-e", get=faux_get(Rep(401, {"erreur": "Clé de service invalide"})))
assert r["erreur"] == "Clé de service invalide"
# 5. tenant de la plateforme : pas d'appel
n = len(appels)
assert prestart.resume("default")["actif"] is False and len(appels) == n
print("test_prestart : OK")
