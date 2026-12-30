"""Heures des engins : lecture du tableau, reprise d'historique, contrat à l'heure (chiffres fictifs)."""
import io
import os
import sys
import tempfile

import types  # noqa: E402

dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=tempfile.mkdtemp())
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import heures_engins as he  # noqa: E402
from core.db import get_connection  # noqa: E402
from core.fleet import FleetManager  # noqa: E402

T = "essai"
L = [
    ["TABLEAU DES METRAGES 2025", None, None, None, None, "TABLEAU DES HEURES ANNUELLE JANVIER 2025 A DECEMBRE 2025"],
    [],
    ["MOIS", "DR01", "TOTAL", None, None, "MOIS", "ADT 101", "ADT 102", "ADT 103", "TOTAL"],
    ["JANVIER", 5000, 5000, None, None, "DECEMBRE", 20.5, None, None, 20.5],
    ["FEVRIER", 10, 10, None, None, "JANVIER", 100, "50,5", None, 150.5],
    ["TOTAL", 5010, 5010, None, None, "FÉVRIER", 200, "abc", 0, 200],
    [None, None, None, None, None, "TOTAL", 320.5, 50.5, 0, 300],
]
blocs, ignores = he.analyser([L])
assert ignores == 1 and len(blocs) == 1, "le métrage est ignoré"
b = blocs[0]
assert b["annee"] == 2025 and b["valeurs"] == {("ADT 101", "2024-12"): 20.5, ("ADT 101", "2025-01"): 100.0, ("ADT 102", "2025-01"): 50.5, ("ADT 101", "2025-02"): 200.0}, b["valeurs"]
assert len(b["alertes"]) == 3, b["alertes"]  # décembre avant janvier, valeur illisible, total faux
# Collé depuis Excel, sans titre : l'année est demandée.
txt = "MOIS\tADT101\nMARS\t30"
assert he.analyser(he.lire_texte(txt))[0][0]["annee"] is None
assert he.analyser(he.lire_texte(txt), 2026)[0][0]["valeurs"] == {("ADT101", "2026-03"): 30.0}
assert he.norm("ADT-101") == he.norm("adt 101") and he.norm("ADT 10") != he.norm("ADT 1")
try:
    import openpyxl
    wb = openpyxl.Workbook()
    for r in L:
        wb.active.append(r)
    f = io.BytesIO(); wb.save(f)
    assert he.analyser(he.lire_xlsx(f.getvalue()))[0][0]["valeurs"] == b["valeurs"]
    try:
        he.lire_xlsx(b"pas un fichier excel"); raise AssertionError("fichier illisible accepté")
    except ValueError:
        pass
except ImportError:
    print("openpyxl absent : lecture .xlsx non testée")

# ── Reprise : la flotte existante est reconnue, ses compteurs ne bougent pas ──
FleetManager(T).add_machine("ADT-101", "A40", "Dumper", 40, 90)
ap = he.apercu(T, blocs)
assert [(e["id"], e["existe"], e["cocher"]) for e in ap["engins"]] == [("ADT-101", True, False), ("ADT 102", False, True)], ap["engins"]
import json  # noqa: E402
d = json.loads(ap["donnees"])
for mauvais in ([], "x", [["A", "2025-13", 1]], [["A", "2099-01", 1]], [["A", "2025-01", -1]], [["A", "2025-01", "5"]], [["", "2025-01", 5]], [["A", "2025-01"]]):
    assert not he.enregistrer(T, mauvais, {}, FleetManager(T), "f", "x")[0], mauvais
ok, msg = he.enregistrer(T, d, {"ADT 102": {"modele": "A40", "capacite": 40}, "PIRATE": {}}, FleetManager(T), "f.xlsx", "chef")
assert ok, msg
fl = {m.id: m for m in FleetManager(T).machines}
assert set(fl) == {"ADT-101", "ADT 102"}, "seuls les engins du tableau sont créés"
assert fl["ADT 102"].hourly_rate == 0 and fl["ADT 102"].type == "Dumper" and fl["ADT 102"].capacity == 40
assert fl["ADT-101"].engine_hours == 0 and fl["ADT-101"].h_mois == 0 and fl["ADT-101"].hourly_rate == 90
with get_connection(T) as c:
    assert c.execute("SELECT COUNT(*) FROM manual_entries").fetchone()[0] == 0, "aucun poste inventé"
s = he.synthese(T, 2025)
assert s["total"] == 350.5 and s["ca"] is None and s["sans_taux"] == 350.5 and s["repris"]
assert he.annees_disponibles(T) == [2025, 2024] and he.synthese(T, 2024)["total"] == 20.5

# ── Contrat à l'heure : par engin et par année ──
he.enregistrer_taux(T, 2025, {"ADT-101": 100.0, "ADT 102": None}, "USD")
s = he.synthese(T, 2025)
assert s["ca"] == 30000 and s["sans_taux"] == 50.5 and he.synthese(T, 2024)["ca"] is None
he.enregistrer(T, d, {}, FleetManager(T), "f.xlsx", "chef")
assert he.synthese(T, 2025)["ca"] == 30000, "recharger garde les taux"

# ── Un mois saisi par poste ne compte pas deux fois ──
with get_connection(T) as c:
    c.execute("INSERT INTO manual_entries (machine_id, shift, entry_date, hours_worked) VALUES ('ADT-101','Jour','2025-01-10',12)")
    c.execute("INSERT INTO manual_entries (machine_id, shift, entry_date, hours_worked) VALUES ('ADT-101','Jour','2026-01-10',8)")
assert he.apercu(T, blocs)["conflits"] == ["ADT-101 2025-01"]
assert he.synthese(T, 2025)["total"] == 262.5, "les saisies priment"
he.enregistrer(T, d, {}, FleetManager(T), "f.xlsx", "chef", priorite=True)
assert he.synthese(T, 2025)["total"] == 350.5, "total du fichier choisi"
s = he.synthese(T, 2026)
assert s["total"] == 8 and s["comp_prec"] == 150.5 and s["comp_ecart"] == -142.5
assert he.supprimer_annee(T, 2025) == 3 and he.synthese(T, 2025)["total"] == 12
assert he.synthese("autre", 2025)["total"] == 0, "cloisonné par entreprise"
print("OK")
