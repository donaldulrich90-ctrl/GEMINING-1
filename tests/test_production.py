import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile, os
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import production as prod

class M:  # engin
    def __init__(s, id, cap): s.id, s.capacity, s.model = id, cap, "777"
T1, T2 = M("DT01", 90), M("DT02", 0)
tid = "essai"
cfg = prod.load_config(tid)
# densités + facteur de charge DT01 / minerai_rom = 82 t
for m in cfg["materiaux"]:
    if m["code"] == "minerai_rom": m["densite"] = 2.7
    if m["code"] == "sterile": m["densite"] = 2.6
cfg["facteurs"] = {"DT01": {"minerai_rom": 82}}
prod.save_config(tid, cfg); cfg = prod.load_config(tid)

r = []
r.append(prod.add_voyage(tid, cfg, T1, "2026-11-20", "Jour", "EX01", "Fosse Nord", "minerai_rom", "ROM PAD", 10, teneur=1.5))
r.append(prod.add_voyage(tid, cfg, T1, "2026-11-20", "Nuit", "EX01", "Fosse Nord", "sterile", "Verse Est", 20))          # capacité 90
r.append(prod.add_voyage(tid, cfg, T1, "2026-11-21", "Jour", "", "Fosse Sud", "minerai_rom", "ROM PAD", 5, pesee=400))  # pesée
r.append(prod.add_voyage(tid, cfg, T2, "2026-11-21", "Jour", "", "", "sterile", "", 3))                                   # pas de capacité
r.append(prod.add_voyage(tid, cfg, T1, "2026-11-21", "Jour", "", "", "minerai_rom", "", 0))                              # 0 voyage
for ok, msg, _ in r: print(ok, msg)
assert [x[0] for x in r] == [True, True, True, False, False]
s = prod.summary(tid, prod.load_config(tid), "2026-11-01", "2026-11-30")
print({k: s[k] for k in ("minerai","sterile","total","voyages","ratio","teneur","onces","bcm","couverture_teneur_pct","part_capacite_pct")})
assert s["minerai"] == 820 + 400 and s["sterile"] == 1800
assert s["ratio"] == round(1800/1220, 2)
assert s["teneur"] == 1.5 and s["couverture_teneur_pct"] == round(820/1220*100)
assert s["onces"] == round(820*1.5/31.1035, 1)
assert s["bcm"] == round(1220/2.7 + 1800/2.6, 1)
assert s["part_capacite_pct"] == round(1800/3020*100)
assert prod.daily_tonnes(tid) == {"2026-11-20": 2620.0, "2026-11-21": 400.0}
assert sorted(prod.load_config(tid)["provenances"]) == ["Fosse Nord", "Fosse Sud"]
print("par camion", s["par_camion"])
print(prod.period_bounds("2026-02"), prod.period_bounds(None, "2026-11-15", "2026-11-21"))
v = prod.list_voyages(tid, "2026-11-01", "2026-11-30")[0]; prod.delete_voyage(tid, v["id"])
assert len(prod.list_voyages(tid, "2026-11-01", "2026-11-30")) == 2
print("OK")
