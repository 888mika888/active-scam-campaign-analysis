# Trace the scope analysis on a file. Usage: python -I dbg_deob.py <file>
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deob
from jsfmt import tokenize
s = open(sys.argv[1], encoding='utf-8').read()
toks = tokenize(s)
st = deob.Analysis(toks)
d = deob.Deob()
d.find_table(st)
d.find_decoder(st)
cond = d.find_rotation(st)
print('decoder=%s off=%s offset=%s cond=%s' % (d.decoder_name, d.decoder_off, d.offset, cond))
cs, ce = cond
for k in range(cs, ce):
    t = toks[k]
    if t.type == 'name' and t.value not in ('parseInt',):
        decl = st.resolve(t.value, k)
        print('token %d %r enc=%s -> decl=%s' % (k, t.value, st.enc[k], None if decl is None else (decl.name, decl.kind, decl.pos, decl.body, decl.off)))
        if decl is not None and decl.kind == 'function':
            print('   params=%s info=%s' % (st.params.get(decl.body), d.wrapper_info(st, decl)))
            b = decl.body
            print('   body tokens:', ' '.join(x.value for x in toks[b:b + 12]))
print('params map sample:', list(st.params.items())[:8])
