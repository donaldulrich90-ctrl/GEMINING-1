"""Récupération de l'accès administrateur plateforme de GE Mining.

Seulement sur demande : dans Coolify, définir RESET_MINE_ADMIN ou MINE_ADMIN_PASSWORD
avec le NOUVEAU mot de passe, redéployer, se connecter, puis RETIRER la variable
(sinon le mot de passe est remis à cette valeur à chaque démarrage).

Sans variable, rien n'est modifié. Il n'y a aucun mot de passe dans le code.
Ne touche qu'au compte « gestionnaire » (ou MINE_ADMIN_USERNAME).
"""
import os

from django.core.management.base import BaseCommand

from core.auth import get_user_manager

RECOVERY_USERNAME = "gestionnaire"
_FLAG_VALUES = {"1", "true", "on", "yes", "off", "0", "false", "no"}
MIN_LENGTH = 10


class Command(BaseCommand):
    help = "Réinitialise, sur demande, l'administrateur plateforme de GE Mining."

    def handle(self, *args, **options):
        # Base vide : le premier compte est créé ici, avant le démarrage de gunicorn.
        mgr = get_user_manager()
        username = (os.environ.get("MINE_ADMIN_USERNAME") or RECOVERY_USERNAME).strip() or RECOVERY_USERNAME
        flag = (os.environ.get("RESET_MINE_ADMIN") or "").strip()
        password = flag if flag.lower() not in _FLAG_VALUES else ""
        password = password or (os.environ.get("MINE_ADMIN_PASSWORD") or "").strip()

        if not password:
            if flag.lower() in {"1", "true", "on", "yes"}:
                self.stdout.write("⚠️ RESET_MINE_ADMIN sans mot de passe : rien n'est modifié. Mettez le nouveau mot de passe comme valeur.")
            return
        if len(password) < MIN_LENGTH:
            self.stdout.write(f"⚠️ Mot de passe trop court ({MIN_LENGTH} caractères minimum) : rien n'est modifié.")
            return
        if mgr.get_user(username) is None:
            mgr.add_user(username, password, "Gestionnaire", tenant_id="__platform__")
            action = "créé"
        else:
            mgr.update_user(username, password=password)
            action = "réinitialisé"
        self.stdout.write(f"🔑 Admin Mine « {username} » {action}. Connectez-vous puis RETIREZ RESET_MINE_ADMIN / MINE_ADMIN_PASSWORD.")
