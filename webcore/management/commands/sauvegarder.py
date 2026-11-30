"""python manage.py sauvegarder — archive datée de toutes les données (voir core/sauvegarde.py)."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Sauvegarde toutes les données (bases SQLite, registre, fichiers) dans /data/backups."

    def handle(self, *args, **options):
        from core import sauvegarde
        ok, msg = sauvegarde.run_backup()
        self.stdout.write(msg)
        if not ok:
            raise SystemExit(1)
