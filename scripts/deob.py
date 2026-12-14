#!/usr/bin/env python3
"""Static deobfuscator for `javascript-obfuscator` style output.

Handles: string array (custom-alphabet base64) with checksum rotation, per-scope offset
wrapper functions, "key map" objects (literal props and tiny arrow lambdas), and constant
folding of literal expressions.

The target file is treated as TEXT only. Nothing in it reaches a JavaScript engine.
All "evaluation" below is a small Python interpreter restricted to literal expressions.

Usage:
    python -I deob.py <input.js> <out.pretty.js> <out.map.tsv> <out.strings.tsv> <out.report.txt>
Set DEOB_VERBOSE=1 to print the number of changes made by each pass.
"""
import hashlib
import json
import math
import os
import re
import struct
import sys
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jsfmt import Tok, tokenize, pretty  # noqa: E402

NAN = float('nan')
INF = float('inf')
KEYWORDS_BEFORE_PAREN = {'if', 'for', 'while', 'switch', 'catch', 'with', 'function', 'return'}
BINOPS = {
    '??': 3, '||': 4, '&&': 5, '|': 6, '^': 7, '&': 8,
    '==': 9, '!=': 9, '===': 9, '!==': 9,
    '<': 10, '>': 10, '<=': 10, '>=': 10, 'in': 10, 'instanceof': 10,
    '<<': 11, '>>': 11, '>>>': 11,
    '+': 12, '-': 12,
    '*': 13, '/': 13, '%': 13,
    '**': 14,
}
OPERAND_KEYWORDS = {'return', 'typeof', 'case', 'in', 'of', 'void', 'delete', 'new',
                    'do', 'else', 'throw', 'await', 'yield'}
ASSIGN_OPS = {'=', '+=', '-=', '*=', '/=', '%=', '&&=', '||=', '??='}
IDENT_RE = re.compile(r'[A-Za-z_$][A-Za-z0-9_$]*\Z')
RESERVED_WORDS = {
    'break', 'case', 'catch', 'class', 'const', 'continue', 'debugger', 'default', 'delete', 'do',
    'else', 'enum', 'export', 'extends', 'false', 'finally', 'for', 'function', 'if', 'import',
    'in', 'instanceof', 'new', 'null', 'return', 'super', 'switch', 'this', 'throw', 'true', 'try',
    'typeof', 'var', 'void', 'while', 'with', 'yield', 'let', 'static', 'await', 'async',
}


class Unknown(Exception):
    """Raised when an expression is not a compile-time constant this tool understands."""


class Big:
    __slots__ = ('v',)

    def __init__(self, v):
        self.v = v


# ---------------------------------------------------------------- JS value semantics

def js_truthy(v):
    if v is None or v is False:
        return False
    if v is True:
        return True
    if isinstance(v, float):
        return v == v and v != 0
    if isinstance(v, Big):
        return v.v != 0
    if isinstance(v, str):
        return len(v) > 0
    return True


def js_num_str(x):
    if x != x:
        return 'NaN'
    if x == INF:
        return 'Infinity'
    if x == -INF:
        return '-Infinity'
    if x == 0:
        return '0'
    if x == int(x) and abs(x) < 1e21:
        return str(int(x))
    s = repr(float(x))
    if 'e' in s:
        mant, exp = s.split('e')
        if '.' in mant:
            mant = mant.rstrip('0').rstrip('.')
        e = int(exp)
        return mant + 'e' + ('+' if e >= 0 else '-') + str(abs(e))
    return s


def js_to_str(v):
    if v is None:
        return 'undefined'
    if v is True:
        return 'true'
    if v is False:
        return 'false'
    if isinstance(v, float):
        return js_num_str(v)
    if isinstance(v, Big):
        return str(v.v)
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return ','.join('' if x is None else js_to_str(x) for x in v)
    raise Unknown('ToPrimitive of object')


NUM_STR_RE = re.compile(r'[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\Z')
HEX_STR_RE = re.compile(r'[+-]?0[xX][0-9a-fA-F]+\Z')


def to_num(v):
    if v is None:
        return NAN
    if v is False:
        return 0.0
    if v is True:
        return 1.0
    if isinstance(v, float):
        return v
    if isinstance(v, Big):
        raise Unknown('BigInt mixed with Number')
    if isinstance(v, str):
        s = v.strip()
        if s == '':
            return 0.0
        if HEX_STR_RE.match(s):
            return float(int(s, 16))
        if NUM_STR_RE.match(s):
            return float(s)
        if s in ('Infinity', '+Infinity'):
            return INF
        if s == '-Infinity':
            return -INF
        return NAN
    raise Unknown('ToNumber of object')


def _wrap32(x):
    x = math.fmod(math.floor(x), 4294967296.0)
    if x < 0:
        x += 4294967296.0
    return x


def to_int32(x):
    if x != x or x in (INF, -INF):
        return 0
    x = _wrap32(x)
    return int(x - 4294967296) if x >= 2147483648 else int(x)


def to_uint32(x):
    if x != x or x in (INF, -INF):
        return 0
    return int(_wrap32(x))


def js_parse_int(s, radix=None):
    s = js_to_str(s).strip()
    sign = 1
    if s[:1] and s[:1] in '+-':       # note: `'' in '+-'` is True in Python, so test for empty first
        sign = -1 if s[0] == '-' else 1
        s = s[1:]
    r = 0 if radix is None else int(to_num(radix))
    if r == 0:
        r = 16 if s[:2].lower() == '0x' else 10
    elif r == 16 and s[:2].lower() == '0x':
        s = s[2:]
    if r < 2 or r > 36:
        return NAN
    digits = '0123456789abcdefghijklmnopqrstuvwxyz'[:r]
    out = ''
    for ch in s:
        if ch.lower() in digits:
            out += ch
        else:
            break
    return float(sign * int(out, r)) if out else NAN


def js_parse_float(s):
    m = re.match(r'\s*[+-]?(Infinity|\d+\.?\d*(?:[eE][+-]?\d+)?\Z|\.\d+(?:[eE][+-]?\d+)?\Z)', js_to_str(s))
    if not m:
        return NAN
    g = m.group(0).strip()
    if g.endswith('Infinity'):
        return -INF if g.startswith('-') else INF
    return float(g)


def js_eq_strict(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, Big) != isinstance(b, Big):
        return False
    if isinstance(a, Big) and isinstance(b, Big):
        return a.v == b.v
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    if isinstance(a, float) and isinstance(b, float):
        return a == b
    return a is b


def _big_int(b):
    try:
        return int(b)
    except ValueError:
        return None


def js_eq_loose(a, b):
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool):
        return js_eq_loose(1.0 if a else 0.0, b)
    if isinstance(b, bool):
        return js_eq_loose(a, 1.0 if b else 0.0)
    if isinstance(a, str) and isinstance(b, float):
        return to_num(a) == b
    if isinstance(a, float) and isinstance(b, str):
        return a == to_num(b)
    if isinstance(a, Big) and isinstance(b, float):
        return a.v == b
    if isinstance(a, float) and isinstance(b, Big):
        return a == b.v
    if isinstance(a, str) and isinstance(b, Big):
        n = _big_int(a)
        return n is not None and n == b.v
    if isinstance(a, Big) and isinstance(b, str):
        n = _big_int(b)
        return n is not None and n == a.v
    if type(a) is type(b):
        return js_eq_strict(a, b)
    raise Unknown('loose equality of objects')


def js_binop(op, a, b):
    if op == '+':
        if isinstance(a, Big) or isinstance(b, Big):
            if isinstance(a, Big) and isinstance(b, Big):
                return Big(a.v + b.v)
            raise Unknown('BigInt mixed with Number')
        if isinstance(a, str) or isinstance(b, str):
            return js_to_str(a) + js_to_str(b)
        return to_num(a) + to_num(b)
    if op in ('-', '*', '/', '%'):
        if isinstance(a, Big) or isinstance(b, Big):
            if isinstance(a, Big) and isinstance(b, Big) and op in ('-', '*'):
                return Big(a.v - b.v) if op == '-' else Big(a.v * b.v)
            raise Unknown('BigInt arithmetic')
        x, y = to_num(a), to_num(b)
        if op == '-':
            return x - y
        if op == '*':
            return x * y
        if op == '/':
            if y == 0:
                if x != x or x == 0:
                    return NAN
                return math.copysign(INF, x) * math.copysign(1.0, y)
            return x / y
        if y == 0 or x != x or y != y or x in (INF, -INF):
            return NAN
        return math.fmod(x, y)
    if op in ('==', '!='):
        r = js_eq_loose(a, b)
        return r if op == '==' else not r
    if op in ('===', '!=='):
        r = js_eq_strict(a, b)
        return r if op == '===' else not r
    if op in ('<', '>', '<=', '>='):
        if isinstance(a, str) and isinstance(b, str):
            pass
        elif isinstance(a, Big) and isinstance(b, Big):
            a, b = float(a.v), float(b.v)
        else:
            a, b = to_num(a), to_num(b)
        if a != a or b != b:
            return False
        if op == '<':
            return a < b
        if op == '>':
            return a > b
        if op == '<=':
            return a <= b
        return a >= b
    if op in ('<<', '>>', '>>>'):
        x, y = to_int32(to_num(a)), to_uint32(to_num(b)) & 31
        if op == '<<':
            return float(to_int32(x * (2 ** y)))
        if op == '>>':
            return float(x >> y)
        return float(to_uint32(x) >> y)
    if op in ('&', '|', '^'):
        x, y = to_int32(to_num(a)), to_int32(to_num(b))
        if op == '&':
            return float(x & y)
        if op == '|':
            return float(x | y)
        return float(x ^ y)
    raise Unknown('operator ' + op)


def js_unop(op, v):
    if op == '!':
        return not js_truthy(v)
    if op == '-':
        return Big(-v.v) if isinstance(v, Big) else -to_num(v)
    if op == '+':
        return v if isinstance(v, Big) else to_num(v)
    if op == '~':
        return float(~to_int32(to_num(v)))
    if op == 'typeof':
        if isinstance(v, bool):
            return 'boolean'
        if isinstance(v, (float, Big)):
            return 'number'
        if isinstance(v, str):
            return 'string'
        return 'undefined' if v is None else 'object'
    if op == 'void':
        return None
    raise Unknown('unary ' + op)


def type_name(v):
    if isinstance(v, str):
        return 'string'
    if isinstance(v, bool):
        return 'boolean'
    if v is None:
        return 'undefined'
    if isinstance(v, (float, Big)):
        return 'number'
    return 'object'


def _int_to_base(n, radix):
    if radix < 2 or radix > 36:
        raise Unknown('radix')
    digits = '0123456789abcdefghijklmnopqrstuvwxyz'
    neg = n < 0
    n = abs(int(n))
    out = ''
    while True:
        out = digits[n % radix] + out
        n //= radix
        if n == 0:
            break
    return ('-' if neg else '') + out


def _slice_arg(a, length, default):
    if a is None:
        return default
    n = to_num(a)
    if n != n:
        return 0
    if n == INF:
        return length
    if n == -INF:
        return 0
    n = int(n)
    if n < 0:
        n += length
        return max(n, 0)
    return min(n, length)


def _clamp_index(a, length, default):
    n = default if a is None else to_num(a)
    if n != n:
        n = 0.0
    if n == INF:
        return length
    return min(max(int(n), 0), length)


# ---------------------------------------------------------------- string literal decoding

_STR_ESC = re.compile(r'\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[0-7]{1,3}|[\s\S])')
_SIMPLE_ESC = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f', 'v': '\v'}


def _unescape(body):
    def rep(m):
        whole = m.group(0)
        e = m.group(1)
        if e[0] == 'u' or e[0] == 'x':
            return chr(int(e.lstrip('ux{}'), 16))
        if e[0] == '\n':
            return ''
        if e[0] in '01234567':
            if e == '0' and len(whole) == 2:
                return '\0'
            return chr(int(e, 8))
        return _SIMPLE_ESC.get(e, e)
    return _STR_ESC.sub(rep, body)


def str_lit(tok):
    """Value of a string token; JSON first, falling back to a manual unescape."""
    try:
        return json.loads(tok.value)
    except ValueError:
        return _unescape(tok.value[1:-1])


def lit_token(value, off):
    """Turn a Python value into a single JS literal token, or None if not representable."""
    if isinstance(value, str):
        return Tok('str', json.dumps(value, ensure_ascii=False), off)
    if isinstance(value, bool):
        return Tok('name', 'true' if value else 'false', off)
    if isinstance(value, float):
        if value != value or value in (INF, -INF) or (value == 0 and math.copysign(1.0, value) < 0):
            return None
        return Tok('num', js_num_str(value), off)
    if isinstance(value, Big):
        return Tok('num', str(value.v) + 'n', off)
    if value is None:
        return Tok('name', 'undefined', off)
    return None


def is_literal_tok(t):
    return t.type in ('str', 'num') or (t.type == 'name' and t.value in ('true', 'false', 'null', 'undefined'))


# ---------------------------------------------------------------- scope analysis

class Decl:
    __slots__ = ('name', 'kind', 'pos', 'init', 'body', 'off')

    def __init__(self, name, kind, pos, init, body, off):
        self.name = name
        self.kind = kind      # 'var' | 'function' | 'other'
        self.pos = pos        # token index of the bound name
        self.init = init      # (start, end) token range of the initialiser or None
        self.body = body      # brace-open index of a function body, else None
        self.off = off        # source offset of the name token (stable identity across passes)


class Analysis:
    def __init__(self, toks):
        self.toks = toks
        n = len(toks)
        self.match = [None] * n
        stack = []
        for i, t in enumerate(toks):
            if t.type == 'punct' and t.value in '([{':
                stack.append(i)
            elif t.type == 'punct' and t.value in ')]}':
                if stack:
                    o = stack.pop()
                    self.match[o] = i
                    self.match[i] = o
        self.enc = [None] * n      # innermost brace pair (by open index) around each token
        self.parent = {}           # brace open index -> parent brace open index
        stack = []
        for i, t in enumerate(toks):
            if t.type == 'punct' and t.value == '{':
                self.parent[i] = stack[-1] if stack else None
                stack.append(i)
            elif t.type == 'punct' and t.value == '}':
                if stack:
                    stack.pop()
            self.enc[i] = stack[-1] if stack else None
        self.params = {}           # function body brace-open -> list of parameter names
        self.expr_params = {}      # (brace pair, name) -> [(start, end)] scopes of expression-bodied arrows
        self._param_decl = Decl('<arrow parameter>', 'other', -1, None, None, -1)
        # `for (let i = ...; ...; ...) { }`: the header is a scope of its own, nested between
        # the enclosing block and the loop body. Modelled as a pseudo pair id (negative).
        self.for_header = []       # (header open paren, header close paren, pseudo id, exclusive end)
        self.parent_extra = {}     # pseudo id -> enclosing brace pair
        self.parent_override = {}  # brace pair -> pseudo id of the loop it directly belongs to
        n_tok = len(toks)
        for f, t in enumerate(toks):
            if t.type == 'name' and t.value == 'for' and not self.is_name(f - 1, '.'):
                opn = f + 1
                if self.is_name(opn, 'await'):
                    opn += 1
                if not self.is_punct(opn, '(') or self.match[opn] is None:
                    continue
                close = self.match[opn]
                pseudo = -(f + 1)
                body = close + 1
                if self.is_punct(body, '{') and self.match[body] is not None:
                    end = body          # header only; the block is linked through parent_override
                else:
                    end = self._stmt_end(body)   # single statement without braces
                self.for_header.append((opn, close, pseudo, end))
                self.parent_extra[pseudo] = self.enc[opn]
                if end > body:
                    # blocks sitting directly inside a brace-less loop body chain to the loop scope
                    for b in self.parent:
                        if close < b < end and self.parent[b] == self.enc[opn]:
                            self.parent_override[b] = pseudo
        # per-token lookup table: innermost loop scope a token belongs to (None if none)
        self.for_scope = [None] * n_tok
        for opn, close, pseudo, end in sorted(self.for_header, key=lambda r: r[3] - r[0], reverse=True):
            for k in range(opn, close + 1):
                self.for_scope[k] = pseudo                      # inside the loop header
            if end > close + 1:
                outer = self.enc[opn]
                for k in range(close + 1, end):
                    if self.enc[k] == outer:
                        self.for_scope[k] = pseudo              # directly in a brace-less body
        self.decls = {}            # (scope, name) -> [Decl]
        self.decl_count = 0
        self._scan_functions()
        self._scan_expr_arrows()
        self._scan_declarations()

    def _stmt_end(self, k):
        """Index just after the statement starting at token k (used for brace-less loop bodies)."""
        toks = self.toks
        depth = 0
        i = k
        n = len(toks)
        while i < n:
            t = toks[i]
            if t.type == 'punct':
                if t.value in '([{':
                    depth += 1
                elif t.value in ')]}':
                    if depth == 0:
                        return i
                    depth -= 1
                elif depth == 0 and t.value == ';':
                    return i + 1
            i += 1
        return n

    def scope_of(self, pos):
        """Scope a token at `pos` declares into: a loop scope, or the innermost brace pair."""
        return self.for_scope[pos] if self.for_scope[pos] is not None else self.enc[pos]

    def is_punct(self, i, val):
        return 0 <= i < len(self.toks) and self.toks[i].type == 'punct' and self.toks[i].value == val

    def is_name(self, i, val=None):
        if not (0 <= i < len(self.toks)) or self.toks[i].type != 'name':
            return False
        return val is None or self.toks[i].value == val

    def split_top_level(self, s, e):
        """Ranges of comma separated items between s and e (exclusive); None for an empty item."""
        out = []
        depth = 0
        start = s
        for i in range(s, e):
            t = self.toks[i]
            if t.type == 'punct':
                if t.value in '([{':
                    depth += 1
                elif t.value in ')]}':
                    depth -= 1
                elif t.value == ',' and depth == 0:
                    out.append((start, i) if i > start else None)
                    start = i + 1
        if e > start:
            out.append((start, e))
        return out

    def binding_names(self, s, e):
        toks = self.toks
        if s >= e:
            return []
        if self.is_punct(s, '...'):
            s += 1
        if toks[s].type == 'name':
            return [toks[s].value]
        if not (self.is_punct(s, '[') or self.is_punct(s, '{')):
            return []
        names = []
        depth = 0
        want_value = False
        for i in range(s, e):
            t = toks[i]
            if t.type == 'punct':
                if t.value in '([{':
                    depth += 1
                elif t.value in ')]}':
                    depth -= 1
                elif t.value == ',' and depth == 1:
                    want_value = False
                elif t.value == ':' and depth >= 1:
                    want_value = True
                elif t.value == '=' and depth == 1:
                    break
            elif t.type == 'name' and not self.is_punct(i + 1, ':') and (depth == 1 or want_value):
                names.append(t.value)
        return names

    def _param_names(self, open_idx, close_idx):
        names = []
        for item in self.split_top_level(open_idx + 1, close_idx):
            if item:
                names.extend(self.binding_names(*item))
        return names

    def _scan_functions(self):
        toks = self.toks
        for o in self.parent:
            k = o - 1
            if k < 0:
                continue
            if self.is_punct(k, ')'):
                m = self.match[k]
                if m is None or m >= o:
                    continue
                q = m - 1
                while q >= 0 and (self.is_name(q, 'async') or self.is_punct(q, '*')):
                    q -= 1
                if q < 0:
                    continue
                if self.is_punct(q, '=>') or self.is_name(q, 'function') or (
                        toks[q].type == 'name' and toks[q].value not in KEYWORDS_BEFORE_PAREN):
                    self.params[o] = self._param_names(m, k)
            elif self.is_punct(k, '=>') and self.is_name(k - 1):
                self.params[o] = [toks[k - 1].value]

    def object_usage(self, decl):
        """How an object initialiser is used after its declaration: (passed as a value, property written).

        Inlining property reads is only safe for objects that are never handed around and never
        written to, which is what the obfuscator's constant maps look like and what ordinary
        program objects (a config that gets updated at runtime, a store) do not.
        """
        cache = self.__dict__.setdefault('_usage_cache', {})
        if decl.off in cache:
            return cache[decl.off]
        toks = self.toks
        n = len(toks)
        bare = mutated = False
        s0, e0 = decl.init
        for k in range(decl.pos + 1, n):
            t = toks[k]
            if t.type != 'name' or t.value != decl.name or s0 <= k < e0:
                continue
            if self.resolve(t.value, k) is not decl:
                continue
            if self.is_name(k - 1, 'delete'):
                mutated = True
                break
            nxt = k + 1
            if self.is_punct(nxt, '['):
                close = self.match[nxt]
                if close is None:
                    bare = True
                    break
                end = close + 1
            elif self.is_punct(nxt, '.') and self.is_name(nxt + 1):
                end = nxt + 2
            else:
                bare = True
                break
            after = toks[end] if end < n else None
            if after is not None and after.type == 'punct' and (after.value in ASSIGN_OPS or after.value in ('++', '--')):
                mutated = True
                break
        cache[decl.off] = (bare, mutated)
        return (bare, mutated)

    def _scan_expr_arrows(self):
        """Parameters of arrow functions with an expression body, e.g. `(n,t)=>n(t)`.

        There is no brace pair to hang these on, so the scope is approximated by the body
        up to the next `,` `;` `:` or closing bracket at depth 0.
        """
        toks = self.toks
        n = len(toks)
        for k, t in enumerate(toks):
            if not self.is_punct(k, '=>') or self.is_punct(k + 1, '{'):
                continue                      # block bodies are covered by the brace pairs
            j = k - 1
            if self.is_punct(j, ')') and self.match[j] is not None:
                names = self._param_names(self.match[j], j)
            elif self.is_name(j):
                names = [toks[j].value]
            else:
                continue
            depth = 0
            e = k + 1
            while e < n:
                te = toks[e]
                if te.type == 'punct':
                    if te.value in '([{':
                        depth += 1
                    elif te.value in ')]}':
                        if depth == 0:
                            break
                        depth -= 1
                    elif depth == 0 and te.value in (',', ';', ':'):
                        break
                e += 1
            pair = self.scope_of(k)
            for nm in names:
                self.expr_params.setdefault((pair, nm), []).append((k + 1, e))

    def _add_decl(self, name, kind, pos, init, body, scope=None):
        d = Decl(name, kind, pos, init, body, self.toks[pos].off)
        self.decls.setdefault((self.scope_of(pos) if scope is None else scope, name), []).append(d)
        self.decl_count += 1
        return d

    def _init_end(self, s):
        toks = self.toks
        n = len(toks)
        depth = 0
        i = s
        while i < n:
            t = toks[i]
            if t.type == 'punct':
                if t.value in '([{':
                    depth += 1
                elif t.value in ')]}':
                    if depth == 0:
                        return i
                    depth -= 1
                elif depth == 0 and t.value in (',', ';'):
                    return i
            i += 1
        return n

    def _scan_var(self, i):
        toks = self.toks
        n = len(toks)
        j = i + 1
        while j < n:
            decl = None
            if toks[j].type == 'name':
                decl = self._add_decl(toks[j].value, 'var', j, None, None)
                j += 1
            elif self.is_punct(j, '[') or self.is_punct(j, '{'):
                close = self.match[j]
                end = close + 1 if close is not None else n
                for nm in self.binding_names(j, end):
                    self._add_decl(nm, 'var', j, None, None)
                j = end
            else:
                return
            if self.is_punct(j, '=') and not self.is_punct(j + 1, '='):
                s = j + 1
                e = self._init_end(s)
                if decl is not None:
                    decl.init = (s, e)
                j = e
            if self.is_punct(j, ','):
                j += 1
                continue
            return

    def _scan_declarations(self):
        toks = self.toks
        n = len(toks)
        for o, names in self.params.items():
            for nm in names:
                self._add_decl(nm, 'other', o, None, None)
        for i, t in enumerate(toks):
            if t.type != 'name':
                continue
            if t.value in ('const', 'let', 'var'):
                if self.is_punct(i - 1, '.') or self.is_punct(i + 1, ':') or self.is_punct(i + 1, '('):
                    continue
                self._scan_var(i)
            elif t.value == 'function' and i + 1 < n and toks[i + 1].type == 'name':
                p = i + 2
                if self.is_punct(p, '(') and self.match[p] is not None and self.is_punct(self.match[p] + 1, '{'):
                    self._add_decl(toks[i + 1].value, 'function', i + 1, None, self.match[p] + 1)
            elif t.value == 'class' and i + 1 < n and toks[i + 1].type == 'name':
                self._add_decl(toks[i + 1].value, 'other', i + 1, None, None)
            elif t.value == 'catch' and self.is_punct(i + 1, '(') and self.match[i + 1] is not None:
                block = self.match[i + 1] + 1
                if self.is_punct(block, '{'):
                    for nm in self._param_names(i + 1, self.match[i + 1]):
                        # a catch parameter is bound to the catch block itself, whatever loop
                        # that block happens to sit in
                        self._add_decl(nm, 'other', block, None, None, scope=block)

    @staticmethod
    def _pick(lst, pos):
        fns = [d for d in lst if d.kind == 'function']
        if fns:
            return fns[0]
        before = [d for d in lst if d.pos <= pos]
        return before[-1] if before else lst[0]

    def resolve(self, name, pos):
        """Lexical resolution: innermost brace pair that binds `name` around token `pos`."""
        pair = self.scope_of(pos)
        while True:
            lst = self.decls.get((pair, name))
            if lst:
                return self._pick(lst, pos)
            innermost = -1
            for s, e in self.expr_params.get((pair, name), ()):
                if s <= pos < e and s > innermost:
                    innermost = s
            if innermost >= 0:
                return self._param_decl
            if pair is None:
                return None
            if pair in self.parent_override:
                pair = self.parent_override[pair]
            elif pair in self.parent_extra:
                pair = self.parent_extra[pair]
            else:
                pair = self.parent.get(pair)


def arrow_info(st, s, e):
    """If tokens [s,e) are a simple arrow function: (params, body_start, body_end), else None."""
    toks = st.toks
    if s >= e:
        return None
    if st.is_punct(s, '('):
        close = st.match[s]
        if close is None or not st.is_punct(close + 1, '=>'):
            return None
        params = []
        for item in st.split_top_level(s + 1, close):
            if item is not None and item[1] - item[0] == 1 and toks[item[0]].type == 'name':
                params.append(toks[item[0]].value)
            else:
                params.append(None)
        bs = close + 2
    elif toks[s].type == 'name' and st.is_punct(s + 1, '=>'):
        params = [toks[s].value]
        bs = s + 2
    else:
        return None
    if bs >= e or st.is_punct(bs, '{') or any(p is None for p in params):
        return None
    for k in range(bs, e):
        t = toks[k]
        if t.type == 'punct' and t.value in ('=>', '=', '++', '--'):
            return None
        if t.type == 'name' and t.value in ('function', 'class', 'new'):
            return None
    return (params, bs, e)


# ---------------------------------------------------------------- literal expression interpreter

class Ev:
    def __init__(self, deob, st, env, depth, stack=frozenset()):
        self.d = deob
        self.st = st
        self.toks = st.toks
        self.env = env
        self.depth = depth
        self.stack = stack

    def expr(self, i, j):
        """Comma sequence of (possibly assigned / ternary) expressions; value of the last one."""
        if self.depth > 80:
            raise Unknown('nesting too deep')
        v, i = self.assign(i, j)
        while i < j and self.st.is_punct(i, ','):
            v, i = self.assign(i + 1, j)
        return v, i

    def assign(self, i, j):
        start = i
        v, i = self.cond(i, j)
        if i < j and self.toks[i].type == 'punct' and self.toks[i].value in ASSIGN_OPS:
            if self.st.is_punct(i, '=') and i == start + 1 and self.toks[start].type == 'name' \
                    and not self.st.is_punct(i + 1, '='):
                # only the pattern `(x = <const>, x - 994)` used for decoder indices:
                # a bare identifier on the left, right side fully constant
                rhs, i = self.assign(i + 1, j)
                self.env = dict(self.env)
                self.env[self.toks[start].value] = rhs
                return rhs, i
            raise Unknown('assignment')
        if i < j and self.st.is_punct(i, '?'):
            a, i = self.assign(i + 1, j)
            if not self.st.is_punct(i, ':'):
                raise Unknown('ternary')
            b, i = self.assign(i + 1, j)
            return (a if js_truthy(v) else b), i
        return v, i

    def cond(self, i, j):
        return self.binary(i, j, 0)

    def binary(self, i, j, minp):
        left, i = self.unary(i, j)
        while i < j:
            t = self.toks[i]
            op = t.value if (t.type == 'punct' or (t.type == 'name' and t.value in ('in', 'instanceof'))) else None
            p = BINOPS.get(op)
            if p is None or p < minp:
                break
            right, i = self.binary(i + 1, j, p if op == '**' else p + 1)
            if op in ('&&', '||', '??'):
                take = (op == '&&' and js_truthy(left)) or (op == '||' and not js_truthy(left)) or (op == '??' and left is not None)
                left = right if take else left
            else:
                left = js_binop(op, left, right)
        return left, i

    def unary(self, i, j):
        if i >= j:
            raise Unknown('unexpected end')
        t = self.toks[i]
        if t.type == 'punct' and t.value in ('!', '-', '+', '~'):
            v, i = self.unary(i + 1, j)
            return js_unop(t.value, v), i
        if t.type == 'name' and t.value in ('typeof', 'void'):
            v, i = self.unary(i + 1, j)
            return js_unop(t.value, v), i
        if t.type == 'name' and t.value in ('await', 'yield', 'new', 'delete'):
            raise Unknown('operator ' + t.value)
        if t.type == 'punct' and t.value in ('++', '--', '...', '=', '=>'):
            raise Unknown('operator ' + t.value)
        return self.postfix(i, j)

    def args(self, opn, close):
        out = []
        for item in self.st.split_top_level(opn + 1, close):
            if item is None:
                out.append(None)
                continue
            v, end = self.expr(item[0], item[1])
            if end != item[1]:
                raise Unknown('argument')
            out.append(v)
        return out

    def postfix(self, i, j):
        v, i = self.primary(i, j)
        while i < j:
            if self.st.is_punct(i, '.') and self.st.is_name(i + 1):
                name = self.toks[i + 1].value
                if i + 2 < j and self.st.is_punct(i + 2, '('):
                    close = self.st.match[i + 2]
                    if close is None or close >= j:
                        raise Unknown('call')
                    v = self.method(v, name, self.args(i + 2, close))
                    i = close + 1
                else:
                    v = self.prop(v, name)
                    i += 2
            elif self.st.is_punct(i, '['):
                close = self.st.match[i]
                if close is None or close >= j:
                    raise Unknown('index')
                idx, end = self.expr(i + 1, close)
                if end != close:
                    raise Unknown('index expression')
                v = self.index(v, idx)
                i = close + 1
            else:
                break
        return v, i

    def prop(self, v, name):
        if isinstance(v, (str, list)) and name == 'length':
            return float(len(v))
        raise Unknown('property %s on %s' % (name, type_name(v)))

    def index(self, v, idx):
        if isinstance(v, (str, list)):
            if isinstance(idx, float) and idx == int(idx) and 0 <= int(idx) < len(v):
                return v[int(idx)]
            if isinstance(idx, str):
                return self.prop(v, idx)
            return None
        raise Unknown('index on %s' % type_name(v))

    def method(self, v, name, a):
        arg0 = a[0] if a else None
        if isinstance(v, str):
            L = len(v)
            if name == 'charAt':
                k = _clamp_index(arg0, L, 0.0)
                return v[k] if k < L else ''
            if name == 'charCodeAt':
                k = _clamp_index(arg0, L, 0.0)
                return float(ord(v[k])) if k < L else NAN
            if name == 'codePointAt':
                k = _clamp_index(arg0, L, 0.0)
                return float(ord(v[k])) if k < L else None
            if name == 'at':
                k = int(to_num(arg0)) if a else 0
                k += L if k < 0 else 0
                return v[k] if 0 <= k < L else None
            if name == 'indexOf':
                return float(v.find(js_to_str(arg0), _clamp_index(a[1] if len(a) > 1 else None, L, 0.0)))
            if name == 'lastIndexOf':
                return float(v.rfind(js_to_str(arg0)))
            if name == 'includes':
                return js_to_str(arg0) in v
            if name == 'startsWith':
                return v.startswith(js_to_str(arg0))
            if name == 'endsWith':
                return v.endswith(js_to_str(arg0))
            if name == 'slice':
                return v[_slice_arg(arg0, L, 0):_slice_arg(a[1] if len(a) > 1 else None, L, L)]
            if name == 'substring':
                x = _clamp_index(arg0, L, 0.0)
                y = _clamp_index(a[1] if len(a) > 1 else None, L, float(L))
                return v[min(x, y):max(x, y)]
            if name == 'substr':
                x = int(to_num(arg0)) if a else 0
                x = max(L + x, 0) if x < 0 else x
                ln = L - x if len(a) < 2 or a[1] is None else int(to_num(a[1]))
                return v[x:x + max(ln, 0)]
            if name == 'toUpperCase':
                return v.upper()
            if name == 'toLowerCase':
                return v.lower()
            if name == 'trim':
                return v.strip()
            if name in ('trimStart', 'trimLeft'):
                return v.lstrip()
            if name in ('trimEnd', 'trimRight'):
                return v.rstrip()
            if name == 'split':
                if len(a) > 1 and a[1] is not None:
                    raise Unknown('split with limit')
                sep = js_to_str(arg0)
                if sep == '':
                    return list(v)
                return v.split(sep)
            if name == 'concat':
                return v + ''.join(js_to_str(x) for x in a)
            if name == 'repeat':
                return v * int(to_num(arg0))
            if name in ('padStart', 'padEnd'):
                width = int(to_num(arg0))
                pad = js_to_str(a[1]) if len(a) > 1 and a[1] is not None else ' '
                if width <= L or pad == '':
                    return v
                fill = (pad * width)[:width - L]
                return fill + v if name == 'padStart' else v + fill
            if name == 'localeCompare':
                o = js_to_str(arg0)
                return float((v > o) - (v < o))
            if name == 'toString' or name == 'valueOf':
                return v
        if isinstance(v, list):
            if name == 'join':
                sep = js_to_str(arg0) if arg0 is not None else ','
                return sep.join('' if x is None else js_to_str(x) for x in v)
            if name == 'indexOf':
                for k, x in enumerate(v):
                    if js_eq_strict(x, arg0):
                        return float(k)
                return -1.0
            if name == 'includes':
                return any(js_eq_strict(x, arg0) for x in v)
            if name == 'slice':
                return v[_slice_arg(arg0, len(v), 0):_slice_arg(a[1] if len(a) > 1 else None, len(v), len(v))]
            if name == 'concat':
                out = list(v)
                for x in a:
                    out.extend(x) if isinstance(x, list) else out.append(x)
                return out
            if name == 'reverse':
                return list(reversed(v))
        if isinstance(v, Big):
            if name == 'toString':
                return str(v.v) if not a else _int_to_base(v.v, int(to_num(arg0)))
        if isinstance(v, float):
            if name == 'toString':
                if not a or arg0 is None:
                    return js_num_str(v)
                if v == int(v):
                    return _int_to_base(int(v), int(to_num(arg0)))
                raise Unknown('toString(radix) on non-integer')
        if isinstance(v, bool) and name == 'toString':
            return 'true' if v else 'false'
        raise Unknown('method %s on %s' % (name, type_name(v)))

    def primary(self, i, j):
        if i >= j:
            raise Unknown('unexpected end')
        t = self.toks[i]
        tt = t.type
        if tt == 'num':
            txt = t.value.replace('_', '')
            big = txt.endswith('n')
            if big:
                txt = txt[:-1]
            if txt[:2].lower() in ('0x', '0b', '0o'):
                val = int(txt, 0)
            else:
                val = float(txt)
            return (Big(val) if big else float(val)), i + 1
        if tt == 'str':
            return _unescape(t.value[1:-1]), i + 1
        if tt == 'regex':
            raise Unknown('regex literal')
        if tt == 'tmpl_start':
            k = i + 1
            out = ''
            while k < j:
                tk = self.toks[k]
                if tk.type == 'tmpl_end':
                    return out + _unescape(tk.value[:-1]), k + 1
                if tk.type != 'tmpl_part':
                    raise Unknown('template')
                out += _unescape(tk.value[:-2])
                m = k + 1
                while m < j and self.toks[m].type != 'tmpl_end_brace':
                    if self.toks[m].type in ('tmpl_start', 'tmpl_part', 'tmpl_end'):
                        raise Unknown('nested template')
                    m += 1
                if m >= j:
                    raise Unknown('template')
                v, end = self.expr(k + 1, m)
                if end != m:
                    raise Unknown('template expression')
                out += js_to_str(v)
                k = m + 1
            raise Unknown('template')
        if tt == 'punct':
            if t.value == '(':
                close = self.st.match[i]
                if close is None or close >= j:
                    raise Unknown('parens')
                v, end = self.expr(i + 1, close)
                if end != close:
                    raise Unknown('parenthesised expression')
                return v, close + 1
            if t.value == '[':
                close = self.st.match[i]
                if close is None or close >= j:
                    raise Unknown('array literal')
                out = []
                for item in self.st.split_top_level(i + 1, close):
                    if item is None:
                        out.append(None)
                        continue
                    v, end = self.expr(item[0], item[1])
                    if end != item[1]:
                        raise Unknown('array element')
                    out.append(v)
                return out, close + 1
            raise Unknown('token ' + t.value)
        if tt != 'name':
            raise Unknown('token ' + tt)
        name = t.value
        if name in self.env:
            return self.env[name], i + 1
        if name == 'true' or name == 'false':
            return name == 'true', i + 1
        if name in ('null', 'undefined'):
            return None, i + 1
        if name == 'NaN':
            return NAN, i + 1
        if name == 'Infinity':
            return INF, i + 1
        shadowed = self.st.resolve(name, i) is not None
        if i + 1 < j and self.st.is_punct(i + 1, '('):
            close = self.st.match[i + 1]
            if close is not None and close < j:
                if not shadowed and name in BUILTINS:
                    return BUILTINS[name](self, self.args(i + 1, close)), close + 1
                w = resolve_wrapper(self.d, self.st, name, i)
                if w is not None:
                    return self.decoder_call(i, self.d.wrapper_info(self.st, w)), close + 1
            raise Unknown('call of ' + name)
        if not shadowed and i + 3 < j and self.st.is_punct(i + 1, '.') and self.st.is_name(i + 2) \
                and self.st.is_punct(i + 3, '('):
            close = self.st.match[i + 3]
            ns = NAMESPACES.get(name, {})
            fn = ns.get(self.toks[i + 2].value)
            if close is not None and close < j and fn is not None:
                return fn(self, self.args(i + 3, close)), close + 1
        decl = self.st.resolve(name, i)
        if decl is None:
            raise Unknown('name ' + name)
        if decl.kind == 'var' and decl.init is not None:
            if decl.off in self.stack:
                raise Unknown('recursive initialiser')
            s, e = decl.init
            v, end = Ev(self.d, self.st, self.env, self.depth + 1, self.stack | {decl.off}).expr(s, e)
            if end != e:
                raise Unknown('initialiser')
            return v, i + 1
        raise Unknown('name ' + name)

    def decoder_call(self, i, info):
        pidx, c = info
        close = self.st.match[i + 1]
        items = self.st.split_top_level(i + 2, close)
        if len(items) <= pidx or items[pidx] is None:
            raise Unknown('wrapper call without index argument')
        s, e = items[pidx]
        v, end = self.expr(s, e)
        if end != e:
            raise Unknown('wrapper argument')
        return self.d.dec(to_num(v) + c)


# ---- builtins

def _is_unreserved(b):
    return (65 <= b <= 90) or (97 <= b <= 122) or (48 <= b <= 57) or b in b"-_.!~*'()"


def _uri_encode(s, keep):
    out = []
    for ch in s:
        b = ord(ch)
        if b < 128 and ch in keep:
            out.append(ch)
        elif b < 128:
            out.append('%%%02X' % b)
        else:
            enc = chr(b).encode('utf-8', 'surrogatepass')
            out.extend('%%%02X' % x for x in enc)
    return ''.join(out)


def _uri_decode(s, keep):
    out = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == '%' and i + 2 < len(s):
            try:
                out.append(chr(int(s[i + 1:i + 3], 16)))
            except ValueError:
                raise Unknown('malformed URI')
            i += 3
            continue
        out.append(ch)
        i += 1
    try:
        return ''.join(out).encode('latin-1').decode('utf-8')
    except (UnicodeDecodeError, UnicodeEncodeError):
        raise Unknown('malformed UTF-8 in URI')


def _n(v, default=NAN):
    if v is None:
        return default
    return to_num(v)


def _guard(f):
    def wrap(ev, a):
        try:
            return f(a)
        except (ValueError, OverflowError, ZeroDivisionError):
            return NAN
    return wrap


def _m1(f):
    return _guard(lambda a: float(f(to_num(a[0]))) if a else NAN)


def _pow(a):
    x, y = to_num(a[0]), to_num(a[1])
    if x != x or y != y:
        return NAN
    if y == 0:
        return 1.0
    if x == 0 and y < 0:
        return INF

    def f(_):
        if x < 0 and y != int(y):
            return NAN
        return float(x) ** float(y)
    return _guard(f)(None)


def _minmax(f):
    def g(a):
        vals = [to_num(x) for x in a]
        return NAN if any(v != v for v in vals) else f(vals)
    return _guard(g)


BUILTINS = {
    'parseInt': lambda ev, a: js_parse_int(a[0], a[1] if len(a) > 1 else None),
    'parseFloat': lambda ev, a: js_parse_float(a[0]),
    'Number': lambda ev, a: 0.0 if not a else (float(a[0].v) if isinstance(a[0], Big) else to_num(a[0])),
    'String': lambda ev, a: '' if not a else js_to_str(a[0]),
    'Boolean': lambda ev, a: js_truthy(a[0]) if a else False,
    'isNaN': lambda ev, a: _n(a[0]) != _n(a[0]),
    'isFinite': lambda ev, a: math.isfinite(_n(a[0] if a else None)),
    'encodeURIComponent': lambda ev, a: _uri_encode(js_to_str(a[0]), set("-_.!~*'()") | _ALNUM),
    'encodeURI': lambda ev, a: _uri_encode(js_to_str(a[0]), set("-_.!~*'();/?:@&=+$,#") | _ALNUM),
    'decodeURIComponent': lambda ev, a: _uri_decode(js_to_str(a[0]), set()),
    'decodeURI': lambda ev, a: _uri_decode(js_to_str(a[0]), set(";/?:@&=+$,#")),
    'unescape': lambda ev, a: _unescape_legacy(js_to_str(a[0])),
    'escape': lambda ev, a: _escape_legacy(js_to_str(a[0])),
}
_ALNUM = set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789')


def _unescape_legacy(s):
    return re.sub(r'%u([0-9a-fA-F]{4})|%([0-9a-fA-F]{2})', lambda m: chr(int(m.group(1) or m.group(2), 16)), s)


def _escape_legacy(s):
    out = []
    for ch in s:
        if ch in _ALNUM or ch in "@*_+-./":
            out.append(ch)
        elif ord(ch) < 256:
            out.append('%%%02X' % ord(ch))
        else:
            out.append('%%u%04X' % ord(ch))
    return ''.join(out)


def _log(a, base=None):
    x = to_num(a[0])
    if x != x or x < 0:
        return NAN
    if x == 0:
        return -INF
    if x == INF:
        return INF
    return math.log(x) if base is None else math.log(x, base)


NAMESPACES = {
    'Math': {
        'floor': _m1(math.floor), 'ceil': _m1(math.ceil), 'trunc': _m1(math.trunc), 'abs': _m1(abs),
        'sqrt': _m1(lambda x: math.sqrt(x) if x >= 0 else NAN), 'cbrt': _m1(lambda x: math.copysign(abs(x) ** (1.0 / 3.0), x)),
        'exp': _m1(math.exp), 'expm1': _m1(math.expm1), 'log': _guard(lambda a: _log(a)),
        'log2': _guard(lambda a: _log(a, 2)), 'log10': _guard(lambda a: _log(a, 10)), 'log1p': _m1(math.log1p),
        'sin': _m1(math.sin), 'cos': _m1(math.cos), 'tan': _m1(math.tan), 'atan': _m1(math.atan),
        'asin': _m1(math.asin), 'acos': _m1(math.acos), 'sinh': _m1(math.sinh), 'cosh': _m1(math.cosh),
        'tanh': _m1(math.tanh), 'round': _guard(lambda a: float(math.floor(to_num(a[0]) + 0.5)) if a else NAN),
        'fround': _guard(lambda a: float(struct.unpack('f', struct.pack('f', to_num(a[0])))[0])),
        'sign': _guard(lambda a: NAN if to_num(a[0]) != to_num(a[0]) else float((to_num(a[0]) > 0) - (to_num(a[0]) < 0))),
        'pow': _guard(lambda a: _pow(a)), 'max': _minmax(max), 'min': _minmax(min),
        'atan2': _guard(lambda a: float(math.atan2(to_num(a[0]), to_num(a[1])))),
        'hypot': _guard(lambda a: float(math.hypot(*[to_num(x) for x in a]))),
        'imul': _guard(lambda a: float(to_int32(to_int32(to_num(a[0])) * to_int32(to_num(a[1]))))),
        'clz32': _guard(lambda a: float(32 - to_uint32(to_num(a[0])).bit_length())),
    },
    'Number': {
        'isInteger': lambda ev, a: bool(a) and isinstance(a[0], float) and math.isfinite(a[0]) and a[0] == int(a[0]),
        'isFinite': lambda ev, a: bool(a) and isinstance(a[0], float) and math.isfinite(a[0]),
        'isNaN': lambda ev, a: bool(a) and isinstance(a[0], float) and a[0] != a[0],
        'parseFloat': lambda ev, a: js_parse_float(a[0]),
        'parseInt': lambda ev, a: js_parse_int(a[0], a[1] if len(a) > 1 else None),
    },
    'String': {
        'fromCharCode': lambda ev, a: ''.join(chr(to_int32(to_num(x)) & 0xFFFF) for x in a),
        'fromCodePoint': lambda ev, a: ''.join(chr(to_int32(to_num(x))) for x in a),
    },
    'JSON': {
        'stringify': lambda ev, a: _json_stringify(a[0]),
        'parse': lambda ev, a: _json_parse(a[0]),
    },
}


def _json_stringify(v):
    if v is None:
        return 'null'
    if isinstance(v, Big):
        raise Unknown('BigInt in JSON')
    if isinstance(v, (str, float, bool)):
        return json.dumps(v, ensure_ascii=False, separators=(',', ':'))
    if isinstance(v, list):
        return '[' + ','.join('null' if x is None else _json_stringify(x) for x in v) + ']'
    raise Unknown('JSON.stringify of object')


def _json_parse(v):
    if not isinstance(v, str):
        raise Unknown('JSON.parse of non-string')
    try:
        data = json.loads(v)
    except ValueError:
        raise Unknown('invalid JSON')

    def conv(x):
        if isinstance(x, bool) or x is None or isinstance(x, str):
            return x
        if isinstance(x, (int, float)):
            return float(x)
        if isinstance(x, list):
            return [conv(y) for y in x]
        raise Unknown('JSON object')
    return conv(data)


def resolve_wrapper(d, st, name, pos):
    """Follow `const X = wrapper` aliases; return the wrapper Decl if `name` is a decoder wrapper here."""
    decl = st.resolve(name, pos)
    seen = set()
    for _ in range(6):
        if decl is None:
            return None
        if decl.kind == 'function':
            return decl if d.wrapper_info(st, decl) is not None else None
        if decl.kind == 'var' and decl.init is not None and decl.init[1] - decl.init[0] == 1 \
                and st.toks[decl.init[0]].type == 'name' and decl.off not in seen:
            seen.add(decl.off)
            decl = st.resolve(st.toks[decl.init[0]].value, decl.init[0])
            continue
        return None
    return None


# ---------------------------------------------------------------- deobfuscator driver

class Deob:
    def __init__(self):
        self.usage = {}
        self.failures = {}
        self.stats = {}

    def bump(self, key, n=1):
        self.stats[key] = self.stats.get(key, 0) + n

    # ---- string table
    def find_table(self, st):
        toks = st.toks
        for i, t in enumerate(toks):
            if t.type == 'punct' and t.value == '[' and i >= 3 and st.is_punct(i - 1, '=') and toks[i - 2].type == 'name' \
                    and toks[i - 3].type == 'name' and toks[i - 3].value in ('const', 'let', 'var'):
                close = st.match[i]
                if close is None or close - i < 200:
                    continue
                items = [toks[k] for k in range(i + 1, close) if not st.is_punct(k, ',')]
                if items and all(x.type == 'str' for x in items):
                    self.arr = [str_lit(x) for x in items]
                    self.arr_off = toks[i].off
                    return
        raise SystemExit('string array not found')

    def find_decoder(self, st):
        toks = st.toks
        n = len(toks)
        for i, t in enumerate(toks):
            if t.type == 'name' and t.value == 'function' and i + 1 < n and toks[i + 1].type == 'name' \
                    and st.is_punct(i + 2, '(') and st.match[i + 2] is not None:
                body = st.match[i + 2] + 1
                if not st.is_punct(body, '{'):
                    continue
                if st.is_name(body + 1) and st.is_punct(body + 2, '-=') and toks[body + 3].type == 'num' and st.is_punct(body + 4, ';'):
                    close = st.match[body]
                    alpha = None
                    for k in range(body, close):
                        if toks[k].type == 'str' and toks[k].value.endswith('+/="') and len(toks[k].value) > 60:
                            alpha = str_lit(toks[k])
                    if alpha:
                        self.decoder_name = toks[i + 1].value
                        self.decoder_off = toks[i + 1].off
                        self.offset = float(toks[body + 3].value.rstrip('n'))
                        self.alphabet = alpha
                        return
        raise SystemExit('decoder function not found')

    def b64decode(self, s):
        table = {c: k for k, c in enumerate(self.alphabet)}
        vals = [table[c] for c in s if c != '=']
        out = bytearray()
        acc = nbits = 0
        for v in vals:
            acc = (acc << 6) | v
            nbits += 6
            if nbits >= 8:
                nbits -= 8
                out.append((acc >> nbits) & 0xFF)
        return bytes(out)

    def decode_entry(self, s):
        try:
            raw = self.b64decode(s)
        except KeyError:
            raise Unknown('character outside alphabet')
        try:
            return unquote(''.join('%%%02x' % b for b in raw), errors='strict')
        except UnicodeDecodeError:
            raise Unknown('decodeURIComponent failure')

    def find_rotation(self, st):
        """Locate `if (<cond>) break; e.push(e.shift());` and return the condition's token range."""
        toks = st.toks
        n = len(toks)
        for i, t in enumerate(toks):
            if t.type == 'name' and t.value == 'break' and st.is_punct(i - 1, ')') and i + 10 < n:
                close = i - 1
                opn = st.match[close]
                if opn is None or not st.is_name(opn - 1, 'if'):
                    continue
                # break ; NAME . push ( NAME . shift ( ) )
                if st.is_punct(i + 1, ';') and st.is_name(i + 2) and st.is_punct(i + 3, '.') and st.is_name(i + 4, 'push') \
                        and st.is_punct(i + 5, '(') and st.is_name(i + 6) and st.is_punct(i + 7, '.') \
                        and st.is_name(i + 8, 'shift') and st.is_punct(i + 9, '(') and st.is_punct(i + 10, ')') \
                        and toks[i + 2].value == toks[i + 6].value:
                    return opn + 1, close
        raise SystemExit('rotation loop not found')

    def rotate(self, st, cond):
        """Rotate the array until the obfuscator's checksum holds. The table is rebuilt per step."""
        s, e = cond
        for r in range(len(self.arr) + 1):
            self.build_table()
            try:
                ok = js_truthy(Ev(self, st, {}, 0).expr(s, e)[0])
            except Unknown as exc:
                raise SystemExit('cannot evaluate rotation condition: %s' % exc)
            if ok:
                self.rotation = r
                self.usage = {}      # lookups made during rotation are not real uses
                return
            self.arr.append(self.arr.pop(0))
        raise SystemExit('rotation: checksum never matched')

    def build_table(self):
        self.table = []
        self.bad_entries = []
        for k, entry in enumerate(self.arr):
            try:
                self.table.append(self.decode_entry(entry))
            except Unknown:
                self.table.append(None)
                self.bad_entries.append(k)

    def dec(self, idx):
        if isinstance(idx, Big) or idx != idx or idx in (INF, -INF):
            raise Unknown('non-numeric string index')
        k = idx - self.offset
        if k != int(k) or k < 0 or k >= len(self.table):
            raise Unknown('string index out of range: %r' % (idx - self.offset,))
        v = self.table[int(k)]
        if v is None:
            raise Unknown('undecodable entry %d' % int(k))
        self.usage[int(k)] = self.usage.get(int(k), 0) + 1
        return v

    # ---- wrappers and key maps
    def wrapper_info(self, st, decl):
        """For `function f(a,b){ return t(a +/- c) }`: (param used as index, constant c)."""
        cache = self.__dict__.setdefault('_wcache', {})
        if decl.off in cache:
            return cache[decl.off]
        info = None
        if decl.kind == 'function' and decl.off == getattr(self, 'decoder_off', None):
            # a direct call of the decoder itself: index with no wrapper offset
            info = (0, 0.0)
            cache[decl.off] = info
            return info
        try:
            toks = st.toks
            b = decl.body
            if b is not None and st.is_punct(b, '{') and st.is_name(b + 1, 'return') \
                    and st.is_name(b + 2, self.decoder_name) and st.is_punct(b + 3, '('):
                target = st.resolve(self.decoder_name, b + 2)
                if target is not None and target.kind == 'function' and target.off == self.decoder_off:
                    close_paren = st.match[b + 3]
                    if close_paren is not None:
                        after = close_paren + 1
                        # the return statement must be the whole body; minifiers drop the
                        # final semicolon, so `; }` and `}` both count
                        last = (st.is_punct(after, ';') and st.match[b] == after + 1) or \
                            (st.is_punct(after, '}') and st.match[b] == after)
                        if last:
                            params = st.params.get(b, [])
                            for pj, p in enumerate(params):
                                env0 = {q: 0.0 for q in params}
                                env1 = dict(env0)
                                env1[p] = 1.0
                                v0 = to_num(Ev(self, st, env0, 0).expr(b + 4, close_paren)[0])
                                v1 = to_num(Ev(self, st, env1, 0).expr(b + 4, close_paren)[0])
                                if v1 - v0 == 1.0:
                                    info = (pj, v0)
                                    break
        except Unknown:
            info = None
        cache[decl.off] = info
        return info

    def keymap_info(self, st, decl):
        """For a read-only `const M = { k: <const>, f: (a,b)=>a===b, ... }`:
        {key: ('const', token) | ('arrow', params, bs, be)}, or None when not safe to inline."""
        cache = self.__dict__.setdefault('_kcache', {})
        if decl.off in cache:
            return cache[decl.off]
        info = None
        toks = st.toks
        s, e = decl.init
        if st.is_punct(s, '{') and st.match[s] == e - 1 and not any(st.object_usage(decl)):
            entries = {}
            i = s + 1
            ok = True
            while i < e - 1:
                if st.is_punct(i, ','):
                    i += 1
                    continue
                if not (toks[i].type in ('name', 'str', 'num') and st.is_punct(i + 1, ':')):
                    ok = False
                    break
                key = str_lit(toks[i]) if toks[i].type == 'str' else toks[i].value
                vstart = i + 2
                vend = vstart
                depth = 0
                while vend < e - 1:
                    tv = toks[vend]
                    if tv.type == 'punct':
                        if tv.value in '([{':
                            depth += 1
                        elif tv.value in ')]}':
                            depth -= 1
                        elif tv.value == ',' and depth == 0:
                            break
                    vend += 1
                entries[key] = self._keymap_value(st, vstart, vend)
                i = vend
            info = entries if ok and entries else None
        cache[decl.off] = info
        return info

    def _keymap_value(self, st, s, e):
        toks = st.toks
        arrow = arrow_info(st, s, e)
        if arrow is not None:
            params, bs, be = arrow
            for k in range(bs, be):
                t = toks[k]
                if t.type == 'name' and t.value not in params:
                    if st.resolve(t.value, k) is not None:
                        return None      # lambda body depends on names from its own scope
            return ('arrow', params, bs, be)
        # everything else is only inlined when it is a constant primitive (string, number,
        # boolean, null). Object and array literals stay in place: they are real data.
        try:
            v, used = Ev(self, st, {}, 0).expr(s, e)
        except Unknown:
            return None
        if used != e or isinstance(v, (list, dict)):
            return None
        tok = lit_token(v, toks[s].off)
        return ('const', tok) if tok is not None else None


def context(st, i, span):
    return ' '.join(x.value for x in st.toks[max(0, i - span):i + span])


# ---------------------------------------------------------------- rewriting passes

def pass_decoder(toks, d):
    """Replace every `wrapper(...)` call that has a constant index by its decoded string literal."""
    st = Analysis(toks)
    n = len(toks)
    out = []
    i = 0
    changed = 0
    # the `return t(param +/- c)` expressions inside wrapper bodies are definitions,
    # not uses: never count them as unresolved
    inside_wrapper = set()
    for lst in st.decls.values():
        for decl in lst:
            if decl.kind == 'function' and decl.body is not None and d.wrapper_info(st, decl) not in (None, (0, 0.0)):
                b = decl.body
                if st.match[b] is not None:
                    inside_wrapper.update(range(b + 2, st.match[b]))
    while i < n:
        t = toks[i]
        done = False
        # `function f(` is a declaration's own parameter list, not a call
        if t.type == 'name' and st.is_punct(i + 1, '(') and not st.is_punct(i - 1, '.') \
                and not st.is_name(i - 1, 'function') and i not in inside_wrapper:
            w = resolve_wrapper(d, st, t.value, i)
            if w is not None:
                close = st.match[i + 1]
                if close is not None:
                    try:
                        v = Ev(d, st, {}, 0).decoder_call(i, d.wrapper_info(st, w))
                    except Unknown:
                        v = None
                    else:
                        tok = lit_token(v, t.off)
                        if tok is not None:
                            out.append(tok)
                            i = close + 1
                            changed += 1
                            done = True
                if not done:
                    d.failures.setdefault(('decoder', t.off), context(st, i, 8))
        if not done:
            out.append(t)
            i += 1
    return out, changed


def pass_keymap(toks, d):
    st = Analysis(toks)
    n = len(toks)
    out = []
    i = 0
    changed = 0
    while i < n:
        t = toks[i]
        prop = None
        j = None
        if t.type == 'name' and st.is_punct(i + 1, '.') and st.is_name(i + 2):
            prop = toks[i + 2].value
            j = i + 3
        elif t.type == 'name' and st.is_punct(i + 1, '[') and toks[i + 2].type == 'str' and st.is_punct(i + 3, ']'):
            prop = str_lit(toks[i + 2])
            j = i + 4
        done = False
        if prop is not None and not st.is_punct(i - 1, '.'):
            decl = st.resolve(t.value, i)
            if decl is not None and decl.kind == 'var' and decl.init is not None and not st.is_punct(j, '=') \
                    and not st.is_punct(j, '++') and not st.is_punct(j, '--'):
                entries = d.keymap_info(st, decl)
                val = entries.get(prop) if entries else None
                if val is not None:
                    if val[0] == 'const':
                        out.append(val[1])
                        i = j
                        changed += 1
                        done = True
                    else:
                        params, bs, be = val[1], val[2], val[3]
                        if st.is_punct(j, '(') and st.match[j] is not None:
                            close = st.match[j]
                            items = st.split_top_level(j + 1, close)
                            if len(items) == len(params) and all(x is not None for x in items):
                                out.append(Tok('punct', '(', t.off))
                                for k in range(bs, be):
                                    tk = toks[k]
                                    if tk.type == 'name' and tk.value in params and not st.is_punct(k - 1, '.') \
                                            and not st.is_punct(k + 1, ':'):
                                        s, e = items[params.index(tk.value)]
                                        out.append(Tok('punct', '(', tk.off))
                                        out.extend(toks[s:e])
                                        out.append(Tok('punct', ')', tk.off))
                                    else:
                                        out.append(tk)
                                out.append(Tok('punct', ')', t.off))
                                i = close + 1
                                changed += 1
                                done = True
        if not done:
            out.append(t)
            i += 1
    return out, changed


def pass_dot(toks, d):
    st = Analysis(toks)
    out = []
    changed = 0
    n = len(toks)
    i = 0
    while i < n:
        t = toks[i]
        if t.type == 'str' and i >= 2 and st.is_punct(i - 1, '[') and st.is_punct(i + 1, ']'):
            prop = str_lit(t)
            prev = toks[i - 2]
            if IDENT_RE.match(prop) and prop not in RESERVED_WORDS and prev.type != 'num' \
                    and not (prev.type == 'name' and prev.value == 'super'):
                # drop the bracket that was already emitted, write `.prop`, skip the `]`
                out.pop()
                out.append(Tok('punct', '.', t.off))
                out.append(Tok('name', prop, t.off))
                changed += 1
                i += 2
                continue
        out.append(t)
        i += 1
    return out, changed


NON_OPERAND_KEYWORDS = OPERAND_KEYWORDS | {'instanceof'}


def ends_operand(t):
    """True if token t can be the last token of an expression (so a following +/- is binary)."""
    if t.type in ('num', 'str'):
        return True
    if t.type == 'name':
        return t.value not in NON_OPERAND_KEYWORDS
    return t.type == 'punct' and t.value in (')', ']', '++', '--')


def left_context(st, i):
    """How the token at i attaches to what precedes it: ('none',) | ('bin', prec, op) | None.

    None means "leave it alone": either i does not start an operand, or the token before it
    is a unary operator whose operand it is.
    """
    if i == 0:
        return ('none',)
    p = st.toks[i - 1]
    if p.type == 'punct':
        if p.value in ('(', '[', '{', ',', ';', ':', '?', '=>') or p.value in ASSIGN_OPS:
            return ('none',)
        if p.value in ('-', '+'):
            # Same symbol is binary or unary; decided by what stands in front of it.
            if i >= 2 and ends_operand(st.toks[i - 2]):
                return ('bin', BINOPS[p.value], p.value)
            return None
        if p.value in BINOPS:
            return ('bin', BINOPS[p.value], p.value)
        return None
    if p.type == 'name' and p.value in OPERAND_KEYWORDS:
        return ('none',)
    return None


def is_binop_tok(t):
    return (t.type == 'punct' and t.value in BINOPS) or (t.type == 'name' and t.value in ('in', 'instanceof'))


def literal_end(st, i, j):
    """Index just after `unary* literal` starting at i, or None."""
    k = i
    toks = st.toks
    while k < j and ((toks[k].type == 'punct' and toks[k].value in ('-', '+', '!', '~')) or st.is_name(k, 'typeof')):
        k += 1
    if k < j and is_literal_tok(toks[k]):
        return k + 1
    return None


def try_fold(st, d, i, n):
    """Try to replace a constant literal expression starting at i by one literal token."""
    toks = st.toks
    ctx = left_context(st, i)
    if ctx is None:
        return None
    # ( ... single literal ... )
    if st.is_punct(i, '(') and st.match[i] is not None:
        close = st.match[i]
        end = literal_end(st, i + 1, close)
        if end == close:
            try:
                v, used = Ev(d, st, {}, 0).expr(i + 1, close)
            except Unknown:
                v = used = None
            if used == close:
                after = toks[close + 1] if close + 1 < n else None
                tok = lit_token(v, toks[i].off)
                num_unsafe = tok is not None and tok.type == 'num' and after is not None and (
                    after.type == 'tmpl_start' or (after.type == 'punct' and after.value in ('.', '**')))
                if tok is not None and not num_unsafe:
                    return tok, close + 1
        return None
    start = i
    if toks[i].type == 'punct' and toks[i].value in ('-', '+', '!', '~'):
        # ctx is ('none',) or ('bin', ...): a unary prefix binds tighter than any binary
        # operator, so folding the prefixed literal alone never changes the grouping.
        end = literal_end(st, i, n)
        if end is None:
            return None
        try:
            v, used = Ev(d, st, {}, 0).expr(start, end)
        except Unknown:
            return None
        tok = lit_token(v, toks[i].off) if used == end else None
        if tok is not None and tok.type == 'num' and end < n and (
                toks[end].type == 'tmpl_start' or st.is_punct(end, '.') or st.is_punct(end, '[')):
            tok = None      # e.g. (-5).x: the parentheses are part of the number here
        return (tok, end) if tok is not None else None
    if not is_literal_tok(toks[i]):
        return None
    if not st.is_punct(i + 1, '.') and not st.is_punct(i + 1, '[') and not st.is_punct(i + 1, '('):
        k = i + 1
        if not is_binop_tok(toks[k]) or k + 1 >= n:
            return None
        op = toks[k].value
        p2 = BINOPS[op]
        if ctx[0] == 'bin' and not (p2 > ctx[1] or (p2 == ctx[1] and op == '**')):
            return None
        rend = literal_end(st, k + 1, n)
        if rend is None:
            return None
        if rend < n and (st.is_punct(rend, '.') or st.is_punct(rend, '[') or toks[rend].type == 'tmpl_start'):
            # the right operand continues into a member access / tagged template,
            # as in `a + "ab".length`: the literal alone is not the whole operand
            return None
        if rend < n and is_binop_tok(toks[rend]):
            p3 = BINOPS[toks[rend].value]
            if p3 > p2 or (p3 == p2 and op == '**'):
                return None
        try:
            v, used = Ev(d, st, {}, 0).expr(start, rend)
        except Unknown:
            return None
        tok = lit_token(v, toks[i].off) if used == rend else None
        return (tok, rend) if tok is not None else None
    # literal followed by member access / index / call: take the longest prefix that stays constant
    best = None
    k = i + 1
    ev = Ev(d, st, {}, 0)
    while k < n and (st.is_punct(k, '.') or st.is_punct(k, '[') or st.is_punct(k, '(')):
        if st.is_punct(k, '('):
            nxt = st.match[k]
            if nxt is None:
                break
        elif st.is_punct(k, '['):
            nxt = st.match[k]
            if nxt is None:
                break
        else:
            nxt = k + 1
        k2 = nxt + 1
        try:
            v, used = ev.expr(start, k2)
            tok = lit_token(v, toks[i].off) if used == k2 else None
        except Unknown:
            tok = None
        if tok is not None and not (tok.type == 'num' and k2 < n and st.is_punct(k2, '.')):
            best = (tok, k2)
        k = k2
    return best


FOLD_WINDOW = 400


def safe_try_fold(st, d, i, n):
    try:
        return try_fold(st, d, i, n)
    except (Unknown, IndexError, ValueError, RecursionError, KeyError):
        return None


def pass_fold(toks, d):
    st = Analysis(toks)
    n = len(toks)
    out = []
    i = 0
    changed = 0
    while i < n:
        res = safe_try_fold(st, d, i, n)
        if res is None:
            out.append(toks[i])
            i += 1
            continue
        tok, end = res
        changed += 1
        i = end
        # A folded literal is often the left operand of more constant work (`"a"+"b"+"c"`).
        # Keep folding in a small window around the new token so chains finish in one pass.
        while i < n:
            tail = out[-3:]
            window = list(tail) + [tok] + toks[i:i + FOLD_WINDOW]
            rest = len(window) - len(tail) - 1
            if rest < 2:
                break
            res2 = safe_try_fold(Analysis(window), d, len(tail), len(window))
            if res2 is None:
                break
            tok2, end2 = res2
            extra = end2 - (len(tail) + 1)
            if extra == 0 or end2 >= len(window) - 2:
                break       # consumed nothing new, or the expression runs past the window
            tok = tok2
            i += extra
            changed += 1
        out.append(tok)
    return out, changed


def pass_drop_unused(toks, d):
    """Remove wrapper functions and key-map objects that no longer have any reference.

    Purely cosmetic: only declarations with zero resolving references are touched.
    """
    st = Analysis(toks)
    n = len(toks)
    refs = {}
    for i, t in enumerate(toks):
        if t.type != 'name':
            continue
        decl = st.resolve(t.value, i)
        if decl is not None and decl.pos != i:
            refs[id(decl)] = refs.get(id(decl), 0) + 1
    drop = set()
    wrappers = maps = 0
    for lst in st.decls.values():
        for decl in lst:
            if refs.get(id(decl), 0):
                continue
            if decl.kind == 'function' and decl.body is not None and st.match[decl.body] is not None \
                    and decl.off != d.decoder_off and d.wrapper_info(st, decl) not in (None, (0, 0.0)):
                start = decl.pos - 1
                while start >= 0 and (st.is_punct(start, '*') or st.is_name(start, 'async')):
                    start -= 1
                if st.is_name(start, 'function'):
                    drop.update(range(start, st.match[decl.body] + 1))
                    wrappers += 1
                    continue
            if decl.kind == 'var' and decl.init is not None and st.is_punct(decl.pos - 1, ','):
                s, e = decl.init
                if st.is_punct(s, '{') and d.keymap_info(st, decl) is not None:
                    # one declarator inside a comma list: take its separator with it
                    drop.update(range(decl.pos - 1, e))
                    maps += 1
    if not drop:
        return toks, 0
    d.stats['wrappers_removed'] = wrappers
    d.stats['keymaps_removed'] = maps
    return [t for i, t in enumerate(toks) if i not in drop], len(drop)


def main():
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    src, out_js, out_map, out_strings, out_report = sys.argv[1:6]
    with open(src, 'r', encoding='utf-8', errors='surrogateescape') as fh:
        s = fh.read()
    toks = tokenize(s)
    d = Deob()
    st = Analysis(toks)
    d.find_table(st)
    d.find_decoder(st)
    cond = d.find_rotation(st)
    d.rotate(st, cond)
    decoded_total = 0
    iterations = 0
    for it in range(60):
        iterations = it + 1
        total = 0
        d.__dict__['_kcache'] = {}
        d.failures = {}       # re-derived every iteration; the final one is the truth
        for fn in (pass_decoder, pass_keymap, pass_dot, pass_fold):
            toks, c = fn(toks, d)
            total += c
            if fn is pass_decoder:
                decoded_total += c
            if os.environ.get('DEOB_VERBOSE'):
                sys.stderr.write('  iter %2d %-13s changed=%d\n' % (it + 1, fn.__name__, c))
        if total == 0:
            break
    for _ in range(40):
        toks, c = pass_drop_unused(toks, d)
        if c == 0:
            break
    text, maprows = pretty(toks)
    with open(out_js, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    with open(out_map, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('pretty_line\tsource_offset\tnote\n')
        fh.write('\n'.join(maprows) + '\n')
    with open(out_strings, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('index\tuses\tvalue\n')
        for k, v in enumerate(d.table):
            shown = '\\N/A (undecodable)' if v is None else v.replace('\\', '\\\\').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
            fh.write('%d\t%d\t%s\n' % (k, d.usage.get(k, 0), shown))
    with open(out_report, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('source_sha256=%s\n' % hashlib.sha256(s.encode('utf-8', 'surrogateescape')).hexdigest())
        fh.write('string_array_entries=%d offset=%g rotations=%s alphabet=%s\n' % (len(d.arr), d.offset, d.rotation, d.alphabet))
        fh.write('undecodable_entries=%d %s\n' % (len(d.bad_entries), d.bad_entries[:40]))
        fh.write('iterations=%d tokens_in=%d tokens_out=%d\n' % (iterations, len(tokenize(s)), len(toks)))
        fh.write('decoded_calls_total=%d distinct_strings_used=%d\n' % (decoded_total, len(d.usage)))
        unresolved = [k for k in d.failures if k[0] == 'decoder']
        fh.write('unresolved_decoder_calls=%d\n' % len(unresolved))
        for (kind, off), ctx in sorted(d.failures.items()):
            fh.write('UNRESOLVED %s @%d: %s\n' % (kind, off, ctx))
    sys.stderr.write('iterations=%d tokens_in=%d tokens_out=%d strings_used=%d unresolved=%d undecodable=%d\n' % (
        iterations, len(tokenize(s)), len(toks), len(d.usage),
        len([k for k in d.failures if k[0] == 'decoder']), len(d.bad_entries)))


if __name__ == '__main__':
    main()
