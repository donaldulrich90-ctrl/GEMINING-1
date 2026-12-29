"""Premier compte et récupération d'accès : aucun mot de passe connu d'avance."""
import contextlib
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for k in ("MINE_ADMIN_PASSWORD", "RESET_MINE_ADMIN", "MINE_ADMIN_USERNAME"):
    os.environ.pop(k, None)
os.environ["GE_DATA_ROOT"] = tempfile.mkdtemp()
try:
    import django
except ImportError:
    print("OK (non testé : Django absent)")
    sys.exit(0)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "good_engineers_os.settings")
os.environ.setdefault("GE_SECRET_KEY", "essai-local-uniquement")
django.setup()
from django.core.management import call_command  # noqa: E402
from core.auth import get_user_manager  # noqa: E402

out = io.StringIO()
with contextlib.redirect_stdout(out):
    um = get_user_manager()
assert [u["user"] for u in um.users_db] == ["gestionnaire"], um.users_db
mdp = out.getvalue().split("provisoire : ")[1].split(" ")[0]
assert len(mdp) >= 20 and um.verify_login("gestionnaire", mdp)
out = io.StringIO()
with contextlib.redirect_stdout(out):
    assert get_user_manager().verify_login("gestionnaire", mdp), "le mot de passe ne change pas au redémarrage"
assert out.getvalue() == "", "affiché une seule fois"



def lancer(**env):
    os.environ.update(env)
    o = io.StringIO()
    call_command("recuperer_admin", stdout=o)
    for k in env:
        os.environ.pop(k)
    return o.getvalue()


connecte = lambda p: bool(get_user_manager().verify_login("gestionnaire", p))  # noqa: E731
assert lancer() == "" and connecte(mdp), "sans variable, rien ne change"
assert "rien n'est modifié" in lancer(RESET_MINE_ADMIN="1") and connecte(mdp)
assert "trop court" in lancer(RESET_MINE_ADMIN="court") and connecte(mdp)
assert lancer(RESET_MINE_ADMIN="off") == "" and connecte(mdp)
assert "réinitialisé" in lancer(RESET_MINE_ADMIN="nouveau-mot-de-passe") and connecte("nouveau-mot-de-passe") and not connecte(mdp)
print("OK")
