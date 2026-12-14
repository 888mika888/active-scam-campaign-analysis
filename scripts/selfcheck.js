// Self-check for jsfmt.py: the listed output must behave identically to the input.
// Both inputs are executed, so use this only on the project's own test script (selftest.js),
// never on kit code. Usage: node selfcheck.js <original> <listed>
'use strict';
const fs = require('fs');

function run(src) {
  const out = [];
  const log = (...x) => {
    const safe = x.map((v) => {
      if (typeof v === 'bigint') return v.toString() + 'n';
      return v;
    });
    out.push(JSON.stringify(safe));
  };
  new Function('console', 'a', 'z', src)({ log }, { b: 7 }, undefined);
  return out.join('\n');
}

const a = fs.readFileSync(process.argv[2], 'utf8');
const b = fs.readFileSync(process.argv[3], 'utf8');
const ra = run(a);
const rb = run(b);
console.log('outputs identical:', ra === rb);
if (ra !== rb) {
  console.log('ORIGINAL:', ra);
  console.log('LISTED:   ', rb);
  process.exit(1);
}
console.log('observed lines:', rb.split('\n').length);
