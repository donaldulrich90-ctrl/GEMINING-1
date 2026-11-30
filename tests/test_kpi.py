import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import kpi, production as prod
from core.db import get_connection
tid = "essai"
with get_connection(tid) as c:
    for mid, typ in (("DT01","Dumper"),("DT02","Dumper"),("EX01","Pelle")):
        c.execute("INSERT INTO machines (id, model, type, capacity) VALUES (?,?,?,90)", (mid, "X", typ))
    # 2 jours (01-02/11) : DT01 18 h/jour ; EX01 20 h puis 10 h ; DT02 rien (planifié non utilisé)
    for d, mid, h in (("2026-11-01","DT01",18),("2026-11-02","DT01",18),("2026-11-01","EX01",20),("2026-11-02","EX01",10),("2026-11-02","DT02",5)):
        c.execute("INSERT INTO manual_entries (machine_id, shift, entry_date, hours_worked) VALUES (?,?,?,?)", (mid,"Jour",d,h))
    for d, mid, t, h in (("2026-11-02","EX01","Panne",8),("2026-11-02","EX01","Attente (opérationnelle)",2),("2026-11-01","DT01","Arrêt programmé",4)):
        c.execute("INSERT INTO shift_incidents (machine_id, entry_date, shift, incident_type, duration_hours) VALUES (?,?,?,?,?)", (mid,d,"Jour",t,h))
kpi.save_planned_month(tid, "2026-11", ["DT01","EX01"])   # DT02 non planifié
r = kpi.fleet_kpis(tid, "2026-11-01", "2026-11-02", today=date(2026,11,30))
f = r["fleet"]
print({k: f[k] for k in ("calendrier","pannes_h","maint_prog_h","disponible","attente_h","marche","non_justifie","hors_plan_h","dispo","uoa","eu","n_pannes","mtbf","mttr","engins_planifies","mois_sans_plan")})
assert f["calendrier"] == 96 and f["disponible"] == 84 and f["marche"] == 66 and f["hors_plan_h"] == 5
assert f["dispo"] == round(84/96*100,1) and f["uoa"] == round(66/84*100,1) and f["eu"] == round(66/96*100,1)
assert f["n_pannes"] == 1 and f["mtbf"] == 66.0 and f["mttr"] == 8.0
rows = {x["id"]: x for x in r["rows"]}
assert rows["EX01"]["uoa"] == round(30/40*100,1) and rows["DT02"]["jours_planifies"] == 0
# Production par voyage -> tonnes / t/h
class M:
    def __init__(s,i): s.id, s.capacity, s.model = i, 90, "X"
cfg = prod.load_config(tid)
prod.add_voyage(tid, cfg, M("DT01"), "2026-11-01", "Jour", "EX01", "F1", "sterile", "Verse", 10)
r = kpi.fleet_kpis(tid, "2026-11-01", "2026-11-02", today=date(2026,11,30)); rows = {x["id"]: x for x in r["rows"]}
assert rows["DT01"]["tonnes"] == 900 and rows["EX01"]["tonnes"] == 900 and rows["DT01"]["tph"] == round(900/36,1)
# Mois sans liste -> toute la flotte, signalé ; borne à aujourd'hui
r = kpi.fleet_kpis(tid, "2026-12-01", "2026-12-31", today=date(2026,12,10))
assert r["fleet"]["mois_sans_plan"] == ["2026-12"] and r["fleet"]["calendrier"] == 3*24*10
print("OK", kpi.month_bounds("2026-02"))
