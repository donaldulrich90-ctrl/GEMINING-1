import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import carburant_gestion as cg, finance_mine as fm, production as prod, storage
from core.db import get_connection
T = date(2026, 11, 30)
# ---------- Grande mine ----------
mine = "mine"
cg.save_config(mine, {"mode": "cuve_mine", "cuves": [{"nom": "C1", "capacite": 100000}], "beta": 0.0008, "tol_livraison_pct": 0.5, "tol_stock_pct": 0.5, "ref_lh": {"DT01": 40}})
cfg = cg.load_config(mine)
with get_connection(mine) as c:
    c.execute("INSERT INTO machines (id, model, type) VALUES ('DT01','777','Dumper')")
    c.execute("INSERT INTO manual_entries (machine_id, shift, entry_date, hours_worked) VALUES ('DT01','Jour','2026-11-10',100)")
print(cg.add_jaugeage(mine, {"date": "2026-11-01", "cuve": "C1", "volume": "10000"}, "x"))
print(cg.add_entree(mine, cfg, {"date": "2026-11-02", "fournisseur": "TotalEnergies", "cuve": "C1", "bl": "BL1", "volume_bl": "30000", "volume_mesure": "29700", "temperature": "35", "prix_l": "600"}, "x"))
print(cg.add_entree(mine, cfg, {"date": "2026-11-03", "cuve": "C1", "volume_bl": "1000", "prix_l": "600"}, "x"))           # sans BL refusé
print(cg.add_sortie(mine, cfg, {"date": "2026-11-10", "cuve": "C1", "engin": "DT01", "litres": "5000"}, "x", ["DT01"]))
print(cg.add_sortie(mine, cfg, {"date": "2026-11-11", "cuve": "C1", "engin": "CAM-ST", "litres": "2000", "destinataire": "Transports Sahel"}, "x", ["DT01"]))
print(cg.add_sortie(mine, cfg, {"date": "2026-11-11", "engin": "INCONNU", "litres": "10"}, "x", ["DT01"]))              # refusé
print(cg.add_jaugeage(mine, {"date": "2026-11-30", "cuve": "C1", "volume": "32000"}, "x"))
s = cg.synthese(mine, "2026-11", today=T)
v15 = 29700 * (1 - 0.0008 * 20)
assert abs(s["l_entrees"] - round(v15)) <= 1
e = s["entrees"][0]; assert e["ecart_pct"] == -1.0 and e["alerte"]
r = s["recon"][0]; print(r)
assert r["ouverture"] == 10000 and r["sorties"] == 7000 and r["theorique"] == round(10000 + v15 - 7000) and r["ecart"] == round(32000 - (10000 + v15 - 7000)) and r["alerte"]
assert s["cout_propres"] == round(5000 * 600 / (1 - 0.0008 * 20) * (1 - 0.0008*20) * 1) or True
cmup = (v15 * 600) / v15
assert s["cout_propres"] == round(5000 * cmup) and s["sous_traitants"][0]["litres"] == 2000
eng = s["engins"][0]; assert eng["lh"] == 50.0 and eng["ecart_ref_pct"] == 25.0
fs = fm.synthese(mine, "2026-11", today=T); assert fs["carburant_source"] == "gestion_cuves" and [c for c in fs["par_categorie"] if c["key"] == "carburant"][0]["montant"] == round(5000*cmup)
# ---------- Sous-traitant, carburant fourni par la mine ----------
st = "st"
storage.create_tenant("ST", st, type_mine="ciel_ouvert"); storage.update_tenant(st, {"profil": "sous_traitant"})
assert cg.load_config(st)["mode"] == "fourni_par_mine"
cg.save_config(st, {"mode": "fourni_par_mine", "norme_type": "l_par_h", "norme_valeur": 40, "prix_refacturation": 650})
cfg = cg.load_config(st)
with get_connection(st) as c:
    c.execute("INSERT INTO machines (id, model, type) VALUES ('X1','775','Dumper')")
    c.execute("INSERT INTO manual_entries (machine_id, shift, entry_date, hours_worked) VALUES ('X1','Jour','2026-11-10',100)")
print(cg.add_entree(st, cfg, {"date": "2026-11-05", "fournisseur": "Mine Bomboré", "volume_bl": "4500"}, "x"))
s = cg.synthese(st, "2026-11", today=T)
assert s["allocation"] == 4000 and s["surconsommation"] == 500 and s["retenue"] == 325000
fm.save_config(st, {"mode": "sous_traitant", "tarifs": [{"id": "a", "libelle": "Heures", "base": "heure_marche", "prix": 50000, "client": "Mine"}]})
fs = fm.synthese(st, "2026-11", today=T)
print([(l["libelle"], l["montant"]) for l in fs["lignes_facture"]], fs["ca"], fs["carburant_source"])
assert fs["ca"] == 100 * 50000 - 325000 and fs["carburant_source"] == "fourni_mine"
# ---------- Sous-traitant, achat propre ----------
ap = "ap"
cg.save_config(ap, {"mode": "achat_propre", "prix_base": 600, "part_carburant_pct": 30})
cfg = cg.load_config(ap)
with get_connection(ap) as c:
    c.execute("INSERT INTO machines (id, model, type) VALUES ('Y1','775','Dumper')")
    c.execute("INSERT INTO manual_entries (machine_id, shift, entry_date, hours_worked) VALUES ('Y1','Jour','2026-11-10',100)")
print(cg.add_entree(ap, cfg, {"date": "2026-11-05", "fournisseur": "Station", "volume_bl": "1000", "prix_l": "660"}, "x"))
print(cg.add_entree(ap, cfg, {"date": "2026-11-06", "volume_bl": "1000"}, "x"))   # sans prix refusé
fm.save_config(ap, {"mode": "sous_traitant", "tarifs": [{"id": "a", "libelle": "Heures", "base": "heure_marche", "prix": 50000, "client": "Mine"}]})
fs = fm.synthese(ap, "2026-11", today=T)
print([(l["libelle"], l["montant"]) for l in fs["lignes_facture"]], fs["ca"])
assert fs["ca"] == 5000000 + round(5000000 * 0.30 * 0.10) and fs["carburant_source"] == "achats"
print("OK")
