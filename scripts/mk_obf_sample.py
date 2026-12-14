#!/usr/bin/env python3
"""Builds a SYNTHETIC obfuscated sample with the same constructs as the real kit, plus a plain
reference version, so deob.py can be validated end to end. Everything here is our own code.

Usage: python -I mk_obf_sample.py <out_dir>
Writes <out_dir>/obf_sample.js (obfuscated) and <out_dir>/plain_ref.js (plain reference).
"""
import json
import os
import sys

ALPHA = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/"
OFFSET = 168
ROT = 137

STRINGS = {
    'LOC': 'location', 'PATH': 'pathname', 'SLICE': 'slice', 'PUSH': 'push', 'UA': 'userAgent',
    'MATCH': 'match', 'WA': 'https://wa.me/', 'Q': '?text=', 'LEN': 'length', 'OBJ': 'object',
    'FOO': 'foo', 'UPPER': 'toUpperCase', 'H1': 'hello ', 'H2': 'world',
}
# entries used by the checksum expression: parseInt() reads the leading digits
CHECK = ['12alpha', '7beta', '3gamma', '40delta', '5eps', '6zeta', '14eta', '16theta']


def b64(s):
    acc = nbits = 0
    out = ''
    for byte in s.encode('utf-8'):
        acc = (acc << 8) | byte
        nbits += 8
        while nbits >= 6:
            nbits -= 6
            out += ALPHA[(acc >> nbits) & 63]
    if nbits:
        out += ALPHA[(acc << (6 - nbits)) & 63]
    return out


def main():
    out_dir = sys.argv[1]
    original = CHECK + list(STRINGS.values())
    while len(original) < 220:
        original.append('filler%d' % len(original))
    rotated = original[ROT:] + original[:ROT]

    def T(name):
        return original.index(STRINGS[name]) + OFFSET

    nums = [int(x.rstrip('abcdefghijklmnopqrstuvwxyz')) for x in CHECK]
    # one list drives both the expected sum and the emitted condition, so they cannot drift apart.
    # terms 2 and 3 are multiplied with each other, as in the real kit.
    terms = [(1, 1), (-1, 2), (-1, 3), (1, 4), (1, 5), (1, 6), (-1, 7), (-1, 8)]
    total = nums[0] + (terms[1][0] * nums[1] / 2) * (terms[2][0] * nums[2] / 3)
    total += sum(terms[k][0] * nums[k] / terms[k][1] for k in range(3, len(terms)))
    # the rotation wrapper is `function i(n,i){return t(i- -562)}`, so its argument is
    # table index minus 562; table index = position in the original order + OFFSET

    def term(k):
        arg = k + OFFSET - 562
        return 'parseInt(i(0,%d))/%d' % (arg, terms[k][1])
    cond = '%s==%s/1+ -%s*(-%s)' % (repr(total), term(0), term(1), term(2))
    for k in range(3, len(terms)):
        cond += '+%s%s' % ('-' if terms[k][0] < 0 else '', term(k))
    arr = json.dumps([b64(x) for x in rotated], ensure_ascii=False, separators=(',', ':'))

    decoder = (
        '(function(globalStub,window){'
        'function n(){const t=' + arr + ';return(n=function(){return t})()}'
        'function t(i,e){i-=%d;const a=n();let c=a[i];'
        't.k=function(n){let t="",i="";for(let i,e,a=0,c=0;e=n.charAt(c++);~e&&(i=a%%4?64*i+e:e,a++%%4)?t+=String.fromCharCode(255&i>>(-2*a&6)):0)'
        'e="%s".indexOf(e);for(let n=0,e=t.length;e>n;n++)i+="%%"+("00"+t.charCodeAt(n).toString(16)).slice(-2);'
        'return decodeURIComponent(i)};t.c={};const r=i+a[0],o=t.c[r];return o?c=o:(c=t.k(c),t.c[r]=c),c}'
        'function i(n,i){return t(n-653)}'
        '!function(){function i(n,i){return t(i- -562)}const e=n();for(;;)try{if(%s)break;e.push(e.shift())}catch(i){e.push(e.shift())}}();'
        % (OFFSET, ALPHA + '=', cond))

    def top(name):
        # top-level wrapper is `function i(n,i){return t(n-653)}`: argument = table index + 653
        return 'i(%d)' % (T(name) + 653)

    body = []
    body.append('const out=[];')
    body.append('out[%s](window[%s][%s][%s](1,4));' % (top('PUSH'), top('LOC'), top('PATH'), top('SLICE')))
    body.append('function g1(n){function a(n,i){return t(i-93)}'
                'const k={X:"object",add:(n,t)=>n+t,eq:(n,t)=>n===t,call:(n,t,i)=>n(t,i),neq:(n,t)=>n!==t};'
                'const r=k.call(String,a(0,%d));const u=globalStub[r];' % (T('UA') + 93))
    body.append('const m=u[a(0,%d)](/x/g);' % (T('MATCH') + 93))
    body.append('out[%s](k.eq(typeof m,k.X)?"m":"nm");' % top('PUSH'))
    body.append('out[%s](k.add(k.add(%s,a(0,%d)),"hi"));' % (top('PUSH'), top('WA'), T('Q') + 93))
    body.append('out[%s](k.neq(n,"x")?"ne":"eq");}' % top('PUSH'))
    body.append('g1("y");')
    # this wrapper reads its index from the SECOND parameter, hence the leading 0
    body.append('const r2=()=>{function n(n,e){return t(e- -c)}const c=389;return n(0,%d)[n(0,%d)]()};'
                % (T('FOO') - 389, T('UPPER') - 389))
    body.append('out[%s](r2());' % top('PUSH'))
    body.append('function g2(){const i={q:"foo",w:"object"};return t(%d)+t(%d)}' % (T('H1'), T('H2')))
    body.append('out[%s](g2());' % top('PUSH'))
    body.append('const w=i;')
    body.append('out[%s](w(%d)+": "+("ab")["length"]);' % (top('PUSH'), T('LEN') + 653))
    body.append('const cfg={person:"unknown",step:{done:false},n:1};cfg.person="known";cfg.n=cfg.n+1;out.push(cfg.person+":"+cfg.n+":"+cfg.step.done);')
    body.append('out[%s](10 -1 * 2);out[%s](5 + + "3");out[%s](7 - -2);out[%s](2 * 3 + 1);'
                'out[%s](1 + 2 * 3);out[%s](-2 * 3);' % ((top('PUSH'),) * 6))
    body.append('const q="2|0|1".split("|");let c=0;for(;;){switch(q[c++]){'
                'case"0":out[%s]("zero");continue;case"1":out[%s]("one");continue;'
                'case"2":out[%s]("two");continue}break}' % (top('PUSH'), top('PUSH'), top('PUSH')))
    body.append('out[%s](("pp")+((3))+"q");' % top('PUSH'))
    body.append('console.log(out.join("|"));')
    obf = decoder + ''.join(body) + '})(globalStub,window);\n'

    plain = [
        '(function(globalStub,window){',
        'const out=[];',
        'out.push(window.location.pathname.slice(1,4));',
        'function g1(n){const r="userAgent";const u=globalStub[r];const m=u.match(/x/g);',
        'out.push(typeof m==="object"?"m":"nm");',
        'out.push("https://wa.me/"+"?text="+"hi");',
        'out.push(n!=="x"?"ne":"eq");}',
        'g1("y");',
        'const r2=()=>"foo".toUpperCase();',
        'out.push(r2());',
        'function g2(){return "hello "+"world"}',
        'out.push(g2());',
        'out.push("length"+": "+"ab".length);',
        'const cfg={person:"unknown",step:{done:false},n:1};cfg.person="known";cfg.n=cfg.n+1;out.push(cfg.person+":"+cfg.n+":"+cfg.step.done);',
        'out.push(10 -1 * 2);out.push(5 + + "3");out.push(7 - -2);out.push(2 * 3 + 1);'
        'out.push(1 + 2 * 3);out.push(-2 * 3);',
        'out.push("two");out.push("zero");out.push("one");',
        'out.push("pp"+3+"q");',
        'console.log(out.join("|"));',
        '})(globalStub,window);\n',
    ]
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'obf_sample.js'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(obf)
    with open(os.path.join(out_dir, 'plain_ref.js'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(''.join(plain))
    print('entries=%d offset=%d rot=%d checksum=%r' % (len(original), OFFSET, ROT, total))


if __name__ == '__main__':
    main()
