# Show the token neighbourhood of an anchor token after each rewriting pass.
# Usage: python -I dbg_passes2.py <file> <anchor token text> <before> <after> <iterations>
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deob
from jsfmt import tokenize
s = open(sys.argv[1], encoding='utf-8').read()
anchor, before, after, iters = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
toks = tokenize(s)
d = deob.Deob()
st = deob.Analysis(toks)
d.find_table(st)
d.find_decoder(st)
d.rotate(st, d.find_rotation(st))


def show(tk):
    idx = [i for i, t in enumerate(tk) if t.value == anchor]
    if not idx:
        return '(anchor not found)'
    a = idx[0]
    return ' '.join(t.value for t in tk[max(0, a - before):a + after])


print('0 initial     :', show(toks))
for it in range(1, iters + 1):
    d.__dict__['_kcache'] = {}
    for fn in (deob.pass_decoder, deob.pass_keymap, deob.pass_dot, deob.pass_fold):
        toks, c = fn(toks, d)
        if c or fn is deob.pass_decoder:
            print('%d %-13s: %s  (changed=%d)' % (it, fn.__name__, show(toks), c))
