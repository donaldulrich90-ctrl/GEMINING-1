"""Plusieurs processus modifient le registre en même temps : aucune modification ne doit être perdue."""
import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile, multiprocessing as mp
root = tempfile.mkdtemp()


def _stub():
    dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
    conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
    sys.modules["django"] = dj; sys.modules["django.conf"] = conf
    sys.path.insert(0, ROOT)


def worker(i):
    _stub()
    from core import storage
    for k in range(20):
        storage.update_tenant("mine", {"champ_%d_%d" % (i, k): k})
        storage.set_platform_setting("p_%d_%d" % (i, k), k)


if __name__ == "__main__":
    _stub()
    from core import storage
    assert storage.create_tenant("Mine", "mine")
    mp.set_start_method("fork")
    ps = [mp.Process(target=worker, args=(i,)) for i in range(4)]
    [p.start() for p in ps]; [p.join() for p in ps]
    rec = storage.get_tenant_record("mine")
    manquants = [(i, k) for i in range(4) for k in range(20) if rec.get("champ_%d_%d" % (i, k)) != k]
    assert not manquants, "modifications perdues : %d" % len(manquants)
    manquants = [(i, k) for i in range(4) for k in range(20) if storage.get_platform_setting("p_%d_%d" % (i, k)) != k]
    assert not manquants, "réglages perdus : %d" % len(manquants)
    print("OK")
