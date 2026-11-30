import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import finance_mine as fm, production as prod, usine
from core.db import get_connection
from unittest import mock
tid = "essai"
class M:
    def __init__(s): s.id, s.capacity, s.model = "DT01", 100, "777"
cfg = prod.load_config(tid)
for m in cfg["materiaux"]:
    if m["code"] == "sterile": m["densite"] = 2.5
prod.save_config(tid, cfg); cfg = prod.load_config(tid)
prod.add_voyage(tid, cfg, M(), "2026-11-05", "Jour", "", "F1", "minerai_rom", "ROM", 10, teneur=2.0)   # 1000 t
prod.add_voyage(tid, cfg, M(), "2026-11-05", "Jour", "", "F1", "sterile", "Verse", 30)                 # 3000 t → 1200 BCM
usine.add_poste(tid, "2026-11-10", "Jour", "ROM", 1000, 2.0, 0.2, 20, 0, "", "x")
usine.add_coulee(tid, "2026-11-20", "L1", 2000, 900, "", "x")   # 1800 g fin
with get_connection(tid) as c:
    c.execute("INSERT INTO machines (id, model, type) VALUES ('DT01','777','Dumper')")
    c.execute("INSERT INTO fuel_logs (machine_id, date, litres, price_per_liter_usd, currency_used, original_price, total_usd, engine_hours_at_refuel) VALUES ('DT01','2026-11-06 08:00:00',1000,1.2,'CFA',700,1200,0)")
print(fm.add_cout(tid, "2026-11", "main_oeuvre", "20000000", "paie", "x"))
print(fm.add_cout(tid, "2026-11", "investissement_maintien", "5000000", "", "x"))
print(fm.add_cout(tid, "2026-11", "inconnue", "1", "", "x"))
cfgf = fm.load_config(tid); cfgf["mode"] = "proprietaire"; fm.save_config(tid, cfgf)
print(fm.add_vente(tid, "2026-11-25", "", "1555.175", "2600", "600", "Raffinerie", "", "x"))   # 50 oz
s = fm.synthese(tid, "2026-11", today=date(2026, 11, 30))
cash = 20000000 + 700000   # main d'oeuvre + carburant repris (1000 L × 700 FCFA)
assert s["carburant_source"] == "ravitaillements" and s["carburant_auto"] == 700000
assert s["cout_cash"] == cash and s["cout_total"] == cash + 5000000
oz = round(1800/31.1035, 2)
assert s["oz_coulees"] == oz and s["cash_cost_oz"] == round(cash/oz) and s["aisc_oz"] == round((cash+5000000)/oz)
assert abs(s["oz_vendues"] - 50) < 1e-6 and s["revenu"] == round(50*2600*600) and s["marge"] == round(50*2600*600 - cash - 5000000)
assert s["cout_t_deplacee"] == round((cash+5000000)/4000) and s["cout_t_traitee"] == round((cash+5000000)/1000)
assert s["bcm"] is not None
print({k: s[k] for k in ("cout_total","revenu","marge","marge_pct","cash_cost_oz","aisc_oz","cout_t_deplacee")})
# Carburant saisi → plus de reprise auto
fm.add_cout(tid, "2026-11", "carburant", "900000", "", "x")
s = fm.synthese(tid, "2026-11", today=date(2026, 11, 30)); assert s["carburant_source"] == "saisi" and s["cout_cash"] == 20900000
# Sous-traitant
cfgf = fm.load_config(tid); cfgf["mode"] = "sous_traitant"
cfgf["tarifs"] = [{"id": "a", "libelle": "Minerai", "base": "tonne_minerai", "prix": 2500, "client": "X"},
                  {"id": "b", "libelle": "Stérile", "base": "tonne_sterile", "prix": 1800, "client": "X"},
                  {"id": "c", "libelle": "Forfait", "base": "forfait", "prix": 1000000, "client": "X"},
                  {"id": "d", "libelle": "Heures", "base": "heure_marche", "prix": 50000, "client": "X"}]
fm.save_config(tid, cfgf)
s = fm.synthese(tid, "2026-11", today=date(2026, 11, 30))
print([(l["libelle"], l["quantite"], l["montant"]) for l in s["lignes_facture"]], s["ca"], s["marge"])
assert s["ca"] == 1000*2500 + 3000*1800 + 1000000 + 0
print("OK")
