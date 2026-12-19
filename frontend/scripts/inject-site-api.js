// Fill in the API address in build/site-stats.js (the static pages can't
// read REACT_APP_API_URL themselves).
const fs = require('fs');
const path = require('path');
let api = (process.env.REACT_APP_API_URL || '/api').trim().replace(/\/+$/, '');
if (!/^https?:\/\//i.test(api) && !api.startsWith('/')) api = `https://${api}`;
const file = path.join(__dirname, '..', 'build', 'site-stats.js');
if (fs.existsSync(file)) {
  fs.writeFileSync(file, fs.readFileSync(file, 'utf8').replace('__MH_API__', api));
}
