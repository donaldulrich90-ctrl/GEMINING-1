"""Sauvegardes automatiques des données (dossier GE_DATA_ROOT, /data en production).

- Une archive .tar.gz par jour, faite automatiquement à la première requête
  après 2 h du matin (aucun réglage serveur nécessaire), ou à la demande depuis
  la console, ou par `python manage.py sauvegarder` (tâche planifiée Coolify).
- Copies COHÉRENTES : les bases SQLite sont copiées avec l'API de sauvegarde de
  SQLite (pas de fichier à moitié écrit), le registre sous son verrou.
- On garde les 14 dernières archives dans /data/backups.

Les archives locales protègent contre une erreur ou une corruption. Contre la
perte du serveur : envoi automatique, chiffré, vers un stockage externe dès que
c'est configuré (voir core/sauvegarde_externe.py), et téléchargement depuis la
console.
"""
import json
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import threading
import time
from datetime import datetime

from . import storage

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

GARDER = 14
HEURE_AUTO = 2
_NAME_RE = re.compile(r"^ge-sauvegarde-\d{8}-\d{6}\.tar\.gz$")
_EXCLUS_EXT = (".lock", ".tmp")
_EXCLUS_NOMS = {"dropbox_token.json"}   # secret de connexion : jamais dans les archives
_check_cache = {"t": 0.0}


def backup_dir():
    d = os.path.join(storage.data_root(), "backups")
    os.makedirs(d, exist_ok=True)
    return d


def _state_path():
    return os.path.join(backup_dir(), "state.json")


def _state():
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(st):
    fd, tmp = tempfile.mkstemp(dir=backup_dir(), prefix=".state.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, _state_path())


def list_backups():
    out = []
    for n in sorted(os.listdir(backup_dir()), reverse=True):
        if _NAME_RE.match(n):
            p = os.path.join(backup_dir(), n)
            out.append({"name": n, "taille_mo": round(os.path.getsize(p) / 1048576, 2),
                        "date": datetime.fromtimestamp(os.path.getmtime(p)).strftime("%d/%m/%Y %H:%M")})
    return out


def path_for(name):
    """Chemin d'une archive existante, ou None (nom strictement contrôlé)."""
    if not name or not _NAME_RE.match(name):
        return None
    p = os.path.join(backup_dir(), name)
    return p if os.path.isfile(p) else None


def _copy_sqlite(src, dst):
    s = sqlite3.connect(src, timeout=30)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def run_backup(externe=True):
    """Fait une archive (et l'envoie hors serveur si c'est configuré).
    Renvoie (ok, message). Une seule à la fois (verrou)."""
    root = storage.data_root()
    bdir = backup_dir()
    lockf = open(os.path.join(bdir, ".backup.lock"), "a+")
    try:
        if _fcntl is not None:
            try:
                _fcntl.flock(lockf.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            except OSError:
                return False, "Une sauvegarde est déjà en cours."
        name = "ge-sauvegarde-%s.tar.gz" % datetime.now().strftime("%Y%m%d-%H%M%S")
        stage = tempfile.mkdtemp(prefix=".stage-", dir=bdir)
        try:
            n = 0
            for dirpath, dirnames, filenames in os.walk(root):
                if os.path.abspath(dirpath).startswith(os.path.abspath(bdir)):
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in dirnames if os.path.abspath(os.path.join(dirpath, d)) != os.path.abspath(bdir)]
                for fn in filenames:
                    if fn.endswith(_EXCLUS_EXT) or fn in _EXCLUS_NOMS or (fn.startswith(".") and fn.endswith(".tmp")):
                        continue
                    src = os.path.join(dirpath, fn)
                    rel = os.path.relpath(src, root)
                    dst = os.path.join(stage, rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    try:
                        if fn.endswith(".db"):
                            _copy_sqlite(src, dst)
                        elif os.path.abspath(src) == os.path.abspath(storage.app_db_path()):
                            with storage.database_lock():
                                shutil.copy2(src, dst)
                        else:
                            shutil.copy2(src, dst)
                        n += 1
                    except (OSError, sqlite3.Error):
                        continue
            tmp = os.path.join(bdir, "." + name + ".tmp")
            with tarfile.open(tmp, "w:gz") as tar:
                tar.add(stage, arcname="data")
            os.replace(tmp, os.path.join(bdir, name))
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        # rotation
        archives = [b["name"] for b in list_backups()]
        for old in archives[GARDER:]:
            try:
                os.remove(os.path.join(bdir, old))
            except OSError:
                pass
        st = _state()
        st.update({"derniere": name, "date": datetime.now().strftime("%Y-%m-%d"),
                   "heure": datetime.now().strftime("%H:%M"), "fichiers": n})
        _save_state(st)
        msg = "Sauvegarde faite : %s (%d fichiers)." % (name, n)
        if externe:
            from . import sauvegarde_externe as ext
            if ext.etat_config()[0]:
                ok_ext, msg_ext = ext.envoyer(os.path.join(bdir, name))
                st = _state()
                st["externe"] = {"date": datetime.now().strftime("%Y-%m-%d"), "heure": datetime.now().strftime("%H:%M"),
                                 "ok": ok_ext, "message": msg_ext, "archive": name}
                _save_state(st)
                msg += " " + msg_ext
        return True, msg
    finally:
        if _fcntl is not None:
            try:
                _fcntl.flock(lockf.fileno(), _fcntl.LOCK_UN)
            except OSError:
                pass
        lockf.close()


def last_info():
    return _state()


def maybe_daily(now=None):
    """Appelée à chaque requête (coût négligeable) : lance la sauvegarde du jour
    en arrière-plan si elle n'est pas faite et qu'il est plus de 2 h."""
    t = time.time()
    if t - _check_cache["t"] < 600:
        return False
    _check_cache["t"] = t
    now = now or datetime.now()
    if now.hour < HEURE_AUTO:
        return False
    if _state().get("date") == now.strftime("%Y-%m-%d"):
        return False
    threading.Thread(target=lambda: _safe_run(), daemon=True).start()
    return True


def _safe_run():
    try:
        run_backup()
    except Exception:
        pass


def lancer_en_arriere_plan():
    """Pour la console : l'envoi externe peut durer plus longtemps qu'une requête."""
    threading.Thread(target=_safe_run, daemon=True).start()
