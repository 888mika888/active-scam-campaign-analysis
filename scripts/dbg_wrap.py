# Explain why one wrapper call is or is not decoded.
# The call is located by its index literal, as in `w(0, 810)`.
# Usage: python -I dbg_wrap.py <file> <index literal, e.g. 810>
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deob
from jsfmt import tokenize
s = open(sys.argv[1], encoding='utf-8').read()
toks = tokenize(s)
d = deob.Deob()
st = deob.Analysis(toks)
d.find_table(st)
d.find_decoder(st)
d.rotate(st, d.find_rotation(st))
target = sys.argv[2]
for i, t in enumerate(toks):
    if t.type == 'num' and t.value == target and toks[i - 1].value == ',' and toks[i - 2].value == '0':
        name = toks[i - 4]
        print('call at token %d: %s ( 0 , %s )  preceded by %r' % (i - 4, name.value, target, toks[i - 5].value))
        decl = st.resolve(name.value, i - 4)
        print('  resolve(%r) ->' % name.value, None if decl is None else (decl.name, decl.kind, 'pos', decl.pos, 'body', decl.body, 'off', decl.off))
        if decl is None:
            continue
        if decl.kind != 'function':
            print('  not a function declaration, so not treated as a wrapper')
            continue
        b = decl.body
        print('  body tokens:', ' '.join(x.value for x in toks[b - 4:b + 14]))
        print('  params:', st.params.get(b))
        print('  b+1 return?', st.is_name(b + 1, 'return'), ' b+2 is decoder name?', st.is_name(b + 2, d.decoder_name), ' b+3 ( ?', st.is_punct(b + 3, '('))
        if st.is_name(b + 2, d.decoder_name):
            tgt = st.resolve(d.decoder_name, b + 2)
            print('  decoder name resolves to:', None if tgt is None else (tgt.name, tgt.kind, tgt.off), ' expected off', d.decoder_off)
            if tgt is not None and tgt.kind != 'function':
                # find which declaration shadows it
                pair = st.scope_of(b + 2)
                while pair is not None:
                    lst = st.decls.get((pair, d.decoder_name))
                    if lst:
                        for x in lst:
                            print('    shadowing decl at scope %r: kind=%s pos=%d  context=%s' % (pair, x.kind, x.pos, ' '.join(y.value for y in toks[max(0, x.pos - 6):x.pos + 4])))
                        break
                    pair = st.parent_override.get(pair, st.parent_extra.get(pair, st.parent.get(pair)))
        print('  wrapper_info:', d.wrapper_info(st, decl))
        break
