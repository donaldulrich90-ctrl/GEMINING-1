"""Déchiffre une sauvegarde GEMining (.gebk) téléchargée du stockage externe.

Utilisation (sur n'importe quel ordinateur avec Python) :
    pip install cryptography
    python dechiffrer_sauvegarde.py ge-sauvegarde-20261201-020000.tar.gz.gebk

La phrase de chiffrement (GE_BACKUP_PASSPHRASE) est demandée au clavier.
Résultat : le fichier .tar.gz d'origine, à décompresser (7-Zip sous Windows).
"""
import getpass
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
try:
    from core.sauvegarde_externe import decrypt_file
except Exception:  # fichier copié seul : on charge le module voisin s'il existe
    import importlib.util
    spec = importlib.util.spec_from_file_location("sx", os.path.join(os.path.dirname(HERE), "core", "sauvegarde_externe.py"))
    sx = importlib.util.module_from_spec(spec); spec.loader.exec_module(sx)
    decrypt_file = sx.decrypt_file

if len(sys.argv) < 2 or not sys.argv[1].endswith(".gebk"):
    print(__doc__)
    sys.exit(1)
src = sys.argv[1]
dst = src[:-5]
phrase = os.environ.get("GE_BACKUP_PASSPHRASE") or getpass.getpass("Phrase de chiffrement : ")
try:
    decrypt_file(src, dst, phrase)
except ValueError as e:
    print("Erreur :", e)
    sys.exit(2)
print("Déchiffré :", dst)
