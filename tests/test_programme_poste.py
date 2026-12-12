"""Programme de poste (mine) : création, affectations, conflits, cycle de vie, sortie portail."""
import os as _os
import sys, types, tempfile
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import programme_poste as pp

tid = "essai"
ok, msg, pid = pp.creer(tid, "2026-12-12", "day", "SAWADOGO", "chef")
assert ok and pid, msg
assert not pp.creer(tid, "2026-12-12", "Jour", "", "chef")[0], "un seul programme par poste"
assert not pp.creer(tid, "12/12/2026", "Jour", "", "chef")[0], "date invalide refusée"

assert pp.ajouter_ligne(tid, pid, {"categorie": "chargement", "engin": "PE01", "emplacement": "Fosse Nord · gradin 285",
                                   "pattern": "p17 - 239", "materiau": "minerai"})[0]
assert not pp.ajouter_ligne(tid, pid, {"categorie": "chargement", "engin": "PE02"})[0], "front ou pattern obligatoire"
assert pp.ajouter_ligne(tid, pid, {"categorie": "camion", "engin": "DT01", "pelle": "PE01", "destination": "Concasseur"})[0]
assert not pp.ajouter_ligne(tid, pid, {"categorie": "camion", "engin": "DT02"})[0], "pelle obligatoire"
assert pp.ajouter_ligne(tid, pid, {"categorie": "camion", "engin": "DT02", "pelle": "PE09"})[0]
assert not pp.ajouter_ligne(tid, pid, {"categorie": "tir", "heure": "12:00"})[0], "pattern obligatoire pour un tir"
assert pp.ajouter_ligne(tid, pid, {"categorie": "tir", "pattern": "P17-239", "heure": "12:30", "perimetre": "500 m"})[0]
assert pp.ajouter_ligne(tid, pid, {"categorie": "auxiliaire", "engin": "DT01", "emplacement": "Piste principale"})[0]

p = pp.get(tid, "2026-12-12", "Jour")
assert [l["categorie"] for l in p["lignes"]] == ["chargement", "camion", "camion", "tir", "auxiliaire"]
textes = " | ".join(c["texte"] for c in p["conflits"])
print(textes)
assert "DT01 est affecté 2 fois" in textes
assert "DT02 rattaché à PE09" in textes
assert any(c["niveau"] == "critique" and "PE01" in c["texte"] and "12:30" in c["texte"] for c in p["conflits"]), "pattern normalisé"

# Brouillon : invisible pour le portail ; publication puis clôture.
assert pp.pour_service(tid, "2026-12-12", "Jour") is None
assert pp.changer_statut(tid, pid, "cloturer")[0] is False
assert pp.changer_statut(tid, pid, "publier")[0]
lid = p["lignes"][2]["id"]
assert pp.supprimer_ligne(tid, lid)[0] is False, "publié : on annule, on ne supprime pas"
assert pp.statut_ligne(tid, lid, "annule")[0]
s = pp.pour_service(tid, "2026-12-12", "night")
assert s is None
s = pp.pour_service(tid, "2026-12-12", "day")
assert s["statut"] == "publie" and len(s["lignes"]) == 4, "ligne annulée exclue"
assert pp.changer_statut(tid, pid, "cloturer")[0]
assert pp.ajouter_ligne(tid, pid, {"categorie": "auxiliaire", "engin": "BU01", "emplacement": "Verse"})[0] is False, "clôturé = figé"
assert pp.changer_statut(tid, pid, "supprimer")[0] is False

# Reprise du poste précédent (sans les heures de tir).
prev = pp.precedent(tid, "2026-12-12", "Nuit")
assert prev and prev["id"] == pid
ok, msg, pid2 = pp.creer(tid, "2026-12-12", "Nuit", "", "chef", prev["id"])
assert ok and "4 affectation" in msg, msg
p2 = pp.get(tid, "2026-12-12", "Nuit")
assert p2["statut"] == "brouillon" and [l["heure"] for l in p2["lignes"] if l["categorie"] == "tir"] == [""]
assert pp.precedent(tid, "2026-12-13", "Jour")["id"] == pid2
print("OK programme de poste")

# --- Opérateur + aide, programme de réparation, pannes à traiter ---
from core.db import get_connection
ok, msg, pid3 = pp.creer(tid, "2026-12-14", "Jour", "", "chef")
assert pp.ajouter_ligne(tid, pid3, {"categorie": "chargement", "engin": "PE01", "operateur": "KABORE", "aide": "ZONGO",
                                    "emplacement": "Fosse Nord"})[0]
assert not pp.ajouter_ligne(tid, pid3, {"categorie": "reparation", "engin": "DT03", "operateur": "ILBOUDO"})[0], "panne obligatoire"
assert not pp.ajouter_ligne(tid, pid3, {"categorie": "reparation", "engin": "DT03", "panne": "Frein"})[0], "chef mécanicien obligatoire"
assert pp.ajouter_ligne(tid, pid3, {"categorie": "reparation", "engin": "PE01", "panne": "Fuite vérin", "operateur": "ILBOUDO",
                                    "aide": "KIENTEGA, SOME", "heure": "07:00", "duree_h": "3,5"})[0]
p3 = pp.get(tid, "2026-12-14", "Jour")
ch = [l for l in p3["lignes"] if l["categorie"] == "chargement"][0]
rp = [l for l in p3["lignes"] if l["categorie"] == "reparation"][0]
assert ch["aide"] == "ZONGO" and ch["panne"] == "" and rp["aide"] == "KIENTEGA, SOME" and rp["duree_h"] == 3.5
assert any("PE01 est en réparation et aussi affecté" in c["texte"] for c in p3["conflits"]), p3["conflits"]
with get_connection(tid) as conn:
    conn.execute("INSERT INTO machines (id, model, type, capacity, status, breakdown_reason, breakdown_time) "
                 "VALUES ('DT03','777','Camion',90,'Panne','Freins','2026-12-13 22:00')")
    conn.execute("INSERT INTO shift_incidents (machine_id, entry_date, shift, incident_type, start_time, end_time, duration_hours) "
                 "VALUES ('PE01','2026-12-14','Jour','Panne hydraulique','06:00','07:00',1)")
    conn.execute("INSERT INTO shift_incidents (machine_id, entry_date, shift, incident_type, duration_hours) "
                 "VALUES ('DT09','2026-12-14','Nuit','Crevaison',2)")
lp = pp.pannes(tid, "2026-12-14", "Jour")
assert [(x["engin"], x["source"]) for x in lp] == [("DT03", "flotte"), ("PE01", "saisie")], lp
assert lp[0]["panne"] == "Freins" and lp[1]["heures"] == 1.0
assert pp.pannes_sans_reparation(lp, p3["lignes"]) == ["DT03"], "PE01 a sa réparation"
assert pp.changer_statut(tid, pid3, "publier")[0]
s3 = pp.pour_service(tid, "2026-12-14", "Jour")
assert s3["pannes_sans_reparation"] == ["DT03"] and len(s3["pannes"]) == 2
assert [l for l in s3["lignes"] if l["categorie"] == "reparation"][0]["aide"] == "KIENTEGA, SOME"
print("OK aide, réparations et pannes")
