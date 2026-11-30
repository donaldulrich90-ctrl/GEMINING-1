"""Taux de change et prix de l'or — porté depuis app.py.

Cache mémoire simple (TTL) + valeurs de repli si pas d'accès Internet.
"""
import time
from datetime import datetime

try:
    import requests
except Exception:  # requests absent → uniquement les valeurs de repli
    requests = None

_CACHE = {}


def _cached(key, ttl, producer):
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = producer()
    _CACHE[key] = (now, val)
    return val


# Repli hors-ligne : taux approximatifs 1 USD = X (mis à jour au besoin).
_FALLBACK_ALL = {
    "USD": 1.0, "EUR": 0.92, "XOF": 610.0, "GBP": 0.79, "CAD": 1.36, "AUD": 1.52,
    "CHF": 0.88, "CNY": 7.24, "JPY": 156.0, "INR": 83.3, "NGN": 1480.0, "GHS": 15.3,
    "ZAR": 18.2, "MAD": 9.9, "DZD": 134.0, "TND": 3.13, "EGP": 48.0, "KES": 129.0,
    "AED": 3.67, "SAR": 3.75, "BRL": 5.4, "RUB": 92.0, "TRY": 34.0, "MXN": 18.0,
    "XAF": 610.0, "SEK": 10.6, "NOK": 10.8, "DKK": 6.9, "SGD": 1.34, "HKD": 7.8,
    "KRW": 1370.0, "GNF": 8600.0, "MLI": 610.0, "SLL": 22000.0, "LRD": 190.0,
}

# Noms lisibles pour les devises les plus courantes (le reste : code seul).
CURRENCY_NAMES = {
    "USD": "Dollar US", "EUR": "Euro", "XOF": "Franc CFA (UEMOA)",
    "XAF": "Franc CFA (CEMAC)", "GBP": "Livre sterling", "CAD": "Dollar canadien",
    "AUD": "Dollar australien", "CHF": "Franc suisse", "CNY": "Yuan chinois",
    "JPY": "Yen japonais", "INR": "Roupie indienne", "NGN": "Naira nigérian",
    "GHS": "Cedi ghanéen", "ZAR": "Rand sud-africain", "MAD": "Dirham marocain",
    "DZD": "Dinar algérien", "TND": "Dinar tunisien", "EGP": "Livre égyptienne",
    "KES": "Shilling kényan", "AED": "Dirham EAU", "SAR": "Riyal saoudien",
    "BRL": "Réal brésilien", "RUB": "Rouble russe", "TRY": "Livre turque",
    "MXN": "Peso mexicain", "SEK": "Couronne suédoise", "NOK": "Couronne norvégienne",
    "DKK": "Couronne danoise", "SGD": "Dollar de Singapour", "HKD": "Dollar de Hong Kong",
    "KRW": "Won sud-coréen", "GNF": "Franc guinéen",
}


_UA = {"User-Agent": "Mozilla/5.0 (GEMining)"}


def _cache_path():
    import os
    from . import storage
    return os.path.join(storage.data_root(), "market_cache.json")


def _remember(key, value):
    """Mémorise la dernière valeur réellement obtenue (survit aux redémarrages).
    Fichier séparé du registre : n'interfère pas avec les comptes et entreprises."""
    import json, os, tempfile
    try:
        path = _cache_path()
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data[key] = value
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".market.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except Exception:
        pass


def _recall(key):
    import json
    try:
        with open(_cache_path(), "r", encoding="utf-8") as f:
            v = json.load(f).get(key)
        if v is not None:
            return v
    except (OSError, ValueError):
        pass
    try:  # ancienne place (réglages plateforme), lecture seule
        from . import storage
        return storage.get_platform_setting(key)
    except Exception:
        return None


def _fetch_all_rates():
    """Toutes les devises (1 USD = X). Ajoute l'alias CFA = XOF.

    `_status` : « live » (source en ligne), « stale » (dernier taux réel mémorisé)
    ou « fallback » (taux approximatifs codés en dur, à ne pas présenter comme réels).
    """
    if requests is not None:
        try:
            r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=6, headers=_UA)
            data = r.json()
            if data.get("result") == "success" and isinstance(data.get("rates"), dict):
                rates = {k: float(v) for k, v in data["rates"].items()
                         if isinstance(v, (int, float))}
                rates["USD"] = 1.0
                if "XOF" in rates:
                    rates["CFA"] = rates["XOF"]  # alias pratique
                    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
                    _remember("market_rates_last", {"rates": rates, "ts": ts})
                    rates["_status"] = "live"
                    rates["_ts"] = ts
                    return rates
        except Exception:
            pass
    last = _recall("market_rates_last")
    if isinstance(last, dict) and isinstance(last.get("rates"), dict):
        out = dict(last["rates"])
        out["_status"] = "stale"
        out["_ts"] = last.get("ts", "")
        return out
    out = dict(_FALLBACK_ALL)
    out["CFA"] = out["XOF"]
    out["_status"] = "fallback"
    out["_ts"] = ""
    return out


def _numeric(d):
    return {k: v for k, v in d.items() if not k.startswith("_")}


def get_all_rates():
    """Dictionnaire complet {code_devise: taux pour 1 USD}. En cache 15 min."""
    return _numeric(_cached("rates_all", 900, _fetch_all_rates))


def get_rates_status():
    """(« live » | « stale » | « fallback », horodatage « AAAA-MM-JJ HH:MM »)."""
    d = _cached("rates_all", 900, _fetch_all_rates)
    return d.get("_status", "fallback"), d.get("_ts", "")


def get_exchange_rates():
    """Sous-ensemble USD/EUR/CFA (compatibilité). Repli : 1 USD = 0,92 EUR = 610 CFA."""
    allr = get_all_rates()
    return {"USD": 1.0, "EUR": allr.get("EUR", 0.92), "CFA": allr.get("CFA", allr.get("XOF", 610.0))}


def _gold_sources():
    """Sources publiques du cours spot de l'once d'or en USD, essayées dans l'ordre."""
    def gold_api():
        r = requests.get("https://api.gold-api.com/price/XAU", timeout=6, headers=_UA)
        return float(r.json()["price"]), "gold-api.com"

    def goldprice_org():
        r = requests.get("https://data-asg.goldprice.org/dbXRates/USD", timeout=6, headers=_UA)
        return float(r.json()["items"][0]["xauPrice"]), "goldprice.org"

    return (gold_api, goldprice_org)


def _fetch_gold():
    """Cours de l'or. Jamais de valeur inventée : si aucune source ne répond, on
    renvoie le dernier cours réel mémorisé (status « stale ») ou rien (« indisponible »)."""
    if requests is not None:
        for src in _gold_sources():
            try:
                price, name = src()
                if price and 100 < price < 100000:  # garde-fou contre une réponse aberrante
                    ts = datetime.now()
                    _remember("market_gold_last", {"price": price, "source": name,
                                                   "ts": ts.strftime("%Y-%m-%d %H:%M")})
                    return {"price_per_ounce_usd": price, "currency": "USD", "unit": "once troy",
                            "timestamp": ts, "status": "live", "source": name}
            except Exception:
                continue
    last = _recall("market_gold_last")
    if isinstance(last, dict) and last.get("price"):
        try:
            ts = datetime.strptime(last.get("ts", ""), "%Y-%m-%d %H:%M")
        except Exception:
            ts = None
        return {"price_per_ounce_usd": float(last["price"]), "currency": "USD", "unit": "once troy",
                "timestamp": ts, "status": "stale", "source": last.get("source", "")}
    return {"price_per_ounce_usd": None, "currency": "USD", "unit": "once troy",
            "timestamp": None, "status": "indisponible", "source": ""}


def get_gold_price():
    """Cours de l'once en USD (`price_per_ounce_usd` peut valoir None) + `status`."""
    return _cached("gold", 300, _fetch_gold)
