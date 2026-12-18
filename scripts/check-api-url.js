#!/usr/bin/env node
// Guard for mobile builds: the native shells have no same-origin /api, so the
// API base must be baked in as an absolute https URL. Building without it
// produces an app that launches and then fails every request — fail here
// instead, before anything reaches a phone or a store.
const url = (process.env.REACT_APP_API_URL || '').trim();

function fail(msg) {
  console.error(`\n✖ ${msg}\n\n  Example:\n    REACT_APP_API_URL=https://api.madehappen.com/api npm run build:web\n`);
  process.exit(1);
}

if (!url) fail('REACT_APP_API_URL is not set — the mobile app would have no API to talk to.');
if (!/^https:\/\//.test(url)) fail(`REACT_APP_API_URL must be an absolute https:// URL (got "${url}").`);
if (!/\/api\/?$/.test(url)) fail(`REACT_APP_API_URL should end in /api (got "${url}").`);
console.log(`✓ Mobile build will call ${url}`);
