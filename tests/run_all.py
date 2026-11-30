"""Lance tous les tests (chacun dans son propre processus) : python tests/run_all.py

Les tests métier n'ont pas besoin de Django. test_pages.py (pages complètes)
est lancé seulement si Django est installé (c'est le cas en intégration continue).
"""
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    import django  # noqa: F401
    HAS_DJANGO = True
except ImportError:
    HAS_DJANGO = False

echecs = []
for path in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
    name = os.path.basename(path)
    if name == "test_pages.py" and not HAS_DJANGO:
        print("%-24s ignoré (Django absent)" % name)
        continue
    r = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=600)
    ok = r.returncode == 0
    print("%-24s %s" % (name, "OK" if ok else "ÉCHEC"))
    if not ok:
        echecs.append(name)
        print((r.stdout + r.stderr)[-3000:])
print()
print("Tous les tests sont passés." if not echecs else "Échecs : " + ", ".join(echecs))
sys.exit(1 if echecs else 0)
