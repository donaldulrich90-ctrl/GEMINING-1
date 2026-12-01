/* GEMining — côté page du fonctionnement hors ligne (voir sw.js).
 * - enregistre le service worker et lui indique l'utilisateur connecté ;
 * - ajoute à chaque formulaire POST une clé unique _ge_idem (anti double saisie) ;
 * - précharge les pages du menu pour les rendre consultables sans réseau ;
 * - affiche l'état réseau et les saisies en attente, et les renvoie au retour du réseau.
 */
(function () {
  'use strict';
  var USER = (document.body && document.body.getAttribute('data-ge-user')) || '';
  var DB_NAME = 'ge-offline';
  var sending = false;

  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return 'k' + Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
  }

  /* ---------- Clé anti double saisie sur chaque formulaire POST ---------- */
  function stampForm(f) {
    if (!f || (f.method || '').toLowerCase() !== 'post') return;
    var i = f.querySelector('input[name="_ge_idem"]');
    if (!i) { i = document.createElement('input'); i.type = 'hidden'; i.name = '_ge_idem'; f.appendChild(i); }
    i.value = uuid();                       // nouvelle clé à chaque envoi volontaire
  }
  document.addEventListener('submit', function (e) { stampForm(e.target); }, true);
  var _submit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () { stampForm(this); return _submit.apply(this, arguments); };

  /* ---------- IndexedDB ---------- */
  function db() {
    return new Promise(function (resolve, reject) {
      var r = indexedDB.open(DB_NAME, 1);
      r.onupgradeneeded = function () {
        var d = r.result;
        if (!d.objectStoreNames.contains('queue')) d.createObjectStore('queue', { keyPath: 'id', autoIncrement: true });
        if (!d.objectStoreNames.contains('meta')) d.createObjectStore('meta');
      };
      r.onsuccess = function () { resolve(r.result); };
      r.onerror = function () { reject(r.error); };
    });
  }
  function all() {
    return db().then(function (d) {
      return new Promise(function (res) {
        var q = d.transaction('queue').objectStore('queue').getAll();
        q.onsuccess = function () { res(q.result || []); }; q.onerror = function () { res([]); };
      });
    }).catch(function () { return []; });
  }
  function del(id) {
    return db().then(function (d) {
      return new Promise(function (res) { var t = d.transaction('queue', 'readwrite'); t.objectStore('queue').delete(id); t.oncomplete = res; t.onerror = res; });
    });
  }
  function put(item) {
    return db().then(function (d) {
      return new Promise(function (res) { var t = d.transaction('queue', 'readwrite'); t.objectStore('queue').put(item); t.oncomplete = res; t.onerror = res; });
    });
  }

  /* ---------- Bandeau d'état ---------- */
  var bar;
  function ensureBar() {
    if (bar) return bar;
    bar = document.createElement('div');
    bar.id = 'ge-net-bar';
    bar.setAttribute('role', 'status');
    bar.style.cssText = 'position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:9998;display:none;max-width:92vw;' +
      'background:#0f2b21;color:#F3F6F2;border:1px solid rgba(245,184,0,.6);border-radius:10px;padding:10px 14px;font:600 13px Montserrat,sans-serif;box-shadow:0 10px 30px rgba(0,0,0,.45)';
    document.body.appendChild(bar);
    return bar;
  }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }

  function render() {
    if (!document.body) return;
    all().then(function (items) {
      var mine = items.filter(function (x) { return x.user === USER; });
      var others = items.length - mine.length;
      var errs = mine.filter(function (x) { return x.err; });
      var b = ensureBar();
      var html = '';
      if (!navigator.onLine) html += '<span style="color:#FF9A4D">● Hors ligne</span> — les pages affichées sont les dernières reçues. ';
      if (mine.length) {
        html += '<b>' + mine.length + '</b> saisie(s) en attente d\'envoi' + (errs.length ? ' dont <b style="color:#ff8a8a">' + errs.length + ' refusée(s)</b>' : '') +
          ' · <a href="#" id="ge-q-show" style="color:#ffce61">voir</a>' + (navigator.onLine ? ' · <a href="#" id="ge-q-send" style="color:#ffce61">envoyer</a>' : '');
      }
      if (others && !USER) html += ' ' + others + ' saisie(s) d\'un autre compte attendent sa reconnexion sur cet appareil.';
      b.innerHTML = html;
      b.style.display = html ? 'block' : 'none';
      var s = document.getElementById('ge-q-send'); if (s) s.onclick = function (e) { e.preventDefault(); flush(true); };
      var v = document.getElementById('ge-q-show'); if (v) v.onclick = function (e) { e.preventDefault(); showList(mine); };
    });
  }

  function showList(items) {
    var old = document.getElementById('ge-q-list'); if (old) old.remove();
    var box = document.createElement('div');
    box.id = 'ge-q-list';
    box.style.cssText = 'position:fixed;inset:10vh 4vw auto 4vw;max-width:640px;margin:0 auto;z-index:9999;max-height:70vh;overflow:auto;' +
      'background:#0f2b21;color:#F3F6F2;border:1px solid rgba(245,184,0,.6);border-radius:12px;padding:16px;font:14px Montserrat,sans-serif;box-shadow:0 20px 50px rgba(0,0,0,.6)';
    var rows = items.map(function (x) {
      var d = new Date(x.at);
      return '<tr><td style="padding:6px 4px">' + esc(d.toLocaleString('fr-FR')) + '</td><td style="padding:6px 4px">' + esc((x.page || x.url).replace(/^\/app\//, '').replace(/\/$/, '')) + '</td>' +
        '<td style="padding:6px 4px;color:' + (x.err ? '#ff8a8a' : '#C3D3C9') + '">' + esc(x.err || 'en attente') + '</td>' +
        '<td style="padding:6px 4px"><button data-id="' + x.id + '" style="background:none;border:1px solid #DC3545;color:#ff8a8a;border-radius:6px;padding:4px 8px;cursor:pointer">Abandonner</button></td></tr>';
    }).join('');
    box.innerHTML = '<div style="display:flex;align-items:center;margin-bottom:8px"><b style="font:700 18px Oswald,sans-serif;color:#F5B800">Saisies en attente d\'envoi</b><span style="flex:1"></span>' +
      '<button id="ge-q-close" aria-label="Fermer" style="background:none;border:1px solid rgba(255,255,255,.2);color:#F3F6F2;border-radius:6px;padding:4px 10px;cursor:pointer">✕</button></div>' +
      (rows ? '<table style="width:100%;border-collapse:collapse;font-size:13px">' + rows + '</table>' : '<p>Aucune.</p>') +
      '<p style="color:#C3D3C9;font-size:12px">Elles partent automatiquement au retour du réseau, dans l\'ordre où elles ont été faites. Une saisie « refusée » a été rejetée par le serveur (droits, session expirée…) : refaites-la ou abandonnez-la.</p>';
    document.body.appendChild(box);
    document.getElementById('ge-q-close').onclick = function () { box.remove(); };
    Array.prototype.forEach.call(box.querySelectorAll('button[data-id]'), function (btn) {
      btn.onclick = function () {
        if (!confirm('Abandonner définitivement cette saisie ? Elle ne sera jamais envoyée.')) return;
        del(Number(btn.getAttribute('data-id'))).then(function () { box.remove(); render(); });
      };
    });
  }

  /* ---------- Renvoi au retour du réseau ---------- */
  function flush(manual) {
    if (sending || !navigator.onLine || !USER) return;
    sending = true;
    all().then(function (items) {
      var mine = items.filter(function (x) { return x.user === USER && (manual || !x.err); });
      var sent = 0;
      var chain = Promise.resolve(true);
      mine.forEach(function (x) {
        chain = chain.then(function (go) {
          if (!go) return false;
          return fetch(x.url, { method: 'POST', body: new Blob([x.body], { type: x.ct }), credentials: 'same-origin', redirect: 'follow' })
            .then(function (r) {
              if (/\/login/.test(r.url)) { x.err = 'Reconnexion nécessaire'; return put(x).then(function () { return false; }); }
              if (r.ok) { sent++; return del(x.id).then(function () { return true; }); }
              x.err = 'Refusée par le serveur (' + r.status + ')';
              return put(x).then(function () { return true; });
            })
            .catch(function () { return false; });                  // réseau reperdu : on arrête
        });
      });
      return chain.then(function () {
        sending = false;
        render();
        if (sent) {
          var b = ensureBar();
          b.innerHTML = '✓ ' + sent + ' saisie(s) envoyée(s). <a href="" style="color:#ffce61">Actualiser la page</a>';
          b.style.display = 'block';
        }
      });
    }).catch(function () { sending = false; });
  }

  /* ---------- Démarrage ---------- */
  function warm() {
    if (!navigator.serviceWorker || !navigator.serviceWorker.controller || !navigator.onLine) return;
    var seen = {}, urls = [];
    Array.prototype.forEach.call(document.querySelectorAll('.ge-side-link[href], .ge-tab[href], .ge-sub-tab[href], a.ge-nav-link[href], nav a[href^="/app/"]'), function (a) {
      var u = a.getAttribute('href');
      if (u && u.indexOf('/app/') === 0 && !seen[u] && u.indexOf('export=') < 0) { seen[u] = 1; urls.push(u); }
    });
    if (urls.length) navigator.serviceWorker.controller.postMessage({ type: 'warm', urls: urls });
  }

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).then(function () {
      return navigator.serviceWorker.ready;
    }).then(function (reg) {
      if (reg.active) {
        if (USER) reg.active.postMessage({ type: 'user', user: USER });
        else reg.active.postMessage({ type: 'clear-pages' });   // page de connexion : on efface les pages de l'ancienne session
      }
      if (USER) setTimeout(warm, 4000);
    }).catch(function () {});
  }
  window.addEventListener('online', function () { render(); flush(false); });
  window.addEventListener('offline', render);
  document.addEventListener('DOMContentLoaded', function () { render(); flush(false); });
  if (document.readyState !== 'loading') { render(); flush(false); }
  setInterval(function () { flush(false); }, 60000);

  window.geOfflinePending = function () {
    return all().then(function (items) { return items.filter(function (x) { return x.user === USER; }).length; });
  };
})();
