/*
 * Google Analytics, only with consent. Nothing from Google loads until the
 * visitor presses "Accept" on the banner; the choice is kept in localStorage.
 * Not shown inside the iOS app. Change of mind: mhAnalytics.reset() (the
 * "Cookie settings" link on the privacy page) shows the banner again.
 */
(function () {
  var GA_ID = 'G-5MZ4MWCVXR';
  var KEY = 'mh-analytics-consent';   // 'granted' | 'denied'
  var cap = window.Capacitor;
  if (cap && cap.isNativePlatform && cap.isNativePlatform()) return;

  function store(v) { try { localStorage.setItem(KEY, v); } catch (e) {} }
  function read() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }

  var loaded = false;
  function load() {
    if (loaded) return;
    loaded = true;
    window.dataLayer = window.dataLayer || [];
    window.gtag = function () { window.dataLayer.push(arguments); };
    window.gtag('js', new Date());
    window.gtag('config', GA_ID);
    var s = document.createElement('script');
    s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + GA_ID;
    document.head.appendChild(s);
  }

  function clearGaCookies() {
    document.cookie.split(';').forEach(function (c) {
      var name = c.split('=')[0].trim();
      if (name.indexOf('_ga') === 0) {
        var host = location.hostname.replace(/^www\./, '');
        ['', '; domain=' + location.hostname, '; domain=.' + host].forEach(function (d) {
          document.cookie = name + '=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/' + d;
        });
      }
    });
  }

  function banner() {
    if (document.getElementById('mh-consent')) return;
    var el = document.createElement('div');
    el.id = 'mh-consent';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-label', 'Cookie choice');
    el.style.cssText = 'position:fixed;left:16px;right:16px;bottom:16px;z-index:2147483000;max-width:520px;margin:0 auto;' +
      'background:#1a1208;color:rgba(255,255,255,.85);border:1px solid rgba(249,115,22,.3);border-radius:14px;' +
      'padding:14px 16px;box-shadow:0 8px 30px rgba(0,0,0,.4);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif;' +
      'display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px';
    el.innerHTML =
      '<span style="flex:1 1 260px">Can we count visits with Google Analytics? It sets cookies and helps us see what’s useful. ' +
      '<a href="/privacy.html#cookies" style="color:#fdba74">Privacy</a></span>' +
      '<span style="display:flex;gap:8px;margin-left:auto">' +
      '<button type="button" data-v="denied" style="background:transparent;color:inherit;border:1px solid rgba(255,255,255,.25);border-radius:8px;padding:8px 14px;font:inherit;cursor:pointer">No thanks</button>' +
      '<button type="button" data-v="granted" style="background:#f97316;color:#fff;border:0;border-radius:8px;padding:8px 14px;font:inherit;font-weight:700;cursor:pointer">Accept</button>' +
      '</span>';
    el.addEventListener('click', function (e) {
      var v = e.target && e.target.getAttribute && e.target.getAttribute('data-v');
      if (!v) return;
      store(v);
      el.remove();
      if (v === 'granted') load();
    });
    document.body.appendChild(el);
  }

  window.mhAnalytics = {
    reset: function () {
      try { localStorage.removeItem(KEY); } catch (e) {}
      clearGaCookies();
      if (loaded) { location.reload(); return; }
      banner();
    }
  };

  var choice = read();
  if (choice === 'granted') load();
  else if (choice !== 'denied') {
    if (document.body) banner();
    else document.addEventListener('DOMContentLoaded', banner);
  }
})();
