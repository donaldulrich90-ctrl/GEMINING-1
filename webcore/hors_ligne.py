"""Fonctionnement hors ligne : service worker, manifeste, protection anti double saisie.

Le service worker doit être servi depuis la racine (« /sw.js ») pour contrôler
toutes les pages. Les formulaires envoyés hors ligne sont rejoués plus tard :
chaque envoi porte une clé unique (_ge_idem) et le serveur ignore une clé déjà
traitée — si la première tentative était en fait arrivée, la saisie n'est pas
enregistrée deux fois.
"""
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect
from django.templatetags.static import static

from core import storage

_KEY_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
GARDER_JOURS = 30


def service_worker(request):
    path = os.path.join(settings.BASE_DIR, "static", "js", "sw.js")
    with open(path, "r", encoding="utf-8") as f:
        body = f.read()
    resp = HttpResponse(body, content_type="application/javascript; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["Service-Worker-Allowed"] = "/"
    return resp


def manifest(request):
    data = {
        "name": "GEMining — GOOD ENGINEERS",
        "short_name": "GEMining",
        "lang": "fr",
        "start_url": "/app/dashboard/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#071A14",
        "theme_color": "#071A14",
        "icons": [
            {"src": static("img/ge-icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("img/ge-icon-512.png"), "sizes": "512x512", "type": "image/png"},
        ],
    }
    return HttpResponse(json.dumps(data, ensure_ascii=False), content_type="application/manifest+json; charset=utf-8")


@contextmanager
def _db():
    conn = sqlite3.connect(os.path.join(storage.data_root(), "idempotence.db"), timeout=15)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS cles (k TEXT PRIMARY KEY, t REAL)")
        yield conn
        conn.commit()
    finally:
        conn.close()


def deja_traitee(k):
    with _db() as c:
        return c.execute("SELECT 1 FROM cles WHERE k=?", (k,)).fetchone() is not None


def marquer(k):
    with _db() as c:
        c.execute("INSERT OR IGNORE INTO cles (k, t) VALUES (?, ?)", (k, time.time()))
        if int(time.time()) % 50 == 0:   # ménage de temps en temps
            c.execute("DELETE FROM cles WHERE t < ?", (time.time() - GARDER_JOURS * 86400,))


class IdempotenceMiddleware:
    """Un POST portant une clé _ge_idem déjà traitée n'est pas rejoué."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        k = None
        if request.method == "POST" and not request.path.startswith("/iclock/"):
            try:
                k = request.POST.get("_ge_idem")
            except Exception:
                k = None
            if k and not _KEY_RE.match(k):
                k = None
            if k and deja_traitee(k):
                r = HttpResponseRedirect(request.get_full_path())
                r.status_code = 303
                r["X-GE-Duplicate"] = "1"
                return r
        response = self.get_response(request)
        if k and response.status_code < 400:
            try:
                marquer(k)
            except Exception:
                pass
        return response
