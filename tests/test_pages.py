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
os.environ.update({"GE_DATA_ROOT": DATA, "GE_SECRET_KEY": "test-only", "GE_DEBUG": "1", "SERVICE_API_KEY": "svc-test",
                   "DJANGO_SETTINGS_MODULE": "good_engineers_os.settings"})

import django  # noqa: E402
django.setup()
from django.test import Client  # noqa: E402
from django.test.utils import setup_test_environment  # noqa: E402

setup_test_environment()
from core import storage, reseau  # noqa: E402
from core.auth import get_user_manager  # noqa: E402
from core.permissions import TABS  # noqa: E402

MDP = "essai-gestionnaire-1"
os.environ["MINE_ADMIN_PASSWORD"] = MDP
um = get_user_manager()  # base vide → un seul compte de démarrage
assert [u["user"] for u in um.users_db] == ["gestionnaire"]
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
login(c, "gestionnaire", MDP)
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

# Dropbox : bouton de connexion → autorisation Dropbox avec « state » ; retour falsifié refusé
os.environ.update({"GE_DROPBOX_APP_KEY": "cle-test", "GE_DROPBOX_APP_SECRET": "secret-test"})
g = Client(); login(g, "gestionnaire", MDP)
assert b"Connecter Dropbox" in g.get("/console/").content
r = g.get("/console/dropbox/connecter")
assert r.status_code == 302 and r["Location"].startswith("https://www.dropbox.com/oauth2/authorize") and "client_id=cle-test" in r["Location"]
r = g.get("/console/dropbox/retour?state=faux&code=x")
assert r.status_code == 302
assert "refusée" in g.get("/console/").content.decode()
c2 = Client(); login(c2, "chef", "motdepasse1")
assert c2.get("/console/dropbox/connecter").status_code in (302, 403) and "dropbox.com" not in c2.get("/console/dropbox/connecter").get("Location", "")

# Hors ligne : service worker + manifeste publics
r = Client().get("/sw.js")
assert r.status_code == 200 and "javascript" in r["Content-Type"] and r["Service-Worker-Allowed"] == "/"
r = Client().get("/manifest.webmanifest")
assert r.status_code == 200 and b"GEMining" in r.content
c = Client(); login(c, "chef", "motdepasse1")
assert b"offline.js" in c.get("/app/dashboard/").content
# Anti double saisie : le même envoi rejoué n'est enregistré qu'une fois
from core import pointage as _pt  # noqa: E402
from datetime import date as _d  # noqa: E402
from core.staff import StaffManager  # noqa: E402
StaffManager(mine).add_employee("Ali T.", "Operateur", "A", "Standard", "MAT-7001")
form = {"action": "manuel", "pin": "7001", "horodatage": "2026-11-30T16:00", "statut": "1",
        "motif": "sortie oubliée", "_ge_idem": "test-cle-unique-0001"}
r1 = c.post("/app/pointage/", form)
r2 = c.post("/app/pointage/", form)
assert r1.status_code == 200 and r2.status_code == 303 and r2["X-GE-Duplicate"] == "1", (r1.status_code, r2.status_code)
n = len([p for p in _pt.load_punches(mine, _d(2026, 11, 30), _d(2026, 11, 30)) if p["pin"] == "7001"])
assert n == 1, n
form["_ge_idem"] = "test-cle-unique-0002"; form["horodatage"] = "2026-11-30T17:00"
assert c.post("/app/pointage/", form).status_code == 200    # nouvelle clé : traité normalement

# API de service « poste » (vue de direction du portail)
from core import production as _prod  # noqa: E402
class _M:
    def __init__(s, i): s.id, s.capacity, s.model = i, 90, "777"
_cfg = _prod.load_config(mine)
_prod.add_voyage(mine, _cfg, _M("DT01"), "2026-12-12", "Jour", "", "Fosse A", "sterile", "Verse", 10)
_prod.add_voyage(mine, _cfg, _M("DT02"), "2026-12-12", "Nuit", "", "Fosse A", "sterile", "Verse", 5)
assert Client().get("/api/service/poste/?tenant=%s&date=2026-12-12" % mine).status_code == 401
H = {"HTTP_X_SERVICE_KEY": "svc-test"}
r = Client().get("/api/service/poste/?tenant=%s&date=2026-12-12&poste=day" % mine, **H)
assert r.status_code == 200, r.content
j = r.json()
assert j["totaux"]["sterile_t"] == 900 and j["totaux"]["voyages"] == 10 and j["engins"][0]["engin"] == "DT01", j
r = Client().get("/api/service/poste/?tenant=%s&date=2026-12-12" % mine, **H)
assert r.json()["totaux"]["sterile_t"] == 1350 and r.json()["poste"] == "journée"
assert Client().get("/api/service/poste/?tenant=%s&date=12/12/2026" % mine, **H).status_code == 400
assert r.json()["programmes"] == []

# Programme de poste (mine) : saisie par la page, puis visible côté portail une fois publié.
c = Client()
login(c, "chef", "motdepasse1")
U = "/app/programme-poste/"
r = c.post(U, {"action": "creer", "date": "2026-12-12", "poste": "Jour", "superviseur": "SAWADOGO"})
assert r.status_code == 302, r.status_code
from core import programme_poste as _pp  # noqa: E402
_pid = _pp.get(mine, "2026-12-12", "Jour")["id"]
for f in ({"categorie": "chargement", "engin": "PE01", "emplacement": "Fosse Nord", "pattern": "P17-239", "materiau": "minerai"},
          {"categorie": "camion", "engin": "DT01", "pelle": "PE01", "destination": "Concasseur"},
          {"categorie": "tir", "pattern": "P20-100", "heure": "12:30"}):
    f.update({"action": "ligne", "pid": _pid, "date": "2026-12-12", "poste": "Jour"})
    assert c.post(U, f).status_code == 302, f
for ui in ("v1", "v2"):
    c.cookies["ge_ui"] = ui
    r = c.get(U + "?date=2026-12-12&poste=Jour")
    assert r.status_code == 200 and b"PE01" in r.content and b"P20-100" in r.content, ui
r = Client().get("/api/service/poste/?tenant=%s&date=2026-12-12&poste=day" % mine, **H)
assert r.json()["programmes"] == [], "brouillon non publié"
assert c.post(U, {"action": "publier", "pid": _pid, "date": "2026-12-12", "poste": "Jour"}).status_code == 302
r = Client().get("/api/service/poste/?tenant=%s&date=2026-12-12&poste=day" % mine, **H)
_pr = r.json()["programmes"]
assert len(_pr) == 1 and _pr[0]["statut"] == "publie" and len(_pr[0]["lignes"]) == 3, _pr
assert c.post(U, {"action": "ligne", "pid": _pid, "date": "2026-12-12", "poste": "Jour", "categorie": "reparation",
                  "engin": "DT02", "panne": "Crevaison", "operateur": "ILBOUDO", "aide": "KIENTEGA", "duree_h": "2"}).status_code == 302
for ui in ("v1", "v2"):
    c.cookies["ge_ui"] = ui
    r = c.get(U + "?date=2026-12-12&poste=Jour")
    assert r.status_code == 200 and "Pannes à traiter".encode() in r.content and b"KIENTEGA" in r.content, ui
_pr = Client().get("/api/service/poste/?tenant=%s&date=2026-12-12&poste=day" % mine, **H).json()["programmes"][0]
assert any(l["categorie"] == "reparation" and l["aide"] == "KIENTEGA" for l in _pr["lignes"]) and "pannes" in _pr

# Heures des engins : contrôle du tableau, création du dumper, taux, droits
import html as _html  # noqa: E402
import re as _re  # noqa: E402
_U = "/app/heures-engins/"
_TAB = "TABLEAU DES HEURES 2025\nMOIS\tADT 101\tTOTAL\nJANVIER\t1234,5\t1234,5\nFEVRIER\t10\t10"
c = Client(); login(c, "chef", "motdepasse1")
for ui in ("v1", "v2"):
    c.cookies["ge_ui"] = ui
    r = c.post(_U, {"action": "analyser", "texte": _TAB})
    assert r.status_code == 200 and b'id="he-apercu"' in r.content, ui
_d = _html.unescape(_re.search(r'name="donnees" value="([^"]*)"', r.content.decode()).group(1))
r = c.post(_U, {"action": "enregistrer", "donnees": _d, "source": "essai", "creer": "1", "nom_1": "ADT 101", "capacite_1": "40"})
from core.fleet import FleetManager as _FH  # noqa: E402
assert r.status_code == 200 and _FH(mine).get("ADT 101").capacity == 40 and "Dumpers créés".encode() in r.content
r = c.post(_U, {"action": "taux", "annee": "2025", "devise": "USD", "ligne": "1", "nom_1": "ADT 101", "taux_1": "100"})
_t = _re.sub(r"[\s\u00a0\u202f]", "", r.content.decode())
assert "124450$" in _t and "1244,5" in _t, "heures × taux"
assert "indiquez-la" in c.post(_U, {"action": "analyser", "texte": "MOIS\tADT 1\nMARS\t3"}).content.decode()
assert "volet forage" in c.post(_U, {"action": "analyser", "texte": "METRAGE 2025\nMOIS\tDR01\nMARS\t3"}).content.decode()
assert c.post(_U, {"action": "enregistrer", "donnees": "{"}).status_code == 200
c2 = Client(); login(c2, "st.admin", "motdepasse1")
assert "ADT 101" not in c2.get(_U + "?annee=2025").content.decode(), "cloisonné par entreprise"
_FH(mine).remove_machine("ADT 101")

# Maintenance : anomalies signalées par le Prestart (Prestart simulé, sans réseau)
from core import prestart as _ps  # noqa: E402
from core.fleet import FleetManager as _FM  # noqa: E402
_FM(mine).add_machine("DT-12", "777E", "Dumper", 90)
_FID = "aaaaaaaa-0001"
_ouverts = [{"id": _FID, "type": "engin", "equipement": "DT-12", "operateur": "Kaboré", "date": "2026-12-13", "shift": "Jour",
             "statut": "INAPTE", "site_nom": "Fosse Nord", "points_nc": [{"titre": "Freins", "critique": True, "defaut": "Pédale molle"}],
             "pec_le": None, "pec_par": None, "pec_note": None, "impression": "https://prestart.faeststore.com/imprimer?t=x",
             "engin": {"numero": "DT-12", "categorie": "engin", "modele": "777E"}}]
def _faux_prestart(chemin, params=None, corps=None, http=None, delai=4):
    if corps is None:
        return 200, {"ouverts": [dict(f) for f in _ouverts]}
    f = next((o for o in _ouverts if chemin == "/api/service/fiches/%s/%s" % (o["id"], chemin.rsplit("/", 1)[-1])), None)
    if not f:
        return 404, {"erreur": "Fiche introuvable ou déjà traitée"}
    if chemin.endswith("/pec"):
        f.update(pec_le="2026-12-13T08:15:00", pec_par=corps["par"], pec_note=corps["note"])
    else:
        _ouverts.remove(f)
    return 200, {"ok": True}
_ps._appel = _faux_prestart
c = Client(); login(c, "chef", "motdepasse1")
for ui in ("v1", "v2"):
    c.cookies["ge_ui"] = ui
    r = c.get("/app/maintenance/")
    assert r.status_code == 200 and "Anomalies signalées par le Prestart (1)".encode() in r.content, ui
    assert b'<option value="DT-12" selected>' in r.content and b"Prendre en charge" in r.content and "Pédale molle".encode() in r.content, ui
r = c.post("/app/maintenance/", {"action": "prestart_pec", "fiche_id": _FID, "par": "Ouattara", "machine_id": "DT-12", "panne": "1",
                                 "date": "2026-12-14", "note": ""})
assert r.status_code == 200 and "DT-12 déclaré en panne".encode() in r.content and "Pris en charge par Ouattara".encode() in r.content, r.content[-800:]
assert _FM(mine).get("DT-12").status == "Panne"
r = c.post("/app/maintenance/", {"action": "prestart_repare", "fiche_id": _FID, "par": "Ouattara", "note": "Purge faite"})
assert r.status_code == 200 and "réparé et remis en service".encode() in r.content and "Aucune anomalie en attente".encode() in r.content
assert _FM(mine).get("DT-12").status == "Active"
r = c.post("/app/maintenance/", {"action": "prestart_repare", "fiche_id": _FID, "par": "Ouattara"})
assert r.status_code == 200 and "Prestart : Défaut introuvable ou déjà réparé.".encode() in r.content

if erreurs:
    print("\n".join(erreurs))
    sys.exit(1)
print("OK (%d pages × 2 comptes × 2 interfaces)" % len(slugs))
