// Focus-blocking site list helpers, shared by options and the service worker.

/** "https://www.YouTube.com/watch?v=1" → "youtube.com"; null if it isn't a domain. */
export function normalizeSite(input) {
  let s = (input || '').trim().toLowerCase();
  if (!s) return null;
  if (!/^[a-z]+:\/\//.test(s)) s = `https://${s}`;
  let host;
  try { host = new URL(s).hostname; } catch { return null; }
  host = host.replace(/^www\./, '').replace(/\.$/, '');
  return /^([a-z0-9-]+\.)+[a-z]{2,}$/.test(host) ? host : null;
}

/** Host-permission pattern covering a site and its subdomains. */
export const siteOrigin = (site) => `*://*.${site}/*`;
