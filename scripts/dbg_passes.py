# Show how a statement evolves through the rewriting passes.
# Usage: python -I dbg_passes.py <file> <start_token_text> <end_token_text>
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deob
from jsfmt import tokenize
s = open(sys.argv[1], encoding='utf-8').read()
start_txt, end_txt = sys.argv[2], sys.argv[3]
toks = tokenize(s)
d = deob.Deob()
st = deob.Analysis(toks)
d.find_table(st)
d.find_decoder(st)
d.rotate(st, d.find_rotation(st))


def window(tk):
    idx = [i for i, t in enumerate(tk) if t.value == start_txt and i + 1 < len(tk) and tk[i + 1].value == '=']
    if not idx:
        idx = [i for i, t in enumerate(tk) if t.value == start_txt]
    if not idx:
        return '(start token not found)'
    a = idx[0]
    # show the statement that FOLLOWS the anchor statement
    while a < len(tk) and tk[a].value != end_txt:
        a += 1
    a += 1
    b = a
    while b < len(tk) and tk[b].value != end_txt:
        b += 1
    return ' '.join('%s[%s]' % (t.value, t.type[:3]) for t in tk[a:b + 1])


print('0 initial      :', window(toks))
for it in range(1, 7):
    for fn in (deob.pass_decoder, deob.pass_keymap, deob.pass_dot, deob.pass_fold):
        toks, c = fn(toks, d)
        print('%d %-13s: %s  (changed=%d)' % (it, fn.__name__, window(toks), c))
