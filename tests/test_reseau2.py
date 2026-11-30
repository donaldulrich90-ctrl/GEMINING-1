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
fin = (date.today() + timedelta(days=30)).isoformat()
a = storage.create_tenant("Mine A", "mine-a", plan="standard", subscription_end=fin, type_mine="ciel_ouvert")
b = storage.create_tenant("Mine B", "mine-b", plan="free", subscription_end=fin, type_mine="ciel_ouvert")
st = storage.create_tenant("Sahel Transport", "sahel", plan="sous-traitant", subscription_end=fin, type_mine="ciel_ouvert")
storage.update_tenant(st, {"profil": "sous_traitant"})
assert reseau.famille_du_plan("sous-traitant") == "sous_traitant" and reseau.famille_du_plan("standard") == "mine"
# un sous-traitant ne peut pas inviter
assert not reseau.create_invitation(st)[0]
ok, msg, code = reseau.create_invitation(a, "admin.a"); assert ok and code.startswith("GE-")
assert [i["code"] for i in reseau.list_invitations(a)] == [code] and reseau.list_invitations(b) == []
assert not reseau.accept_invitation(a, code)[0]              # la mine elle-même : refus
ok, msg = reseau.accept_invitation(st, code.lower()); assert ok, msg
assert not reseau.accept_invitation(st, code)[0]             # usage unique
assert reseau.is_child(a, st) and not reseau.is_child(b, st)
assert storage.is_tenant_billing_ok(st)                      # garde son abonnement
storage.update_tenant(a, {"subscription_end": "2020-01-01"}); assert storage.is_tenant_billing_ok(st)
storage.update_tenant(a, {"subscription_end": fin})
# deuxième mine (forfait free : 1 actif)
_, _, c2 = reseau.create_invitation(b); assert reseau.accept_invitation(st, c2)[0]
assert {m["parent"] for m in reseau.mes_mines(st)} == {a, b}
_, _, c3 = reseau.create_invitation(b)
st2 = storage.create_tenant("Autre ST", "autre-st", type_mine="ciel_ouvert"); storage.update_tenant(st2, {"profil": "sous_traitant"})
ok, msg = reseau.accept_invitation(st2, c3); assert not ok and "forfait" in msg      # quota B plein
# expiration
inv = storage.get_platform_setting("invitations_st"); inv[c3]["expire"] = "2020-01-01"; storage.set_platform_setting("invitations_st", inv)
assert not reseau.accept_invitation(st2, c3)[0]
# données : 2 camions, partage partiel avec B
class M:
    def __init__(s, i): s.id, s.capacity, s.model = i, 90, "777"
cfg = prod.load_config(st)
today = date.today().isoformat(); m = today[:7]
prod.add_voyage(st, cfg, M("DT01"), today, "Jour", "", "Fosse A", "sterile", "Verse", 10)
prod.add_voyage(st, cfg, M("DT02"), today, "Jour", "", "Fosse B", "sterile", "Verse", 5)
c = fm.load_config(st); c["tarifs"] = [{"id": "a", "libelle": "Stérile", "base": "tonne_sterile", "prix": 2000}]; fm.save_config(st, c)
assert reseau.set_engins(st, b, ["DT02"])[0]
rb, tb = reseau.consolidation(b, m); ra, ta = reseau.consolidation(a, m)
assert ta["sterile"] == 1350 and tb["sterile"] == 450, (ta, tb)
assert rb[0]["partiel"] and rb[0]["attachement"] == {} and tb["ca"] == 0 and ta["ca"] == 2700000
# suspension par la mine (invité) : n'affecte pas l'accès du sous-traitant
assert reseau.set_active(b, st, False)[0] and storage.is_tenant_billing_ok(st)
assert reseau.consolidation(b, m)[1]["sterile"] == 0 and reseau.usage(b)[0] == 0
assert reseau.detacher(b, st)[0] and not reseau.is_child(b, st) and reseau.is_child(a, st)
# un parrainé ne se détache pas
class UM:
    def __init__(s): s.u = {}
    def get_user(s, n): return s.u.get(n)
    def add_user(s, n, p, r, tenant_id="default"): s.u[n] = 1
ok, _, sp = reseau.create_sous_traitant(a, UM(), "Parrainé", "p.admin", "secret1"); assert ok
assert not reseau.detacher(a, sp)[0]
assert {c["type"] for c in reseau.children(a)} == {"parraine", "invite"}
# le parrainé peut aussi accepter une 2e mine
_, _, c4 = reseau.create_invitation(b); assert reseau.accept_invitation(sp, c4)[0]
assert reseau.revoke_invitation(a, reseau.create_invitation(a)[2])[0]
print("OK")
