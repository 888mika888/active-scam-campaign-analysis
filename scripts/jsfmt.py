#!/usr/bin/env python3
"""Tokenizer-based pretty lister and string extractor for minified JavaScript.

The input is treated as untrusted TEXT only. Nothing is executed or evaluated.
Usage:
    python -I jsfmt.py <input.js> <out.pretty.js> <out.map.tsv> <out.strings.txt>
"""
import hashlib
import re
import sys

KEYWORDS_BEFORE_REGEX = {
    'return', 'typeof', 'instanceof', 'in', 'of', 'new', 'delete', 'void',
    'throw', 'case', 'do', 'else', 'yield', 'await',
}
PUNCT = sorted([
    '>>>=', '...', '===', '!==', '**=', '<<=', '>>=', '>>>', '&&=', '||=', '??=',
    '=>', '==', '!=', '<=', '>=', '&&', '||', '??', '?.', '++', '--', '+=', '-=',
    '*=', '%=', '&=', '|=', '^=', '**', '<<', '>>',
    '{', '}', '(', ')', '[', ']', ';', ',', '<', '>', '+', '-', '*', '/', '%',
    '&', '|', '^', '!', '~', '?', ':', '=', '.', '#', '@',
], key=len, reverse=True)
NUM_RE = re.compile(
    r'0[xX][0-9a-fA-F_]+n?|0[bB][01_]+n?|0[oO][0-7_]+n?|'
    r'(?:\d[\d_]*(?:\.\d[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?n?')
NAME_RE = re.compile(r'(?:[\w$]|\\u[0-9a-fA-F]{4}|\\u\{[0-9a-fA-F]+\})+')
GLUE_LEFT = {'tmpl_part', 'tmpl_end', 'tmpl_end_brace'}
GLUE_RIGHT = {'tmpl_start', 'tmpl_part'}
ASI_KEYWORDS = {'return', 'throw', 'break', 'continue', 'yield'}


class Tok:
    __slots__ = ('type', 'value', 'off')

    def __init__(self, type_, value, off):
        self.type = type_
        self.value = value
        self.off = off

    def __repr__(self):
        return 'Tok(%s,%r,%d)' % (self.type, self.value, self.off)


def regex_allowed(prev):
    if prev is None:
        return True
    if prev.type == 'name':
        return prev.value in KEYWORDS_BEFORE_REGEX
    if prev.type in ('tmpl_start', 'tmpl_part', 'tmpl_end_brace'):
        return True
    if prev.type == 'punct':
        return prev.value not in (')', ']', '}', '++', '--')
    return False


def tokenize(s):
    toks = []
    i, n = 0, len(s)
    mode = ['code']
    tmpl_depth = []
    depth = 0
    prev = None
    if s.startswith('#!'):
        j = s.find('\n')
        j = n if j < 0 else j
        toks.append(Tok('comment', s[:j], 0))
        i = j
    while i < n:
        if mode[-1] == 'tmpl':
            j = i
            closed = False
            while j < n:
                if s[j] == '\\':
                    j += 2
                    continue
                if s[j] == '`':
                    toks.append(Tok('tmpl_end', s[i:j + 1], i))
                    i = j + 1
                    mode.pop()
                    tmpl_depth.pop()
                    closed = True
                    break
                if s[j] == '$' and s[j + 1:j + 2] == '{':
                    toks.append(Tok('tmpl_part', s[i:j + 2], i))
                    i = j + 2
                    mode.append('code')
                    closed = True
                    break
                j += 1
            if closed:
                continue
            toks.append(Tok('tmpl_end', s[i:n], i))
            break
        c = s[i]
        if c.isspace() or c in '\ufeff':
            i += 1
            continue
        if c == '/' and i + 1 < n and s[i + 1] == '/':
            j = s.find('\n', i)
            j = n if j < 0 else j
            toks.append(Tok('comment', s[i:j], i))
            i = j
            continue
        if c == '/' and i + 1 < n and s[i + 1] == '*':
            j = s.find('*/', i + 2)
            j = n if j < 0 else j + 2
            toks.append(Tok('comment', s[i:j], i))
            i = j
            continue
        if c in '"\'':
            j = i + 1
            while j < n and s[j] != c:
                if s[j] == '\\':
                    j += 1
                j += 1
            j = min(j + 1, n)
            tok = Tok('str', s[i:j], i)
        elif c == '`':
            tok = Tok('tmpl_start', '`', i)
            i += 1
            toks.append(tok)
            mode.append('tmpl')
            tmpl_depth.append(depth)
            continue
        elif c == '/':
            if regex_allowed(prev):
                j = i + 1
                in_class = False
                while j < n:
                    ch = s[j]
                    if ch == '\\':
                        j += 2
                        continue
                    if in_class:
                        in_class = ch != ']'
                    elif ch == '[':
                        in_class = True
                    elif ch == '/':
                        break
                    elif ch in '\n\r':
                        break
                    j += 1
                j = min(j, n)
                k = j + 1
                while k < n and s[k].isalpha():
                    k += 1
                tok = Tok('regex', s[i:k], i)
                j = k
            else:
                tok = Tok('punct', '/', i)
                j = i + 1
        elif c.isdigit() or (c == '.' and i + 1 < n and s[i + 1].isdigit()):
            m = NUM_RE.match(s, i)
            tok = Tok('num', m.group(0), i)
            j = m.end()
        elif c == '#' and i + 1 < n and (s[i + 1].isalpha() or s[i + 1] in '_$\\'):
            m = NAME_RE.match(s, i + 1)
            tok = Tok('name', s[i:m.end()], i)
            j = m.end()
        elif c.isalpha() or c in '_$\\':
            m = NAME_RE.match(s, i)
            if m is None:
                # Unusual character: emit it as a one-char token instead of aborting the listing.
                toks.append(Tok('unknown', c, i))
                sys.stderr.write('WARN unknown char %r at offset %d: %r\n' % (c, i, s[max(0, i - 30):i + 30]))
                prev = toks[-1]
                i += 1
                continue
            tok = Tok('name', m.group(0), i)
            j = m.end()
        else:
            for p in PUNCT:
                if s.startswith(p, i):
                    tok = Tok('punct', p, i)
                    break
            j = i + len(tok.value)
        toks.append(tok)
        if tok.type == 'punct':
            if tok.value == '{':
                depth += 1
            elif tok.value == '}':
                if tmpl_depth and tmpl_depth[-1] == depth:
                    # Closes a ${...} expression. The template itself is still open, so its
                    # depth record stays until the final backtick (tmpl_end).
                    tok.type = 'tmpl_end_brace'
                    mode.append('tmpl')
                else:
                    depth -= 1
        prev = tok
        i = j
    return toks


ESC_RE = re.compile(r'\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[\s\S])')
SIMPLE = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f', 'v': '\v', '0': '\0'}


def unescape(body):
    def rep(m):
        e = m.group(1)
        if e[0] == 'u' or e[0] == 'x':
            try:
                return chr(int(e.lstrip('ux{}'), 16))
            except ValueError:
                return m.group(0)
        if e[0] == '\n':
            return ''
        return SIMPLE.get(e, e)
    return ESC_RE.sub(rep, body)


def needs_space(a, b):
    if b.type in GLUE_LEFT or a.type in GLUE_RIGHT:
        return False
    if a.type == 'comment' or b.type == 'comment':
        return True
    if a.type == 'punct' and a.value == '}' and b.type in ('name', 'str', 'num', 'regex'):
        return True
    if a.type in ('name', 'num') and b.type in ('name', 'num'):
        return True
    if a.type == 'punct' and b.type == 'punct' and a.value in ('+', '-') and b.value in ('+', '-'):
        return True
    # a folded number token may carry its own sign: `- -562` must not print as `--562`
    if b.type == 'num' and b.value[:1] in '+-' and a.type == 'punct' and a.value in ('+', '-', '++', '--'):
        return True
    if a.type == 'regex' and b.type == 'name':
        # `/x/ in o`: without the space the name would be read back as regex flags
        return True
    return False


def pretty(toks):
    out = []
    maprows = []
    ind = 0
    line = []
    line_first_off = None

    def flush():
        nonlocal line, line_first_off
        if line:
            text = ''.join(line)
            out.append('  ' * ind + text)
            maprows.append('%d\t%d\t%s' % (len(out), line_first_off, hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:12]))
            line = []
            line_first_off = None

    prev = None
    k = 0
    count = len(toks)
    while k < count:
        t = toks[k]
        nxt = toks[k + 1] if k + 1 < count else None
        if t.type == 'comment' and t.value.startswith('//'):
            flush()
            out.append('  ' * ind + t.value)
            maprows.append('%d\t%d\t%s' % (len(out), t.off, 'comment'))
            prev = t
            k += 1
            continue
        if t.type == 'punct' and t.value == '}':
            boundary = nxt is not None and nxt.type in ('tmpl_part', 'tmpl_end', 'tmpl_end_brace')
            asi_unsafe = prev is not None and prev.type == 'name' and prev.value in ASI_KEYWORDS
            if line and not boundary and not asi_unsafe:
                flush()
                ind = max(ind - 1, 0)
                line.append('}')
                line_first_off = t.off
            else:
                if not line:
                    ind = max(ind - 1, 0)
                    line_first_off = t.off
                if prev is not None and needs_space(prev, t):
                    line.append(' ')
                line.append('}')
            prev = t
            k += 1
            continue
        if not line:
            line_first_off = t.off
        elif prev is not None and needs_space(prev, t):
            line.append(' ')
        line.append(t.value)
        if t.type == 'punct' and t.value in ('{', ';'):
            if t.value == '{' and nxt is not None and nxt.type == 'punct' and nxt.value == '}':
                k += 1
                continue
            flush()
            if t.value == '{':
                ind += 1
        elif t.type == 'comment':
            flush()
        prev = t
        k += 1
    flush()
    return '\n'.join(out) + '\n', maprows


def extract(toks):
    rows = []
    for t in toks:
        if t.type == 'str':
            rows.append((t.off, 'str', unescape(t.value[1:-1])))
        elif t.type in ('tmpl_part', 'tmpl_end'):
            raw = t.value[:-2] if t.type == 'tmpl_part' else t.value[:-1]
            if raw.strip():
                rows.append((t.off, 'tmpl', unescape(raw)))
        elif t.type == 'comment':
            rows.append((t.off, 'comment', t.value))
        elif t.type == 'regex':
            rows.append((t.off, 'regex', t.value))
    return rows


def main():
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    src, out_js, out_map, out_strings = sys.argv[1:5]
    with open(src, 'r', encoding='utf-8', errors='surrogateescape') as fh:
        s = fh.read()
    toks = tokenize(s)
    text, maprows = pretty(toks)
    with open(out_js, 'w', encoding='utf-8', errors='replace', newline='\n') as fh:
        fh.write(text)
    with open(out_map, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('pretty_line\tsource_offset\tsha256_prefix\n')
        fh.write('\n'.join(maprows) + '\n')
    with open(out_strings, 'w', encoding='utf-8', errors='replace', newline='\n') as fh:
        for off, kind, val in extract(toks):
            fh.write('%d\t%s\t%s\n' % (off, kind, val.replace('\n', '\\n').replace('\r', '\\r')))
    types = {}
    for t in toks:
        types[t.type] = types.get(t.type, 0) + 1
    names = [t.value for t in toks if t.type == 'name']
    hexnames = sorted({v for v in names if re.fullmatch(r'_0x[0-9a-fA-F]{4,8}', v)})
    sys.stderr.write('file=%s bytes=%d sha256=%s\n' % (src, len(s.encode('utf-8', 'surrogateescape')), hashlib.sha256(s.encode('utf-8', 'surrogateescape')).hexdigest()))
    sys.stderr.write('tokens=%d pretty_lines=%d types=%s\n' % (len(toks), text.count('\n'), types))
    sys.stderr.write('distinct_names=%d hex_style_names(_0x..)=%d\n' % (len(set(names)), len(hexnames)))


if __name__ == '__main__':
    main()
