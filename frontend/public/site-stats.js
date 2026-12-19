/* happen website counts: visits, where people came from, and what they
   click. Counts only. No cookies, nothing that identifies a person.
   The API address is filled in at build time (scripts/inject-site-api.js). */
(function () {
  var API = '__MH_API__';
  if (!API || API.indexOf('__') === 0) return;
  try { if (window.localStorage.getItem('mh_no_stats')) return; } catch (e) { /* ignore */ }
  var me = document.currentScript;
  var page = (me && me.getAttribute('data-page')) || 'home';
  var ss = window.sessionStorage, ls = window.localStorage;
  function get(store, k) { try { return store.getItem(k); } catch (e) { return null; } }
  function set(store, k, v) { try { store.setItem(k, v); } catch (e) { /* private mode */ } }
  var qs = new URLSearchParams(location.search);
  var src = get(ss, 'mh_src');
  if (!src) {
    var ref = '';
    try { ref = document.referrer ? new URL(document.referrer).hostname : ''; } catch (e) { ref = ''; }
    src = qs.get('utm_source') || qs.get('ref') || ref || 'direct';
    set(ss, 'mh_src', src);
  }
  // Remember where someone first came from (30 days) so a sign-up can say.
  try {
    var first = JSON.parse(get(ls, 'mh_src') || 'null');
    if (!first || Date.now() - first.t > 30 * 864e5) set(ls, 'mh_src', JSON.stringify({ s: src, t: Date.now() }));
  } catch (e) { set(ls, 'mh_src', JSON.stringify({ s: src, t: Date.now() })); }
  var w = window.innerWidth || 1024;
  var device = w < 700 ? 'phone' : (w < 1100 ? 'tablet' : 'desktop');
  function send(event, key) {
    try {
      fetch(API + '/site/event', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive: true,
        body: JSON.stringify({ page: page, event: event, key: key || '', src: src, device: device }),
      }).catch(function () {});
    } catch (e) { /* never get in the way */ }
  }
  if (!get(ss, 'mh_seen_' + page)) { send('visit'); set(ss, 'mh_seen_' + page, '1'); }
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest && e.target.closest('a, button');
    if (!a) return;
    var label = (a.getAttribute('data-track') || a.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 50);
    if (!label) label = a.getAttribute('aria-label') || 'link';
    var sec = a.closest('section[id], header, nav, footer');
    var where = sec ? (sec.id || sec.tagName.toLowerCase()) : 'page';
    send('click', where + ': ' + label);
  }, true);
})();
