# Print the token stream around a keyword in a file. Usage: python -I dbg_tokens.py <file> <keyword> [span]
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jsfmt import tokenize
s = open(sys.argv[1], encoding='utf-8').read()
toks = tokenize(s)
kw = sys.argv[2]
span = int(sys.argv[3]) if len(sys.argv) > 3 else 14
hits = [i for i, t in enumerate(toks) if t.value == kw]
print('tokens=%d hits=%s' % (len(toks), hits))
for i in hits:
    for k in range(max(0, i - span), min(len(toks), i + span + 1)):
        print('%5d %-10s %r' % (k, toks[k].type, toks[k].value[:60]))
    print('---')
