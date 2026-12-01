"""Copie des sauvegardes HORS du serveur : chiffrées, puis envoyées vers Dropbox
(voir core/dropbox_dest.py) ou un stockage compatible S3 (Backblaze B2, R2, Wasabi…).

Configuration par variables d'environnement (Coolify › gemining › Environment
Variables) — jamais dans le dépôt :
  GE_BACKUP_S3_ENDPOINT     ex. https://s3.eu-central-003.backblazeb2.com
  GE_BACKUP_S3_BUCKET       nom du bucket (privé)
  GE_BACKUP_S3_KEY_ID       identifiant de la clé d'application
  GE_BACKUP_S3_SECRET       clé secrète
  GE_BACKUP_PASSPHRASE      phrase de chiffrement (16 caractères minimum) — À GARDER
                            EN LIEU SÛR : sans elle, les sauvegardes sont illisibles
  GE_BACKUP_S3_REGION       facultatif (déduit de l'adresse)
  GE_BACKUP_S3_PREFIX       facultatif, défaut « gemining/ »
  GE_BACKUP_S3_GARDER_JOURS facultatif, défaut 30

Chiffrement (avant envoi) : AES-256-GCM par blocs de 4 Mo, clé dérivée de la
phrase par scrypt avec un sel aléatoire. Chaque bloc est authentifié avec son
numéro et un drapeau « dernier bloc » : un fichier modifié, tronqué ou
réordonné est refusé au déchiffrement. Sans phrase, AUCUN envoi n'est fait
(les archives contiennent des données personnelles).

Déchiffrer sur un ordinateur : `python outils/dechiffrer_sauvegarde.py fichier.gebk`
(nécessite `pip install cryptography`).
"""
import os
import re
import struct
from datetime import datetime, timedelta, timezone

MAGIC = b"GEBK1\n"
CHUNK = 4 * 1024 * 1024
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


# ---------------------------------------------------------------------------
# Chiffrement
# ---------------------------------------------------------------------------
def _key(passphrase, salt):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, **_SCRYPT).derive(passphrase.encode("utf-8"))


def encrypt_file(src, dst, passphrase):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt = os.urandom(16)
    aes = AESGCM(_key(passphrase, salt))
    size = os.path.getsize(src)
    n_chunks = max(1, -(-size // CHUNK))
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        fo.write(MAGIC + salt)
        for i in range(n_chunks):
            data = fi.read(CHUNK)
            last = i == n_chunks - 1
            nonce = os.urandom(12)
            aad = struct.pack(">Q?", i, last)
            ct = aes.encrypt(nonce, data, aad)
            fo.write(struct.pack(">I", len(ct)) + nonce + ct)


def decrypt_file(src, dst, passphrase):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    with open(src, "rb") as fi:
        if fi.read(len(MAGIC)) != MAGIC:
            raise ValueError("Ce fichier n'est pas une sauvegarde GEMining chiffrée.")
        aes = AESGCM(_key(passphrase, fi.read(16)))
        tmp = dst + ".part"
        i, done = 0, False
        try:
            with open(tmp, "wb") as fo:
                while True:
                    hdr = fi.read(4)
                    if not hdr:
                        break
                    if done:
                        raise ValueError("Données après le dernier bloc : fichier altéré.")
                    (n,) = struct.unpack(">I", hdr)
                    nonce, ct = fi.read(12), fi.read(n)
                    if len(ct) != n:
                        raise ValueError("Fichier tronqué.")
                    for last in (False, True):
                        try:
                            fo.write(aes.decrypt(nonce, ct, struct.pack(">Q?", i, last)))
                            done = last
                            break
                        except InvalidTag:
                            if last:
                                raise ValueError("Phrase de chiffrement incorrecte ou fichier altéré.")
                    i += 1
            if not done:
                raise ValueError("Fichier incomplet (dernier bloc absent).")
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


# ---------------------------------------------------------------------------
# Envoi S3
# ---------------------------------------------------------------------------
def config():
    e = os.environ
    endpoint = (e.get("GE_BACKUP_S3_ENDPOINT") or "").strip()
    region = (e.get("GE_BACKUP_S3_REGION") or "").strip()
    if not region:
        m = re.search(r"s3[.-]([a-z0-9-]+)\.", endpoint)
        region = m.group(1) if m else "us-east-1"
    prefix = (e.get("GE_BACKUP_S3_PREFIX") or "gemining/").strip().lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    try:
        garder = max(1, int(e.get("GE_BACKUP_S3_GARDER_JOURS") or 30))
    except ValueError:
        garder = 30
    return {"endpoint": endpoint, "bucket": (e.get("GE_BACKUP_S3_BUCKET") or "").strip(),
            "key_id": (e.get("GE_BACKUP_S3_KEY_ID") or "").strip(),
            "secret": (e.get("GE_BACKUP_S3_SECRET") or "").strip(),
            "passphrase": e.get("GE_BACKUP_PASSPHRASE") or "",
            "region": region, "prefix": prefix, "garder": garder}


def _s3_complet(c):
    return all(c[k] for k in ("endpoint", "bucket", "key_id", "secret"))


def destination():
    """« s3 », « dropbox » ou None (S3 prioritaire si les deux sont configurés)."""
    c = config()
    if _s3_complet(c):
        return "s3"
    from . import dropbox_dest
    if dropbox_dest.connected():
        return "dropbox"
    return None


def etat_config():
    """(configuré ?, liste des éléments manquants) — sans jamais exposer de secret."""
    c = config()
    manque = []
    if destination() is None:
        from . import dropbox_dest
        if dropbox_dest.configured():
            manque.append("cliquer sur « Connecter Dropbox »")
        else:
            manque.append("une destination : Dropbox (GE_DROPBOX_APP_KEY et GE_DROPBOX_APP_SECRET, puis « Connecter Dropbox ») "
                          "ou un stockage S3 (GE_BACKUP_S3_ENDPOINT, GE_BACKUP_S3_BUCKET, GE_BACKUP_S3_KEY_ID, GE_BACKUP_S3_SECRET)")
    if len(c["passphrase"]) < 16:
        manque.append("GE_BACKUP_PASSPHRASE (16 caractères minimum)")
    return not manque, manque


def _client(c):
    import boto3
    from botocore.config import Config
    return boto3.client("s3", endpoint_url=c["endpoint"], region_name=c["region"],
                        aws_access_key_id=c["key_id"], aws_secret_access_key=c["secret"],
                        config=Config(retries={"max_attempts": 5, "mode": "standard"},
                                      connect_timeout=20, read_timeout=120))


def envoyer(archive_path):
    """Chiffre puis envoie une archive. Renvoie (ok, message)."""
    ok, manque = etat_config()
    if not ok:
        return False, "Envoi externe non configuré (manque : %s)." % ", ".join(manque)
    c = config()
    dest = destination()
    enc = archive_path + ".gebk"
    try:
        encrypt_file(archive_path, enc, c["passphrase"])
        if dest == "dropbox":
            from . import dropbox_dest
            chemin = dropbox_dest.upload(enc)
            supprimes = dropbox_dest.purge(c["garder"])
            msg = "Envoyée sur Dropbox (Applications › … › %s, chiffrée)." % chemin
        else:
            cli = _client(c)
            key = c["prefix"] + os.path.basename(enc)
            cli.upload_file(enc, c["bucket"], key)
            head = cli.head_object(Bucket=c["bucket"], Key=key)
            if int(head.get("ContentLength", -1)) != os.path.getsize(enc):
                return False, "Envoi incomplet : taille différente sur le stockage externe."
            supprimes = _purger(cli, c)
            msg = "Envoyée hors serveur (%s, chiffrée)." % key
        if supprimes:
            msg += " %d ancienne(s) copie(s) de plus de %d jours supprimée(s)." % (supprimes, c["garder"])
        return True, msg
    except Exception as e:  # réseau, droits, jeton…
        return False, "Échec de l'envoi externe : %s" % (str(e)[:300] or type(e).__name__)
    finally:
        if os.path.exists(enc):
            os.remove(enc)


def _purger(cli, c):
    limite = datetime.now(timezone.utc) - timedelta(days=c["garder"])
    n = 0
    token = None
    while True:
        kw = {"Bucket": c["bucket"], "Prefix": c["prefix"]}
        if token:
            kw["ContinuationToken"] = token
        r = cli.list_objects_v2(**kw)
        for o in r.get("Contents", []) or []:
            if o["Key"].endswith(".gebk") and o["LastModified"] < limite:
                cli.delete_object(Bucket=c["bucket"], Key=o["Key"])
                n += 1
        if not r.get("IsTruncated"):
            return n
        token = r.get("NextContinuationToken")
