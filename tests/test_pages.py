"""Test de fumée : chaque page s'affiche sans erreur, ancienne et nouvelle interface.

Nécessite Django (lancé en intégration continue). Données dans un dossier temporaire :
aucune donnée réelle n'est touchée.
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DATA = tempfile.mkdtemp()
os.environ.update({"GE_DATA_ROOT": DATA, "GE_SECRET_KEY": "test-only", "GE_DEBUG": "1",
                   "DJANGO_SETTINGS_MODULE": "good_engineers_os.settings"})

import django  # noqa: E402
django.setup()
from django.test import Client  # noqa: E402
from django.test.utils import setup_test_environment  # noqa: E402

setup_test_environment()
from core import storage, reseau  # noqa: E402
from core.auth import get_user_manager  # noqa: E402
from core.permissions import TABS  # noqa: E402

um = get_user_manager()  # base vide → comptes de démarrage
mine = storage.create_tenant("Mine Test", "mine-test", type_mine="ciel_ouvert")
storage.update_tenant(mine, {"profil": "mine"})
um.add_user("chef", "motdepasse1", "Administrateur", tenant_id=mine)
st = storage.create_tenant("ST Test", "st-test", plan="sous-traitant", type_mine="ciel_ouvert")
storage.update_tenant(st, {"profil": "sous_traitant"})
um = get_user_manager()
um.add_user("st.admin", "motdepasse1", "Administrateur", tenant_id=st)


def login(c, u, p):
    r = c.post("/login/", {"username": u, "password": p})
    assert r.status_code in (301, 302), (u, r.status_code)


erreurs = []
slugs = [t[3] for t in TABS]
for ui in ("v1", "v2"):
    for user in ("chef", "st.admin"):
        c = Client()
        c.cookies["ge_ui"] = ui
        login(c, user, "motdepasse1")
        for slug in slugs:
            url = "/app/dashboard/" if slug == "dashboard" else "/app/%s/" % slug
            try:
                r = c.get(url)
                if r.status_code not in (200, 403):
                    erreurs.append("%s %s %s → %s" % (ui, user, url, r.status_code))
            except Exception as e:  # erreur de gabarit ou de vue
                erreurs.append("%s %s %s → %s: %s" % (ui, user, url, type(e).__name__, e))

# Console (Gestionnaire, compte de démarrage) + sauvegarde
c = Client()
login(c, "gestionnaire", "ge-plateforme")
for url in ("/console/",):
    r = c.get(url)
    if r.status_code != 200:
        erreurs.append("console %s → %s" % (url, r.status_code))
r = c.post("/console/", {"action": "sauvegarder"})
assert r.status_code == 200
from core import sauvegarde  # noqa: E402
import time  # noqa: E402
for _ in range(60):          # la sauvegarde tourne en arrière-plan
    b = sauvegarde.list_backups()
    if b:
        break
    time.sleep(0.5)
assert b, "aucune sauvegarde créée"
r = c.get("/console/sauvegarde/%s" % b[0]["name"])
assert r.status_code == 200
assert Client().get("/console/sauvegarde/%s" % b[0]["name"]).status_code in (301, 302)  # non connecté

# Pointeuse : poignée de main + envoi de pointages
from core import pointage  # noqa: E402
pointage.add_device(mine, "TESTSN01", "Test")
r = Client().get("/iclock/cdata?SN=TESTSN01&options=all")
assert r.status_code == 200 and b"ATTLOGStamp" in r.content
r = Client().post("/iclock/cdata?SN=TESTSN01&table=ATTLOG", data="1\t2026-11-30 07:00:00\t0\t1\n",
                  content_type="text/plain")
assert r.status_code == 200 and r.content.startswith(b"OK"), r.content

# Invitation de bout en bout
ok, _, code = reseau.create_invitation(mine)
c = Client(); login(c, "st.admin", "motdepasse1")
c.post("/app/reseau/", {"action": "accept", "code": code})
assert reseau.is_child(mine, st)

if erreurs:
    print("\n".join(erreurs))
    sys.exit(1)
print("OK (%d pages × 2 comptes × 2 interfaces)" % len(slugs))
