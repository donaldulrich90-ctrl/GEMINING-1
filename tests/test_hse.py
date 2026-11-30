import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import securite as sec, explosifs as ex
from core.permissions import authorized_tabs
tid = "essai"
T = date(2026, 11, 30)
print(sec.add_evenement(tid, {"date": "2026-11-10", "classe": "lti", "description": "Chute", "jours_perdus": "5", "action": "Garde-corps", "echeance": "2026-11-20"}, "x"))
print(sec.add_evenement(tid, {"date": "2026-06-01", "classe": "mti", "description": "Coupure"}, "x"))
print(sec.add_evenement(tid, {"date": "2025-10-01", "classe": "lti", "description": "Hors 12 mois"}, "x"))
print(sec.add_evenement(tid, {"date": "2026-11-12", "classe": "presqu_accident", "description": "PA"}, "x"))
print(sec.add_evenement(tid, {"date": "2026-11-12", "classe": "xx", "description": "?"}, "x"))
for m in ("2026-11", "2026-06"):
    print(sec.set_heures(tid, m, 100, 25000, "", "x"))
print(sec.add_permis(tid, {"type": "Travail à chaud", "debut": "2026-11-01", "fin": "2026-11-05", "zone": "Atelier"}, "x"))
print(sec.add_permis(tid, {"type": "Travail à chaud", "debut": "2026-11-06", "fin": "2026-11-01"}, "x"))
I = sec.indicateurs(tid, today=T)
d = I["douze_mois"]; print(I["periode12"], {k: d[k] for k in ("heures","lti","recordables","jours_perdus","ltifr","trifr","gravite")}, I["jours_sans_lti"])
assert I["periode12"] == ("2025-12", "2026-11") and d["heures"] == 50000 and d["lti"] == 1 and d["recordables"] == 2
assert d["ltifr"] == 20.0 and d["trifr"] == 40.0 and d["gravite"] == 0.1 and len(d["mois_sans_heures"]) == 10
assert I["jours_sans_lti"] == 20 and I["actions_en_retard"] == 1 and I["permis_expires"] == 1 and I["mois"]["lti"] == 1
# Explosifs
cfg = ex.load_config(tid)
r = []
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-01", "type": "reception", "produit": "emulsion", "quantite": "5000", "reference": "BL-1"}, "x"))
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-01", "type": "reception", "produit": "detonateur", "quantite": "200", "reference": "BL-1"}, "x"))
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-02", "type": "sortie", "produit": "emulsion", "quantite": "100", "reference": "BS-1"}, "x"))  # sans tir
print(ex.add_tir(tid, {"date": "2026-11-02", "zone": "Bloc 12", "volume_bcm": "4000", "charge_prevue_kg": "3000"}, "x"))
tir = ex.tirs(tid, cfg, "2026-11-01", "2026-11-30")[1][0]["id"]
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-02", "type": "sortie", "produit": "emulsion", "quantite": "3400", "reference": "BS-2", "tir_id": tir}, "x"))
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-02", "type": "retour", "produit": "emulsion", "quantite": "200", "tir_id": tir}, "x"))
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-02", "type": "sortie", "produit": "detonateur", "quantite": "60", "reference": "BS-2", "tir_id": tir}, "x"))
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-03", "type": "destruction", "produit": "emulsion", "quantite": "99999", "reference": "PV"}, "x"))  # > stock
r.append(ex.add_mouvement(tid, cfg, {"date": "2026-11-03", "type": "ajustement", "produit": "emulsion", "quantite": "-50"}, "x"))
for x in r: print(x)
assert [x[0] for x in r] == [True, True, False, True, True, True, False, True]
st = {s["code"]: s["stock"] for s in ex.stocks(tid, cfg)}
assert st["emulsion"] == 5000 - 3400 + 200 - 50 and st["detonateur"] == 140
rows, rec, tot = ex.tirs(tid, cfg, "2026-11-01", "2026-11-30")
t = rows[0]; print(t["kg"], t["detonateurs"], t["fp_bcm"], t["ecart_kg"], tot)
assert t["kg"] == 3200 and t["detonateurs"] == 60 and t["fp_bcm"] == 0.8 and t["ecart_kg"] == 200 and t["depassement"]
reg = ex.registre(tid, cfg, "2026-11-01", "2026-11-30"); print([(m["type"], m["solde"]) for m in reg if m["produit"] == "emulsion"])
assert reg[-1]["solde"] == 1750
u = {"role": "Admin", "permissions": {"sst": True}}
assert "explosifs" in [x["slug"] for x in authorized_tabs(u, "carriere")]
print("OK")
