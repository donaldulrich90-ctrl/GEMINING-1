import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile, os
from datetime import datetime, timedelta, timezone
root = tempfile.mkdtemp()
dj = types.ModuleType("django"); conf = types.ModuleType("django.conf")
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=root)
sys.modules["django"] = dj; sys.modules["django.conf"] = conf
sys.path.insert(0, ROOT)
from core import sauvegarde_externe as ext, sauvegarde, storage
ext.CHUNK = 1000          # petits blocs pour tester le découpage
ext._SCRYPT = {"n": 2 ** 10, "r": 8, "p": 1}
d = tempfile.mkdtemp()
src = os.path.join(d, "a.tar.gz"); data = os.urandom(3500)
open(src, "wb").write(data)
enc, out = src + ".gebk", os.path.join(d, "b.tar.gz")
ext.encrypt_file(src, enc, "une phrase tres longue")
assert data not in open(enc, "rb").read()
ext.decrypt_file(enc, out, "une phrase tres longue"); assert open(out, "rb").read() == data
for bad in ("mauvaise phrase longue",):
    try: ext.decrypt_file(enc, out + "2", bad); raise SystemExit("phrase fausse acceptée")
    except ValueError: pass
raw = bytearray(open(enc, "rb").read()); raw[-5] ^= 1; open(enc + "x", "wb").write(raw)
try: ext.decrypt_file(enc + "x", out + "3", "une phrase tres longue"); raise SystemExit("fichier altéré accepté")
except ValueError: pass
blk = 4 + 12 + 1000 + 16
open(enc + "t", "wb").write(bytes(raw[: len(ext.MAGIC) + 16 + 2 * blk]))  # tronqué après 2 blocs
try: ext.decrypt_file(enc + "t", out + "4", "une phrase tres longue"); raise SystemExit("fichier tronqué accepté")
except ValueError: pass
assert not os.path.exists(out + "4")
# vide
open(os.path.join(d, "vide"), "wb").close()
ext.encrypt_file(os.path.join(d, "vide"), os.path.join(d, "vide.gebk"), "une phrase tres longue")
ext.decrypt_file(os.path.join(d, "vide.gebk"), os.path.join(d, "vide2"), "une phrase tres longue")
assert open(os.path.join(d, "vide2"), "rb").read() == b""

# Configuration
for k in list(os.environ):
    if k.startswith("GE_BACKUP"): del os.environ[k]
ok, manque = ext.etat_config(); assert not ok and len(manque) == 2 and "Dropbox" in manque[0], manque
os.environ.update({"GE_BACKUP_S3_ENDPOINT": "https://s3.eu-central-003.backblazeb2.com", "GE_BACKUP_S3_BUCKET": "b",
                   "GE_BACKUP_S3_KEY_ID": "k", "GE_BACKUP_S3_SECRET": "s", "GE_BACKUP_PASSPHRASE": "courte"})
assert not ext.etat_config()[0]                      # phrase trop courte : pas d'envoi en clair
os.environ["GE_BACKUP_PASSPHRASE"] = "une phrase tres longue"
assert ext.etat_config()[0] and ext.config()["region"] == "eu-central-003"

# Faux S3
store = {}
class FakeS3:
    def upload_file(self, path, bucket, key): store[key] = (open(path, "rb").read(), datetime.now(timezone.utc))
    def head_object(self, Bucket, Key): return {"ContentLength": len(store[Key][0])}
    def list_objects_v2(self, **kw): return {"Contents": [{"Key": k, "LastModified": v[1]} for k, v in store.items() if k.startswith(kw["Prefix"])], "IsTruncated": False}
    def delete_object(self, Bucket, Key): del store[Key]
ext._client = lambda c: FakeS3()
store["gemining/vieille.tar.gz.gebk"] = (b"x", datetime.now(timezone.utc) - timedelta(days=40))
storage.create_tenant("Mine", "mine")
ok, msg = sauvegarde.run_backup(); assert ok and "Envoyée hors serveur" in msg, msg
keys = list(store); assert len(keys) == 1 and keys[0].endswith(".tar.gz.gebk") and "vieille" not in keys[0], keys
st = sauvegarde.last_info(); assert st["externe"]["ok"]
# le fichier envoyé se déchiffre en l'archive locale
loc = os.path.join(sauvegarde.backup_dir(), st["derniere"])
open(os.path.join(d, "dl.gebk"), "wb").write(store[keys[0]][0])
ext.decrypt_file(os.path.join(d, "dl.gebk"), os.path.join(d, "dl.tar.gz"), "une phrase tres longue")
assert open(os.path.join(d, "dl.tar.gz"), "rb").read() == open(loc, "rb").read()
assert not [f for f in os.listdir(sauvegarde.backup_dir()) if f.endswith(".gebk")]   # pas de reste chiffré local
# échec réseau : sauvegarde locale quand même faite, échec signalé
class Boom(FakeS3):
    def upload_file(self, *a): raise OSError("réseau indisponible")
ext._client = lambda c: Boom()
ok, msg = sauvegarde.run_backup(); assert ok and "Échec" in msg
assert sauvegarde.last_info()["externe"]["ok"] is False
print("OK")
