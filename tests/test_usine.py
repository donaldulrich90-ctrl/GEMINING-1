import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import usine, production as prod, plan_mensuel as pm
from core.permissions import authorized_tabs
tid = "essai"
class M:
    def __init__(s): s.id, s.capacity, s.model = "DT01", 100, "777"
cfg = prod.load_config(tid)
# octobre : 1000 t à 2 g/t vers ROM ; novembre : 2000 t à 1,5 g/t
prod.add_voyage(tid, cfg, M(), "2026-10-30", "Jour", "", "F1", "minerai_rom", "ROM PAD", 10, teneur=2.0)
prod.add_voyage(tid, cfg, M(), "2026-11-05", "Jour", "", "F1", "minerai_rom", "ROM PAD", 20, teneur=1.5)
prod.add_voyage(tid, cfg, M(), "2026-11-05", "Jour", "", "F1", "sterile", "Verse", 5)      # stérile : pas un stock
print(usine.add_poste(tid, "2026-11-10", "Jour", "ROM PAD", 1500, 1.8, 0.2, 20, 4, "", "x"))
print(usine.add_poste(tid, "2026-11-11", "Jour", "ROM PAD", 500, None, None, 8, 0, "", "x"))
print(usine.add_poste(tid, "2026-11-11", "Nuit", "ROM PAD", 0, 1, 1, 0, 0, "", "x"))
print(usine.add_poste(tid, "2026-11-11", "Nuit", "ROM PAD", 10, 1, 2, 0, 0, "", "x"))
print(usine.add_coulee(tid, "2026-11-20", "L1", 100000, 880, "", "x"))
print(usine.add_coulee(tid, "2026-11-20", "L2", 100, 1200, "", "x"))
print(usine.add_ajustement(tid, "2026-11-25", "ROM PAD", -100, None, "levé", "x"))
s = usine.synthese(tid, "2026-11-01", "2026-11-30")
st = {r["stock"]: r for r in s["stocks"]}; print(st)
r = st["ROM PAD"]
assert r["ouverture"] == 1000 and r["entrees"] == 2000 and r["sorties"] == 2000 and r["ajustements"] == -100 and r["cloture"] == 900
assert "Verse" not in st
# teneur moyenne du stock à la sortie : (1000×2 + 2000×1,5)/3000 = 1,6667
g = (1000*2 + 2000*1.5) / 3000
assert abs(s["oz_livrees_mine"] - round(2000*g/31.1035, 1)) < 0.11
assert s["tonnes"] == 2000 and s["teneur_tete"] == 1.8 and s["couverture_tete_pct"] == 75
assert s["oz_alimentees"] == round(1500*1.8/31.1035, 1)
assert s["recuperation_metal"] == round((1.8-0.2)/1.8*100, 1)
assert s["or_fin_g"] == 88000 and s["oz_coulees"] == round(88000/31.1035, 2)
assert s["recuperation_globale"] == round((88000/31.1035)/(1500*1.8/31.1035)*100, 1)
assert s["facteur_mine_usine"] == round(1.8/g, 3) and s["couverture_facteur_pct"] == 75
assert st["ROM PAD"]["oz_stock"] == round(900*g/31.1035, 1)
assert s["debit_tph"] == round(2000/28, 1) and s["dispo_usine"] == round(28/32*100, 1)
print({k: s[k] for k in ("oz_livrees_mine","oz_alimentees","facteur_mine_usine","oz_coulees","recuperation_globale","recuperation_metal")})
# plan mensuel : tonnes traitées
pm.save_plan(tid, "2026-11", {"traite_t": 6000})
sv = pm.suivi(tid, "2026-11", today=date(2026, 11, 15))
print(sv["a_date"]["traite"]); assert sv["a_date"]["traite"]["plan"] == 3000 and sv["a_date"]["traite"]["reel"] == 2000
# onglets : usine visible ciel ouvert et souterrain, pas carrière
u = {"role": "Admin", "permissions": {"cycles": True, "dashboard": True}}
f = lambda mt: [t["slug"] for t in authorized_tabs(u, mt)]
assert "usine" in f("ciel_ouvert") and "usine" in f("souterrain") and "usine" not in f("carriere")
assert "production" in f("ciel_ouvert") and "production" not in f("souterrain") and "cycles" not in f("carriere")
print("OK")
