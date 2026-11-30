import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import plan_mensuel as pm, production as prod
from core.db import get_connection
tid = "essai"
with get_connection(tid) as c:
    c.execute("INSERT INTO machines (id, model, type, capacity) VALUES ('DT01','777','Dumper',90)")
    c.execute("INSERT INTO manual_entries (machine_id, shift, entry_date, hours_worked) VALUES ('DT01','Jour','2026-11-02',20)")
class M:
    def __init__(s): s.id, s.capacity, s.model = "DT01", 90, "777"
cfg = prod.load_config(tid)
prod.add_voyage(tid, cfg, M(), "2026-11-02", "Jour", "", "F1", "minerai_rom", "ROM", 30, teneur=2.0)   # 2700 t
prod.add_voyage(tid, cfg, M(), "2026-11-09", "Jour", "", "F1", "sterile", "Verse", 100)                 # 9000 t
pm.save_plan(tid, "2026-11", {"minerai_t": "30000", "sterile_t": "90000", "teneur": "1,8", "heures_marche": "600", "dispo_pct": "85", "uoa_pct": "75", "note": "Phase 2"})
s = pm.suivi(tid, "2026-11", today=date(2026, 11, 15))
print(s["jours_ecoules"], s["derive"], s["projection"])
assert s["derive"] == {"total_t": 120000.0, "ratio": 3.0, "onces": round(30000*1.8/31.1035, 1)}
mi = s["a_date"]["minerai"]; print(mi)
assert mi["plan"] == 15000 and mi["reel"] == 2700 and mi["ok"] is False
assert s["a_date"]["ratio"]["reel"] == round(9000/2700, 2) and s["a_date"]["ratio"]["ok"] is False
assert s["a_date"]["teneur"]["reel"] == 2.0 and s["a_date"]["teneur"]["ok"] is True
assert s["a_date"]["heures_marche"]["reel"] == 20
assert s["projection"]["minerai"] == round(2700/15*30, 1)
for w in s["semaines"]: print(w["du"], w["au"], w["jours"], w["statut"], w["minerai"]["plan"], w["minerai"]["reel"], w["sterile"]["reel"])
assert s["semaines"][0]["du"] == "2026-11-01" and s["semaines"][0]["au"] == "2026-11-07" and s["semaines"][-1]["au"] == "2026-11-30"
assert sum(w["jours"] for w in s["semaines"]) == 30
assert s["semaines"][2]["minerai"]["plan"] == 1000; assert s["semaines"][-1]["statut"] == "à venir" and s["semaines"][2]["statut"] == "en cours"
e = pm.suivi(tid, "2026-12", today=date(2026, 11, 15)); assert e["plan_vide"] and e["jours_ecoules"] == 0 and e["a_date"]["minerai"]["ecart"] is None
print("OK")
