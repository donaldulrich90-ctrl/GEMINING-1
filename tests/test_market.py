import os as _os
ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
import sys, types, tempfile, os
sys.path.insert(0, ROOT)
d = tempfile.mkdtemp()
dj = types.ModuleType('django'); conf = types.ModuleType('django.conf')
conf.settings = types.SimpleNamespace(GE_DATA_ROOT=d, BASE_DIR=d)
sys.modules['django'] = dj; sys.modules['django.conf'] = conf
from core import market
class R:
    def __init__(s, j): s._j = j; s.status_code = 200
    def json(s): return s._j
calls = []
def fail(url, **k): calls.append(url); raise OSError('offline')
market.requests = types.SimpleNamespace(get=fail)
g = market._fetch_gold(); assert g['price_per_ounce_usd'] is None and g['status'] == 'indisponible', g
r = market._fetch_all_rates(); assert r['_status'] == 'fallback'
def ok(url, **k):
    if 'gold-api' in url: raise OSError('down')
    if 'goldprice' in url: return R({'items': [{'xauPrice': 4123.5}]})
    return R({'result': 'success', 'rates': {'USD': 1, 'EUR': 0.86, 'XOF': 565.2}})
market.requests = types.SimpleNamespace(get=ok)
g = market._fetch_gold(); assert g['price_per_ounce_usd'] == 4123.5 and g['status'] == 'live' and g['source'] == 'goldprice.org', g
r = market._fetch_all_rates(); assert r['_status'] == 'live' and r['CFA'] == 565.2
market.requests = types.SimpleNamespace(get=fail)
g = market._fetch_gold(); assert g['status'] == 'stale' and g['price_per_ounce_usd'] == 4123.5, g
r = market._fetch_all_rates(); assert r['_status'] == 'stale' and r['CFA'] == 565.2
market._CACHE.clear()
assert '_status' not in market.get_all_rates()
print('market OK')
from core.navigation import group_tabs
tabs = [{'slug': s, 'label': s.upper()} for s in ['dashboard','production','cycles','usine','carburant','sst','admin','marche-or','messagerie','nouveau']]
gs = group_tabs(tabs, {'messagerie': 3})
print([ (g['title'], [i['label'] for i in g['items']]) for g in gs])
assert gs[-1]['title'] == 'Autres' and sum(len(g['items']) for g in gs) == len(tabs)
print('nav OK')
