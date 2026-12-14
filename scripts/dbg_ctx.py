# Print the raw source around the n-th occurrence of a literal string in a file.
# Usage: python -I dbg_ctx.py <file> <needle> <occurrence> <before> <after>
import sys
s = open(sys.argv[1], encoding='utf-8').read()
needle, occ, before, after = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
i = -1
for _ in range(occ + 1):
    i = s.find(needle, i + 1)
    if i < 0:
        sys.exit('not found')
print(s[max(0, i - before):i + after])
