// Self-check for deob.py: the synthetic sample, its deobfuscated version and the plain reference
// (all produced by mk_obf_sample.py and deob.py) must print the same output under identical stubs.
// All inputs are executed, so use this only on those synthetic files, never on kit code.
// Usage: node selfcheck2.js <obf_sample.js> <deobfuscated.js> <plain_ref.js>
'use strict';
const fs = require('fs');
function run(src) {
  const out = [];
  const log = (x) => out.push(String(x));
  new Function('console', 'globalStub', 'window', src)(
    { log }, { userAgent: 'xx-y' }, { location: { pathname: '/abcdef/zzz' } });
  return out.join('\n');
}
const results = process.argv.slice(2).map((p) => [p.split(/[\\/]/).pop(), run(fs.readFileSync(p, 'utf8'))]);
results.forEach(([n, r]) => console.log(n.padEnd(22), r));
const same = results.every(([, r]) => r === results[0][1]);
console.log('ALL IDENTICAL:', same);
process.exit(same ? 0 : 1);
