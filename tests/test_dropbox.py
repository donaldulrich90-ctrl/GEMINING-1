"""Destination Dropbox : autorisation, rafraîchissement du jeton, envoi simple et par morceaux, purge."""
import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile, os, json, stat
from datetime import datetime, timedelta, timezone
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
for k in list(os.environ):
    if k.startswith("GE_BACKUP") or k.startswith("GE_DROPBOX"): del os.environ[k]
from core import dropbox_dest as dbx, sauvegarde_externe as ext, sauvegarde, storage
ext._SCRYPT = {"n": 2 ** 10, "r": 8, "p": 1}

files, calls = {}, []
class R:
    def __init__(s, code, body):
        s.status_code = code; s._b = body; s.text = json.dumps(body); s.content = s.text.encode()
    def json(s): return s._b
sessions = {}
def fake_post(url, data=None, headers=None, auth=None, timeout=None):
    calls.append(url.rsplit("/2", 1)[-1] if "/2/" in url else url)
    if url == dbx.TOKEN_URL:
        if auth != ("cle", "secret"): return R(401, {"error": "invalid_client"})
        if data["grant_type"] == "authorization_code":
            return R(200, {"access_token": "A1", "refresh_token": "RT", "expires_in": 14400, "account_id": "x"}) if data["code"] == "bon" else R(400, {"error": "invalid_grant"})
        return R(200, {"access_token": "A2", "expires_in": 14400}) if data["refresh_token"] == "RT" else R(400, {"error": "invalid_grant"})
    assert headers["Authorization"].startswith("Bearer A"), headers
    arg = json.loads(headers.get("Dropbox-API-Arg", "null") or "null")
    if url.endswith("/users/get_current_account"): return R(200, {"email": "donald@example.com"})
    if url.endswith("/files/upload"): files[arg["path"]] = (bytes(data), datetime.now(timezone.utc)); return R(200, {})
    if url.endswith("/upload_session/start"): sessions["s"] = bytearray(data); return R(200, {"session_id": "s"})
    if url.endswith("/upload_session/append_v2"):
        assert arg["cursor"]["offset"] == len(sessions["s"]); sessions["s"] += data; return R(200, {})
    if url.endswith("/upload_session/finish"):
        assert arg["cursor"]["offset"] == len(sessions["s"]); sessions["s"] += data
        files[arg["commit"]["path"]] = (bytes(sessions["s"]), datetime.now(timezone.utc)); return R(200, {})
    body = json.loads(data)
    if url.endswith("/files/get_metadata"): return R(200, {"size": len(files[body["path"]][0])})
    if url.endswith("/files/list_folder"):
        return R(200, {"has_more": False, "entries": [{".tag": "file", "name": p.rsplit("/", 1)[1], "path_lower": p,
                       "server_modified": v[1].strftime("%Y-%m-%dT%H:%M:%SZ")} for p, v in files.items()]})
    if url.endswith("/files/delete_v2"): files.pop(body["path"]); return R(200, {})
    if url.endswith("/auth/token/revoke"): return R(200, {})
    raise AssertionError(url)
dbx.requests = types.SimpleNamespace(post=fake_post)

assert not dbx.configured() and not dbx.connected() and ext.destination() is None
os.environ.update({"GE_DROPBOX_APP_KEY": "cle", "GE_DROPBOX_APP_SECRET": "secret", "GE_BACKUP_PASSPHRASE": "une phrase tres longue"})
ok, manque = ext.etat_config(); assert not ok and "Connecter Dropbox" in manque[0], manque
url, state = dbx.authorize_url("https://gemining.test/console/dropbox/retour")
assert "token_access_type=offline" in url and "client_id=cle" in url and state in url
assert not dbx.finish("mauvais", "https://gemining.test/console/dropbox/retour")[0]
ok, msg = dbx.finish("bon", "https://gemining.test/console/dropbox/retour"); assert ok and "donald@example.com" in msg, msg
assert dbx.connected() and ext.destination() == "dropbox" and ext.etat_config()[0]
mode = stat.S_IMODE(os.stat(os.path.join(root, dbx.TOKEN_FILE)).st_mode); assert mode == 0o600, oct(mode)
# jeton d'accès expiré → rafraîchi avec le jeton de rafraîchissement
dbx._access.update(token=None, exp=0)
storage.create_tenant("Mine", "mine")
files["/gemining/vieille.tar.gz.gebk"] = (b"x", datetime.now(timezone.utc) - timedelta(days=45))
ok, msg = sauvegarde.run_backup(); assert ok and "Dropbox" in msg and "1 ancienne" in msg, msg
assert dbx.TOKEN_URL in calls
up = [p for p in files if p.endswith(".gebk")]; assert len(up) == 1, files.keys()
# le fichier sur Dropbox se déchiffre en l'archive locale
d = tempfile.mkdtemp(); open(d + "/x.gebk", "wb").write(files[up[0]][0])
ext.decrypt_file(d + "/x.gebk", d + "/x.tar.gz", "une phrase tres longue")
loc = os.path.join(sauvegarde.backup_dir(), sauvegarde.last_info()["derniere"])
assert open(d + "/x.tar.gz", "rb").read() == open(loc, "rb").read()
# le jeton Dropbox n'est jamais dans une archive
import tarfile
with tarfile.open(loc) as t: assert not any("dropbox_token" in n for n in t.getnames())
# gros fichier : envoi par morceaux (seuil et taille des morceaux réduits pour le test)
big = os.path.join(d, "gros.gebk"); data = os.urandom(3500); open(big, "wb").write(data)
code = open(dbx.__file__, encoding="utf-8").read().replace("140 * 1024 * 1024", "2000")
ns = {}; exec(compile(code, dbx.__file__, "exec"), ns)
ns["CHUNK"] = 1000; ns["requests"] = dbx.requests; ns["_access"].update(token="A2", exp=9e18)
ns["_root"] = lambda: root
ns["upload"](big)
assert files["/gemining/gros.gebk"][0] == data
assert any(c.endswith("/upload_session/append_v2") for c in calls) and any(c.endswith("/upload_session/finish") for c in calls)
# déconnexion
dbx.disconnect(); assert not dbx.connected() and ext.destination() is None
print("OK")
