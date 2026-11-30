import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile, tarfile, sqlite3
from datetime import datetime
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import storage, sauvegarde
from core.db import get_connection
tid = storage.create_tenant("Mine", "mine")
with get_connection(tid) as c:
    c.execute("CREATE TABLE t (x INTEGER)"); c.execute("INSERT INTO t VALUES (42)"); c.commit()
storage.save_tenant_json(tid, "staff.json", [{"name": "A"}])
ok, msg = sauvegarde.run_backup(); assert ok, msg
b = sauvegarde.list_backups(); assert len(b) == 1
p = sauvegarde.path_for(b[0]["name"]); assert p
assert sauvegarde.path_for("../app_database.json") is None and sauvegarde.path_for("x.tar.gz") is None
with tarfile.open(p) as tar:
    names = tar.getnames()
    assert any(n.endswith("app_database.json") for n in names)
    assert any(n.endswith("staff.json") for n in names)
    dbn = [n for n in names if n.endswith(".db")]
    assert dbn, names
    assert not any("backups" in n for n in names)
    d = tempfile.mkdtemp(); tar.extractall(d)
ok_db = False
for n in dbn:
    con = sqlite3.connect(_os.path.join(d, n))
    try:
        ok_db = ok_db or con.execute("SELECT x FROM t").fetchone() == (42,)
    except sqlite3.Error:
        pass
assert ok_db, "base SQLite non restaurable"
assert sauvegarde.last_info()["date"] == datetime.now().strftime("%Y-%m-%d")
# rotation : 14 max
import os, shutil
for i in range(16):
    shutil.copy(p, os.path.join(sauvegarde.backup_dir(), "ge-sauvegarde-2020010%d-0000%02d.tar.gz" % (1 + i // 10, i)))
sauvegarde.run_backup()
assert len(sauvegarde.list_backups()) == sauvegarde.GARDER
# déclenchement quotidien : déjà fait aujourd'hui -> rien
sauvegarde._check_cache["t"] = 0
assert sauvegarde.maybe_daily() is False
print("OK")
