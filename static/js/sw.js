/* GEMining — fonctionnement hors ligne (service worker, portée « / »).
 *
 * Lecture : chaque page visitée (et le menu, préchargé en arrière-plan) est gardée
 *   sur l'appareil. Sans réseau, la dernière version reçue est affichée avec un
 *   bandeau « hors ligne · page du JJ/MM HH:MM ».
 * Écriture : un formulaire envoyé sans réseau est gardé sur l'appareil (corps
 *   exact de la requête, jeton anti-rejeu compris) puis renvoyé tel quel au
 *   retour du réseau par offline.js. Le serveur ignore un envoi déjà reçu
 *   (clé _ge_idem) : pas de double saisie.
 * Jamais mis en cache ni en file : connexion, déconnexion, pointeuses, téléchargements.
 */
const VERSION = 'ge-v1';
const STATIC_CACHE = VERSION + '-static';
const PAGES_CACHE = 'ge-pages';
const DB_NAME = 'ge-offline';
const NETWORK_TIMEOUT_MS = 10000;
const NO_CACHE = [/^\/login/, /^\/logout/, /^\/sso/, /^\/iclock\//, /^\/api\//, /^\/console\/sauvegarde\//, /^\/sw\.js/, /[?&]export=/];
const NO_QUEUE = [/^\/login/, /^\/logout/, /^\/sso/, /^\/iclock\//, /^\/api\//];

self.addEventListener('install', (e) => { self.skipWaiting(); });
self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) {
      if (k.endsWith('-static') && k !== STATIC_CACHE) await caches.delete(k);
    }
    await self.clients.claim();
  })());
});

/* ---------- IndexedDB (file d'attente des envois) ---------- */
function db() {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open(DB_NAME, 1);
    r.onupgradeneeded = () => {
      const d = r.result;
      if (!d.objectStoreNames.contains('queue')) d.createObjectStore('queue', { keyPath: 'id', autoIncrement: true });
      if (!d.objectStoreNames.contains('meta')) d.createObjectStore('meta');
    };
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}
async function metaGet(key) {
  const d = await db();
  return new Promise((res) => { const q = d.transaction('meta').objectStore('meta').get(key); q.onsuccess = () => res(q.result); q.onerror = () => res(undefined); });
}
async function metaSet(key, val) {
  const d = await db();
  return new Promise((res) => { const t = d.transaction('meta', 'readwrite'); t.objectStore('meta').put(val, key); t.oncomplete = () => res(); t.onerror = () => res(); });
}
async function enqueue(item) {
  const d = await db();
  return new Promise((res, rej) => { const t = d.transaction('queue', 'readwrite'); t.objectStore('queue').add(item); t.oncomplete = () => res(); t.onerror = () => rej(t.error); });
}

function matches(list, path) { return list.some((re) => re.test(path)); }
function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
function stamp(d) {
  const p = (n) => String(n).padStart(2, '0');
  return p(d.getDate()) + '/' + p(d.getMonth() + 1) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

function timeout(ms) { return new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), ms)); }

/* ---------- Pages ---------- */
async function storePage(req, resp) {
  const ct = resp.headers.get('content-type') || '';
  if (!resp.ok || resp.redirected || !ct.includes('text/html')) return;
  const body = await resp.clone().text();
  const headers = new Headers(resp.headers);
  headers.set('x-ge-cached-at', new Date().toISOString());
  const c = await caches.open(PAGES_CACHE);
  await c.put(req.url, new Response(body, { status: 200, headers }));
}

function banner(at) {
  const when = at ? stamp(new Date(at)) : '?';
  return '<div id="ge-offline-cached" style="position:sticky;top:0;z-index:9999;background:#FF6B00;color:#10251c;font:700 13px Montserrat,sans-serif;padding:8px 14px;text-align:center">' +
    'Hors ligne ou réseau lent · page enregistrée le ' + esc(when) + ' · vos nouvelles saisies sont gardées sur l\'appareil</div>';
}

async function cachedPage(url) {
  const c = await caches.open(PAGES_CACHE);
  const r = await c.match(url, { ignoreVary: true });
  if (!r) return null;
  let html = await r.text();
  html = html.replace(/<body([^>]*)>/i, (m) => m + banner(r.headers.get('x-ge-cached-at')));
  return new Response(html, { status: 200, headers: { 'content-type': 'text/html; charset=utf-8' } });
}

async function offlineIndex(url) {
  const c = await caches.open(PAGES_CACHE);
  const keys = await c.keys();
  const items = keys.map((k) => new URL(k.url)).filter((u) => u.origin === self.location.origin)
    .map((u) => '<li><a href="' + esc(u.pathname + u.search) + '">' + esc(decodeURIComponent(u.pathname.replace(/^\/app\//, '').replace(/\/$/, '') || 'tableau de bord') + (u.search ? ' ' + u.search : '')) + '</a></li>')
    .join('');
  const html = '<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Hors ligne — GEMining</title>' +
    '<style>body{margin:0;background:#071A14;color:#F3F6F2;font:15px Montserrat,sans-serif}main{max-width:640px;margin:0 auto;padding:24px}h1{font-family:Oswald,sans-serif;color:#F5B800}a{color:#ffce61}li{margin:8px 0}</style></head><body><main>' +
    '<h1>Hors ligne</h1><p>Cette page n\'a pas encore été enregistrée sur cet appareil. Pages disponibles sans réseau :</p><ul>' +
    (items || '<li>Aucune pour l\'instant : ouvrez les pages une fois avec du réseau.</li>') +
    '</ul><p style="color:#C3D3C9;font-size:13px">Les saisies faites hors ligne seront envoyées automatiquement au retour du réseau.</p></main></body></html>';
  return new Response(html, { status: 200, headers: { 'content-type': 'text/html; charset=utf-8' } });
}

async function handleNavigate(req) {
  const url = new URL(req.url);
  if (matches(NO_CACHE, url.pathname + url.search)) return fetch(req);
  const net = fetch(req);
  const save = net.then((r) => storePage(req, r.clone())).catch(() => {});
  const c = await caches.open(PAGES_CACHE);
  const has = await c.match(req.url, { ignoreVary: true });
  try {
    // Sans copie enregistrée : on attend le réseau. Avec copie : au plus 10 s, ensuite la copie.
    const resp = has ? await Promise.race([net, timeout(NETWORK_TIMEOUT_MS)]) : await net;
    return resp;
  } catch (e) {
    return (await cachedPage(req.url)) || (await offlineIndex(req.url));
  }
}

/* ---------- Envois de formulaires ---------- */
async function handlePost(req) {
  const url = new URL(req.url);
  const copy = req.clone();
  try {
    return await fetch(req);
  } catch (e) {
    if (matches(NO_QUEUE, url.pathname)) throw e;
    const body = await copy.arrayBuffer();
    const user = (await metaGet('user')) || '';
    const ref = req.referrer || url.pathname;
    await enqueue({ url: url.pathname + url.search, body, ct: copy.headers.get('content-type') || 'application/x-www-form-urlencoded',
                    user, at: new Date().toISOString(), page: new URL(ref, self.location.origin).pathname, err: '' });
    const back = esc(new URL(ref, self.location.origin).pathname);
    const html = '<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Saisie gardée — GEMining</title>' +
      '<meta http-equiv="refresh" content="2;url=' + back + '">' +
      '<style>body{margin:0;background:#071A14;color:#F3F6F2;font:16px Montserrat,sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center}div{max-width:460px;padding:24px;text-align:center}h1{font-family:Oswald,sans-serif;color:#F5B800}a{display:inline-block;margin-top:12px;background:#F5B800;color:#071A14;padding:12px 18px;border-radius:8px;font-weight:800;text-decoration:none}</style></head><body><div>' +
      '<h1>Saisie gardée sur l\'appareil</h1><p>Pas de réseau pour le moment. Elle sera envoyée automatiquement dès le retour de la connexion.</p><a href="' + back + '">Continuer</a></div></body></html>';
    return new Response(html, { status: 200, headers: { 'content-type': 'text/html; charset=utf-8' } });
  }
}

/* ---------- Fichiers statiques ---------- */
async function handleStatic(req) {
  const c = await caches.open(STATIC_CACHE);
  const hit = await c.match(req);
  const net = fetch(req).then((r) => { if (r.ok) c.put(req, r.clone()); return r; }).catch(() => null);
  return hit || (await net) || new Response('', { status: 504 });
}

self.addEventListener('fetch', (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;           // polices Google, etc. : navigateur
  if (req.method === 'POST' && req.mode === 'navigate') { e.respondWith(handlePost(req)); return; }
  if (req.method !== 'GET') return;
  if (url.pathname.startsWith('/static/')) { e.respondWith(handleStatic(req)); return; }
  if (req.mode === 'navigate') { e.respondWith(handleNavigate(req)); return; }
});

/* ---------- Messages de la page ---------- */
self.addEventListener('message', (e) => {
  const m = e.data || {};
  if (m.type === 'user') { e.waitUntil(metaSet('user', m.user || '')); }
  if (m.type === 'clear-pages') { e.waitUntil(caches.delete(PAGES_CACHE)); }
  if (m.type === 'warm' && Array.isArray(m.urls)) {
    e.waitUntil((async () => {
      const last = (await metaGet('warm-at')) || 0;
      if (Date.now() - last < 60 * 60 * 1000) return;            // au plus une fois par heure
      await metaSet('warm-at', Date.now());
      for (const u of m.urls.slice(0, 40)) {
        try {
          const req = new Request(u, { credentials: 'same-origin' });
          const r = await fetch(req);
          await storePage(req, r);
        } catch (err) { break; }                               // réseau perdu : on arrête
      }
    })());
  }
});
