import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile
from datetime import date, timedelta
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import storage, reseau, production as prod, finance_mine as fm
from core.permissions import authorized_tabs
class UM:
    def __init__(s): s.u = {}
    def get_user(s, n): return s.u.get(n.lower())
    def add_user(s, n, p, r, tenant_id="default"): s.u[n.lower()] = {"user": n, "role": r, "tenant_id": tenant_id}; return True
um = UM()
fin = (date.today() + timedelta(days=30)).isoformat()
mine = storage.create_tenant("Mine Bomboré", "bombore", subscription_end=fin, type_mine="ciel_ouvert")
autre = storage.create_tenant("Autre mine", "autre", type_mine="ciel_ouvert")
ok, msg, st = reseau.create_sous_traitant(mine, um, "Transports Sahel", "sahel.admin", "secret1", activite="Chargement-transport")
print(ok, msg, st)
assert ok and st and um.get_user("sahel.admin")["tenant_id"] == st
assert reseau.create_sous_traitant(mine, um, "X", "sahel.admin", "secret1")[0] is False      # identifiant pris
assert reseau.create_sous_traitant(mine, um, "X", "x.admin", "123")[0] is False             # mot de passe court
assert reseau.create_sous_traitant(st, um, "Y", "y.admin", "secret1")[0] is False           # un sous-traitant ne rattache pas
rec = storage.get_tenant_record(st)
assert rec["parent_tid"] == mine and rec["profil"] == "sous_traitant" and rec["type_mine"] == "ciel_ouvert" and rec["sponsored"]
assert storage.tenant_profil(st) == "sous_traitant" and storage.tenant_profil(mine) == "mine" and storage.tenant_parent(st) == mine
assert fm.load_config(st)["mode"] == "sous_traitant"
# Abonnement parrainé
assert storage.is_tenant_billing_ok(st)
storage.update_tenant(mine, {"subscription_end": "2020-01-01"}); assert not storage.is_tenant_billing_ok(st)
storage.update_tenant(mine, {"subscription_end": fin}); assert storage.is_tenant_billing_ok(st)
assert reseau.set_active(mine, st, False)[0] and not storage.is_tenant_billing_ok(st)
assert not reseau.set_active(autre, st, True)[0]       # une autre mine ne peut pas agir
reseau.set_active(mine, st, True)
# Cloisonnement : seule la mine parente voit le sous-traitant
assert [c["id"] for c in reseau.children(mine)] == [st] and reseau.children(autre) == [] and reseau.children(st) == []
assert reseau.is_child(mine, st) and not reseau.is_child(autre, st) and not reseau.is_child(st, mine)
# Données saisies par le sous-traitant -> visibles par la mine
class M:
    def __init__(s): s.id, s.capacity, s.model = "DT01", 90, "777"
cfg = prod.load_config(st)
m = date.today().strftime("%Y-%m")
prod.add_voyage(st, cfg, M(), date.today().isoformat(), "Jour", "", "Fosse", "sterile", "Verse", 10)
c = fm.load_config(st); c["tarifs"] = [{"id": "a", "libelle": "Stérile", "base": "tonne_sterile", "prix": 2000, "client": "Bomboré"}]; fm.save_config(st, c)
rows, tot = reseau.consolidation(mine, m)
print(tot, rows[0]["attachement"]["ca"])
assert tot["sterile"] == 900 and tot["ca"] == 1800000 and rows[0]["name"] == "Transports Sahel"
assert reseau.consolidation(autre, m)[0] == []
# Onglets : usine et réseau masqués pour le sous-traitant
u = {"role": "Administrateur", "permissions": {"dashboard": True, "cycles": True, "finance": True}}
tabs = lambda prof: [t["slug"] for t in authorized_tabs(u, "ciel_ouvert", prof)]
assert "usine" in tabs("mine") and "reseau" in tabs("mine")
assert "usine" not in tabs("sous_traitant") and "reseau" in tabs("sous_traitant") and "production" in tabs("sous_traitant")
# Quota par forfait (standard = 3 actifs) et ajustement par entreprise
assert reseau.usage(mine) == (1, 3)
for i in range(2):
    assert reseau.create_sous_traitant(mine, um, "ST%d" % i, "st%d.admin" % i, "secret1")[0]
ok, msg, _ = reseau.create_sous_traitant(mine, um, "ST9", "st9.admin", "secret1"); print(msg)
assert not ok and reseau.usage(mine) == (3, 3)
assert reseau.set_active(mine, st, False)[0] and reseau.usage(mine) == (2, 3)
assert reseau.create_sous_traitant(mine, um, "ST4", "st4.admin", "secret1")[0]          # place libérée
ok, msg = reseau.set_active(mine, st, True); print(msg); assert not ok                     # réactivation refusée : plein
storage.update_tenant(mine, {"plan": "premium"}); assert reseau.quota(mine) is None and reseau.set_active(mine, st, True)[0]
storage.update_tenant(mine, {"plan": "standard", "max_sous_traitants": "5"}); assert reseau.quota(mine) == 5
storage.update_tenant(mine, {"max_sous_traitants": "-1"}); assert reseau.quota(mine) is None
storage.update_tenant(mine, {"max_sous_traitants": ""}); assert reseau.quota(mine) == 3
storage.update_tenant(mine, {"plan": "free"}); assert reseau.quota(mine) == 1
# Forfaits paramétrables
assert [f["plan"] for f in reseau.forfaits("mine")] == ["free", "standard", "premium"]
ok, msg = reseau.save_forfaits([{"plan": "Free", "quota": "2"}, {"plan": "standard", "quota": "10"}, {"plan": "premium", "quota": ""}, {"plan": "entreprise", "quota": "-1"}, {"plan": "", "quota": "4"}, {"plan": "st-pro", "famille": "sous_traitant", "quota": "9"}])
assert ok, msg
assert [(f["plan"], f["quota"]) for f in reseau.forfaits("mine")] == [("free", 2), ("standard", 10), ("premium", None), ("entreprise", None)]
assert [(f["plan"], f["quota"]) for f in reseau.forfaits("sous_traitant")] == [("st-pro", 0)]
assert not reseau.save_forfaits([{"plan": "free", "quota": "1"}])[0]   # famille sous-traitant obligatoire
assert reseau.quota(mine) == 2                       # mine au forfait free, quota paramétré
storage.update_tenant(mine, {"plan": "inconnu"}); assert reseau.quota(mine) == 2   # forfait inconnu : le plus restrictif
assert not reseau.save_forfaits([{"plan": "x", "quota": "abc"}])[0]
assert not reseau.save_forfaits([{"plan": "", "quota": "1"}])[0]
print("OK")
