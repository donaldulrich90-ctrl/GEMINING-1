import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date, datetime
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root, BASE_DIR=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import pointage as pt
from core.staff import StaffManager
tid = "essai"
sm = StaffManager(tid)
assert sm.get_active_staff() == []          # plus d'employés fictifs à la création
for name, mat, shift in [("Moussa K.", "MAT-1001", "3x8"), ("Jean O.", "MAT-1002", "3x8"), ("Fatou D.", "MAT-3001", "Standard")]:
    assert sm.add_employee(name, "Operateur", "A", shift, mat)
staff = sm.get_active_staff()
pins = pt.pin_map(staff); assert "1001" in pins, pins.keys()
ok, m = sm.set_pin("MAT-1002", "1001"); assert not ok, m
ok, m = sm.set_pin("MAT-1002", "7"); assert ok, m
# pointeuse inconnue -> attente
body = "1001\t2026-11-30 06:02:11\t0\t1\t0\t0\n1001\t2026-11-30 14:05:40\t1\t1\t0\t0\n7\t2026-11-29 18:01:00\t255\t1\n7\t2026-11-30 06:03:00\t255\t1\n999\t2026-11-30 07:00:00\t0\t1\ngarbage line\n"
pt.hold_unknown("CKJA2001", "1.2.3.4", body)
assert pt.device_tenant("CKJA2001") is None
ok, msg = pt.add_device(tid, "ckja2001", "Base vie", "admin"); assert ok and "5 pointage" in msg, msg
assert pt.device_tenant("CKJA2001") == tid
ok, msg = pt.add_device("autre", "CKJA2001"); assert not ok
# doublons ignorés
assert pt.ingest_attlog(tid, "CKJA2001", body) == 0
pt.ingest_operlog(tid, "CKJA2001", "USER PIN=999\tName=Inconnu X\tPri=0\nFP PIN=999\tFID=1\tTMP=AAAA\n")
staff = StaffManager(tid).get_active_staff()
rows, inc = pt.journee(tid, staff, date(2026, 11, 30), now=datetime(2026, 12, 1, 8))
r = {x["emp"].matricule: x for x in rows}
assert r["MAT-1001"]["heures"] == 8.06 and r["MAT-1001"]["statut"] == "Complet", r["MAT-1001"]
assert r["MAT-1001"]["verif"] == "Empreinte"
assert r["MAT-1002"]["n"] == 0 and r["MAT-1002"]["statut"] == "Absent"  # nuit du 29 → compté le 29
rows29, _ = pt.journee(tid, staff, date(2026, 11, 29), now=datetime(2026, 12, 1, 8))
r29 = {x["emp"].matricule: x for x in rows29}
assert r29["MAT-1002"]["heures"] == 12.03 and r29["MAT-1002"]["statut"] == "Complet", r29["MAT-1002"]
assert inc and inc[0]["pin"] == "999" and inc[0]["nom"] == "Inconnu X", inc
# entrée seule -> incomplet, pas d'heures
pt.ingest_attlog(tid, "CKJA2001", "3001\t2026-11-30 07:40:00\t0\t1\n")
rows, _ = pt.journee(tid, staff, date(2026, 11, 30), now=datetime(2026, 12, 1, 8))
f = {x["emp"].matricule: x for x in rows}["MAT-3001"]
assert f["statut"] == "Pointage incomplet" and f["heures"] is None, f
rows, _ = pt.journee(tid, staff, date(2026, 11, 30), now=datetime(2026, 11, 30, 9))
assert {x["emp"].matricule: x for x in rows}["MAT-3001"]["statut"] == "Présent"
# retard
pt.save_config(tid, {"horaires": {"Standard": "07:30"}, "tolerance_min": 5})
rows, _ = pt.journee(tid, staff, date(2026, 11, 30), now=datetime(2026, 12, 1, 8))
assert {x["emp"].matricule: x for x in rows}["MAT-3001"]["retard"] == 10
# manuel
ok, m = pt.add_manual(tid, "3001", "2026-11-30T16:00", "1", "", "admin"); assert not ok
ok, m = pt.add_manual(tid, "3001", "2026-11-30T16:00", "1", "sortie oubliée", "admin"); assert ok
rows, _ = pt.journee(tid, staff, date(2026, 11, 30), now=datetime(2026, 12, 1, 8))
f = {x["emp"].matricule: x for x in rows}["MAT-3001"]
assert f["heures"] == 8.33 and f["manuel"], f
rec = pt.recap(tid, staff, date(2026, 11, 29), date(2026, 12, 5))
rr = {x["emp"].matricule: x for x in rec}
assert rr["MAT-1001"]["heures"] == 8.06 and rr["MAT-1002"]["heures"] == 12.03
# pas de gabarit stocké
import sqlite3, os
from core.db import get_connection
with get_connection(tid) as c:
    assert all("TMP" not in (row["nom"] or "") for row in c.execute("SELECT * FROM pointeuse_users"))
print("OK")
