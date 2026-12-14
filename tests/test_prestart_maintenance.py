"""Anomalies du Prestart dans Maintenance : prise en charge, panne confirmée, réparation.

Sans réseau : le Prestart est simulé (ses réponses suivent son API de service). La flotte et
l'historique sont ceux d'un tenant d'essai dans un dossier temporaire.
"""
import os
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
racine = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=racine)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
os.environ.pop("SERVICE_API_KEY", None)
from core import prestart  # noqa: E402
from core.db import get_connection  # noqa: E402
from core.fleet import FleetManager  # noqa: E402

TID = "mine-m"


class Rep:
    def __init__(self, code, data):
        self.status_code, self._data = code, data

    def json(self):
        return self._data


def fiche(fid, engin, type_, statut, points, numero=None, modele=""):
    return {"id": fid, "type": type_, "equipement": engin, "operateur": "Kaboré", "date": "2026-12-13", "shift": "Jour",
            "statut": statut, "site_nom": "Fosse Nord", "points_nc": points, "pec_le": None, "pec_par": None, "pec_note": None,
            "impression": f"https://prestart.faeststore.com/imprimer?t={fid}",
            "engin": {"numero": numero or engin, "categorie": type_, "modele": modele}}


class FauxPrestart:
    """Défauts à traiter d'une mine, prise en charge et clôture, comme l'API de service du Prestart."""

    def __init__(self, ouverts):
        self.ouverts, self.appels, self.refuser = ouverts, [], None

    def get(self, url, params=None, headers=None, timeout=None):
        self.appels.append(("GET", url, params, headers))
        assert url.endswith("/api/service/defauts") and params == {"mine": TID} and headers == {"X-Service-Key": "cle"} and timeout
        return Rep(200, {"tenant": TID, "abonnement": {"etat": "actif"}, "ouverts": [dict(f) for f in self.ouverts]})

    def post(self, url, json=None, headers=None, timeout=None):
        self.appels.append(("POST", url, json, headers))
        fid, action = url.rsplit("/", 2)[-2:]
        if self.refuser:
            return Rep(*self.refuser)
        f = next((o for o in self.ouverts if o["id"] == fid), None)
        if not f or json.get("mine") != TID:
            return Rep(404, {"erreur": "Fiche introuvable ou déjà traitée"})
        if action == "pec":
            f.update(pec_le="2026-12-13T08:15:00.000Z", pec_par=json["par"], pec_note=json["note"])
        else:
            self.ouverts.remove(f)
        return Rep(200, {"ok": True})


def refus(fn, *a, **k):
    try:
        fn(*a, **k)
    except prestart.Refus as e:
        return str(e)
    raise AssertionError("Refus attendu")


fleet = FleetManager(TID)
fleet.add_machine("DT-12", "777E", "Dumper", 90)
fleet.add_machine("PE-01", "390F", "Pelle", 0)
F1, F2, F3, F4 = "aaaaaaaa-0001", "aaaaaaaa-0002", "aaaaaaaa-0003", "aaaaaaaa-0004"
p = FauxPrestart([
    fiche(F1, "DT-12", "engin", "INAPTE", [{"titre": "Freins", "critique": True, "defaut": "Pédale molle"}], modele="777E"),
    fiche(F2, "PE-01", "engin", "RESERVE", [{"titre": "Graissage", "critique": False, "defaut": ""}]),
    fiche(F3, "LV-07", "lv", "RESERVE", [{"titre": "Vitres", "critique": False, "defaut": "Fissure"}]),
    fiche(F4, "DT-12", "engin", "INAPTE", [{"titre": "Ceinture de sécurité", "critique": True, "defaut": "Boucle cassée"}]),
])

# 1. sans clé de service : rien, aucun appel
assert prestart.anomalies(TID, http=p) == {"actif": False, "erreur": None, "ouverts": [], "a_confirmer": 0, "inaptes": 0} and not p.appels
os.environ["SERVICE_API_KEY"] = "cle"

# 2. les anomalies de la mine
r = prestart.anomalies(TID, http=p)
assert r["actif"] and [a["id"] for a in r["ouverts"]] == [F1, F2, F3, F4] and r["a_confirmer"] == 4 and r["inaptes"] == 2
a = r["ouverts"][0]
assert (a["equipement"], a["numero"], a["modele"], a["type"], a["inapte"], a["site"], a["date"]) == \
    ("DT-12", "DT-12", "777E", "Engin lourd", True, "Fosse Nord", "13/12/2026")
assert a["points"] == [{"titre": "Freins", "defaut": "Pédale molle", "critique": True}] and a["resume"] == "Freins : Pédale molle"
assert a["impression"].startswith("https://") and a["lien"] is None and a["pec_par"] == ""

# 3. refus : fiche invalide, intervenant manquant, engin inconnu, panne sans engin, fiche absente
assert refus(prestart.prendre_en_charge, TID, "x", "Ouattara", fleet=fleet, http=p) == "Fiche invalide."
assert refus(prestart.prendre_en_charge, TID, F1, " ", fleet=fleet, http=p) == "Indiquez qui prend le défaut en charge."
assert refus(prestart.prendre_en_charge, TID, F1, "Ouattara", machine_id="DT-1", fleet=fleet, http=p) == "Engin DT-1 inconnu dans la flotte."
assert refus(prestart.prendre_en_charge, TID, F1, "Ouattara", panne=True, fleet=fleet, http=p).startswith("Choisissez l'engin")
assert refus(prestart.prendre_en_charge, TID, "bbbbbbbb-0009", "Ouattara", fleet=fleet, http=p) == "Défaut introuvable ou déjà réparé."
assert fleet.get("DT-12").status == "Active", "aucun refus ne touche à la flotte"

# 4. prise en charge avec panne confirmée : l'engin passe en panne
msg = prestart.prendre_en_charge(TID, F1, "Ouattara", "Freins à purger", "DT-12", True, "2026-12-14", fleet=fleet, http=p)
assert msg == "Défaut de DT-12 pris en charge : DT-12 déclaré en panne.", msg
methode, url, corps, entetes = p.appels[-1]
assert methode == "POST" and url.endswith(f"/api/service/fiches/{F1}/pec") and entetes == {"X-Service-Key": "cle"}
assert corps == {"mine": TID, "par": "Ouattara", "note": "Panne confirmée sur DT-12 — intervention prévue le 14/12/2026 — Freins à purger"}, corps
fleet = FleetManager(TID)
assert fleet.get("DT-12").status == "Panne" and fleet.get("DT-12").breakdown_reason == "Prestart : Freins : Pédale molle"
with get_connection(TID) as c:
    assert [tuple(x) for x in c.execute("SELECT machine_id, status FROM breakdowns")] == [("DT-12", "En cours")]
r = prestart.anomalies(TID, http=p)
a = r["ouverts"][0]
assert a["pec_par"] == "Ouattara" and a["pec_le"] == "13/12/2026 à 08:15" and a["lien"]["machine_id"] == "DT-12" and a["lien"]["panne"] == 1
assert r["a_confirmer"] == 3 and r["inaptes"] == 1
assert refus(prestart.prendre_en_charge, TID, F1, "Ouattara", machine_id="DT-12", panne=True, fleet=fleet, http=p) == \
    "La panne est déjà déclarée pour ce défaut."

# 5. réparation : remise en service, panne close, historique, défaut clôturé
msg = prestart.reparer(TID, F1, "Ouattara", "Purge faite", fleet=fleet, http=p)
assert msg == "DT-12 réparé et remis en service ; défaut clôturé dans le Prestart.", msg
assert p.appels[-1][1].endswith(f"/api/service/fiches/{F1}/traiter") and p.appels[-1][2] == {"mine": TID, "par": "Ouattara", "note": "Purge faite"}
fleet = FleetManager(TID)
assert fleet.get("DT-12").status == "Active"
with get_connection(TID) as c:
    assert [tuple(x) for x in c.execute("SELECT status, mechanic_name FROM breakdowns")] == [("Réparé", "Ouattara")]
h = fleet.get_maintenance_history()
assert [(x["machine_id"], x["maintenance_type"], x["mechanic_name"], x["notes"]) for x in h] == \
    [("DT-12", "Réparation", "Ouattara", "Prestart DT-12 — Freins : Pédale molle — Purge faite")], h
assert F1 not in [a["id"] for a in prestart.anomalies(TID, http=p)["ouverts"]]
assert refus(prestart.reparer, TID, F1, "Ouattara", fleet=fleet, http=p) == "Défaut introuvable ou déjà réparé."

# 6. prise en charge sans panne (l'engin reste en service), réparation à l'historique
msg = prestart.prendre_en_charge(TID, F2, "Zongo", machine_id="PE-01", date_prevue="2026-12-15", fleet=fleet, http=p)
assert msg == "Défaut de PE-01 pris en charge." and p.appels[-1][2]["note"] == "Intervention prévue sur PE-01 le 15/12/2026"
fleet = FleetManager(TID)
assert fleet.get("PE-01").status == "Active"
msg = prestart.reparer(TID, F2, "Zongo", "Graissage fait", fleet=fleet, http=p)
assert msg == "Réparation de PE-01 ajoutée à l'historique ; défaut clôturé dans le Prestart.", msg
assert fleet.get_maintenance_history()[0]["maintenance_type"] == "Réparation (Prestart)"

# 7. engin hors flotte (LV) : réparé sans historique de flotte
msg = prestart.reparer(TID, F3, "Garage", fleet=fleet, http=p)
assert msg == "Défaut de LV-07 réparé ; clôturé dans le Prestart." and p.appels[-1][2]["note"] == "Réparé"
assert len(fleet.get_maintenance_history()) == 2

# 8. le Prestart refuse la clôture : rien ne change dans la flotte
prestart.prendre_en_charge(TID, F4, "Ouattara", machine_id="DT-12", panne=True, fleet=fleet, http=p)
p.refuser = (502, {"erreur": "Prestart indisponible"})
assert refus(prestart.reparer, TID, F4, "Ouattara", fleet=FleetManager(TID), http=p) == "Prestart indisponible"
assert FleetManager(TID).get("DT-12").status == "Panne"
p.refuser = None

# 9. Prestart injoignable, entreprise sans Prestart
class Coupe:
    def get(self, *a, **k):
        raise OSError("réseau coupé")
assert prestart.anomalies(TID, http=Coupe())["erreur"] == "Prestart injoignable"
assert refus(prestart.prendre_en_charge, TID, F4, "x", fleet=fleet, http=Coupe()) == "Prestart injoignable"
class Absent:
    def get(self, *a, **k):
        return Rep(404, {"erreur": "Le Prestart numérique n'est pas activé pour cette entreprise"})
assert prestart.anomalies(TID, http=Absent()) == {"actif": False, "erreur": None, "ouverts": [], "a_confirmer": 0, "inaptes": 0}
assert prestart.anomalies("default", http=p)["actif"] is False
print("test_prestart_maintenance : OK")
