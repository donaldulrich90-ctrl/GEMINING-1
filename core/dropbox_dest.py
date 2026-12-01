"""Destination Dropbox pour les sauvegardes chiffrées (alternative à S3/Backblaze).

Mise en place (une fois) :
  1. dropbox.com/developers/apps › Create app › « Scoped access » › « App folder »
     (l'application ne voit QUE son dossier « Applications/<nom> », pas le reste
     du Dropbox). Onglet Permissions : files.content.write, files.content.read,
     files.metadata.read. Onglet Settings › Redirect URIs :
     https://<domaine>/console/dropbox/retour
  2. Coolify : GE_DROPBOX_APP_KEY, GE_DROPBOX_APP_SECRET (+ GE_BACKUP_PASSPHRASE).
  3. Console › Sauvegardes › « Connecter Dropbox » (autorisation OAuth).
Le jeton de rafraîchissement est gardé dans DATA_ROOT/dropbox_token.json
(droits 600, exclu des archives de sauvegarde).
"""
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import requests

AUTH_URL = "https://www.dropbox.com/oauth2/authorize"
TOKEN_URL = "https://api.dropboxapi.com/oauth2/token"
API = "https://api.dropboxapi.com/2"
CONTENT = "https://content.dropboxapi.com/2"
TOKEN_FILE = "dropbox_token.json"
FOLDER = "/gemining"
CHUNK = 64 * 1024 * 1024          # envoi par morceaux au-delà de 140 Mo (limite d'un envoi simple : 150 Mo)
_access = {"token": None, "exp": 0.0}


def _root():
    from . import storage
    return storage.data_root()


def app_creds():
    return (os.environ.get("GE_DROPBOX_APP_KEY") or "").strip(), (os.environ.get("GE_DROPBOX_APP_SECRET") or "").strip()


def _token_path():
    return os.path.join(_root(), TOKEN_FILE)


def load_token():
    try:
        with open(_token_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_token(d):
    p = _token_path()
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def disconnect():
    tok = load_token()
    if tok:
        try:
            requests.post(API + "/auth/token/revoke", headers={"Authorization": "Bearer " + _access_token()}, timeout=15)
        except Exception:
            pass
    try:
        os.remove(_token_path())
    except OSError:
        pass
    _access.update(token=None, exp=0.0)


def configured():
    k, s = app_creds()
    return bool(k and s)


def connected():
    return configured() and bool((load_token() or {}).get("refresh_token"))


def authorize_url(redirect_uri):
    """Renvoie (url, state) ; state est à garder en session pour le retour."""
    key, _ = app_creds()
    state = secrets.token_urlsafe(24)
    q = {"client_id": key, "response_type": "code", "token_access_type": "offline",
         "redirect_uri": redirect_uri, "state": state}
    return AUTH_URL + "?" + urlencode(q), state


def finish(code, redirect_uri):
    """Échange le code contre un jeton de rafraîchissement. (ok, message)"""
    key, secret = app_creds()
    try:
        r = requests.post(TOKEN_URL, data={"code": code, "grant_type": "authorization_code",
                                           "redirect_uri": redirect_uri}, auth=(key, secret), timeout=20)
        d = r.json()
    except Exception as e:
        return False, "Dropbox injoignable : %s" % e
    if r.status_code != 200 or not d.get("refresh_token"):
        return False, "Dropbox a refusé l'autorisation : %s" % (d.get("error_description") or d.get("error") or r.status_code)
    email = ""
    try:
        a = requests.post(API + "/users/get_current_account", headers={"Authorization": "Bearer " + d["access_token"]}, timeout=15).json()
        email = a.get("email", "")
    except Exception:
        pass
    _save_token({"refresh_token": d["refresh_token"], "account_id": d.get("account_id", ""), "email": email,
                 "connecte_le": datetime.now().strftime("%Y-%m-%d %H:%M")})
    _access.update(token=d.get("access_token"), exp=time.time() + int(d.get("expires_in", 14400)) - 120)
    return True, "Dropbox connecté%s." % (" (" + email + ")" if email else "")


def _access_token():
    if _access["token"] and time.time() < _access["exp"]:
        return _access["token"]
    tok = load_token() or {}
    key, secret = app_creds()
    r = requests.post(TOKEN_URL, data={"grant_type": "refresh_token", "refresh_token": tok.get("refresh_token", "")},
                      auth=(key, secret), timeout=20)
    d = r.json()
    if r.status_code != 200 or not d.get("access_token"):
        raise RuntimeError("jeton Dropbox refusé (%s) : reconnectez Dropbox dans la console" % (d.get("error_description") or d.get("error") or r.status_code))
    _access.update(token=d["access_token"], exp=time.time() + int(d.get("expires_in", 14400)) - 120)
    return _access["token"]


def _api(path, payload):
    r = requests.post(API + path, headers={"Authorization": "Bearer " + _access_token(), "Content-Type": "application/json"},
                      data=json.dumps(payload), timeout=60)
    if r.status_code >= 400:
        raise RuntimeError("Dropbox %s : %s" % (path, r.text[:200]))
    return r.json()


def _content(path, arg, data):
    r = requests.post(CONTENT + path, headers={"Authorization": "Bearer " + _access_token(),
                                               "Dropbox-API-Arg": json.dumps(arg),
                                               "Content-Type": "application/octet-stream"},
                      data=data, timeout=300)
    if r.status_code >= 400:
        raise RuntimeError("Dropbox %s : %s" % (path, r.text[:200]))
    return r.json() if r.content else {}


def upload(local_path):
    """Envoie le fichier dans /gemining/ du dossier de l'application. Renvoie le chemin Dropbox."""
    dest = FOLDER + "/" + os.path.basename(local_path)
    size = os.path.getsize(local_path)
    commit = {"path": dest, "mode": "overwrite", "mute": True}
    with open(local_path, "rb") as f:
        if size <= 140 * 1024 * 1024:
            _content("/files/upload", commit, f.read())
        else:   # gros fichier : session d'envoi par morceaux de 64 Mo
            first = f.read(CHUNK)
            sid = _content("/files/upload_session/start", {"close": False}, first)["session_id"]
            off = len(first)
            while True:
                chunk = f.read(CHUNK)
                if off + len(chunk) >= size:
                    _content("/files/upload_session/finish",
                             {"cursor": {"session_id": sid, "offset": off}, "commit": commit}, chunk)
                    break
                _content("/files/upload_session/append_v2",
                         {"cursor": {"session_id": sid, "offset": off}, "close": False}, chunk)
                off += len(chunk)
    meta = _api("/files/get_metadata", {"path": dest})
    if int(meta.get("size", -1)) != size:
        raise RuntimeError("taille différente sur Dropbox")
    return dest


def purge(garder_jours):
    limite = datetime.now(timezone.utc) - timedelta(days=garder_jours)
    n = 0
    try:
        res = _api("/files/list_folder", {"path": FOLDER})
    except RuntimeError:
        return 0
    while True:
        for e in res.get("entries", []):
            if e.get(".tag") == "file" and e["name"].endswith(".gebk"):
                try:
                    t = datetime.strptime(e["server_modified"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                except (KeyError, ValueError):
                    continue
                if t < limite:
                    _api("/files/delete_v2", {"path": e["path_lower"]})
                    n += 1
        if not res.get("has_more"):
            return n
        res = _api("/files/list_folder/continue", {"cursor": res["cursor"]})
