const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '../../app/static');
const built = JSON.parse(fs.readFileSync(path.join(root, 'min/manifest.json')));

// A script or style as visitors get it: the minified copy, or the file itself if it has changed since `npm run build`.
function served(name) {
  const source = fs.readFileSync(path.join(root, name));
  const current = built[name] === crypto.createHash('sha256').update(source).digest('hex');
  return current ? fs.readFileSync(path.join(root, 'min', name)) : source;
}

module.exports = { served };
