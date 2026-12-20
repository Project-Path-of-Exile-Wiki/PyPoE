"""
Read the data tables of a wiki Lua module

Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | PyPoE/cli/exporter/poe2wiki/lua_reader.py                        |
+----------+------------------------------------------------------------------+
| Version  | 1.0.0a0                                                          |
+----------+------------------------------------------------------------------+
| Revision | $Id$                                                             |
+----------+------------------------------------------------------------------+
| Author   | SugarCaned                                                       |
+----------+------------------------------------------------------------------+

Description
===============================================================================

A small reader for the data modules of the wiki, such as Module:Game or
Module:Item/config. It does not run Lua. It reads the assignments at the top
level of a module and turns table constructors, strings, numbers and booleans
into Python values. Anything else (a function call, a reference to another
variable, an expression) is kept as a :class:`LuaRef` holding its source text.

Statements other than assignments, such as ``for`` loops, are skipped.

Agreement
===============================================================================

See PyPoE/LICENSE
"""

# =============================================================================
# Imports
# =============================================================================

import re
from typing import Any, Dict, List, Tuple

# =============================================================================
# Globals
# =============================================================================

__all__ = ["LuaRef", "LuaReadError", "read_lua_module"]

_KEYWORDS = {
    "and",
    "break",
    "do",
    "else",
    "elseif",
    "end",
    "false",
    "for",
    "function",
    "goto",
    "if",
    "in",
    "local",
    "nil",
    "not",
    "or",
    "repeat",
    "return",
    "then",
    "true",
    "until",
    "while",
}

_BINARY_OPS = {
    "+",
    "-",
    "*",
    "/",
    "//",
    "%",
    "^",
    "..",
    "==",
    "~=",
    "<",
    "<=",
    ">",
    ">=",
    "and",
    "or",
}

_TOKEN_RE = re.compile(
    r"""
    (?P<space>\s+)
    |(?P<comment>--(?:\[(?P<ceq>=*)\[.*?\](?P=ceq)\]|[^\n]*))
    |(?P<longstr>\[(?P<seq>=*)\[.*?\](?P=seq)\])
    |(?P<str>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')
    |(?P<num>0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
    |(?P<name>[A-Za-z_][A-Za-z0-9_]*)
    |(?P<op>\.\.\.|\.\.|==|~=|<=|>=|//|::|[-+*/%^\#&|~<>=(){}\[\];:,.])
    """,
    re.VERBOSE | re.DOTALL,
)

_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    '"': '"',
    "'": "'",
    "\n": "\n",
}

# =============================================================================
# Classes
# =============================================================================


class LuaReadError(ValueError):
    pass


class LuaRef:
    """
    A value the reader does not evaluate, such as ``m_game.constants.x`` or
    ``require('Module:Game/tags')``.
    """

    def __init__(self, text: str):
        self.text = text

    def __repr__(self):
        return "LuaRef(%r)" % self.text

    def __eq__(self, other):
        return isinstance(other, LuaRef) and other.text == self.text

    def __hash__(self):
        return hash(self.text)


class _Reader:
    def __init__(self, text: str):
        self.tokens: List[Tuple[str, str]] = []
        pos = 0
        while pos < len(text):
            m = _TOKEN_RE.match(text, pos)
            if m is None:
                raise LuaReadError(
                    "Unexpected character %r on line %s" % (text[pos], text.count("\n", 0, pos) + 1)
                )
            pos = m.end()
            kind = m.lastgroup
            if kind in ("space", "comment"):
                continue
            if kind in ("ceq", "seq"):
                kind = "longstr" if m.group("longstr") else "comment"
                if kind == "comment":
                    continue
            value = m.group(kind)
            if kind == "name" and value in _KEYWORDS:
                kind = "kw"
            self.tokens.append((kind, value))
        self.i = 0

    # Token helpers

    def peek(self, offset=0):
        i = self.i + offset
        if i < len(self.tokens):
            return self.tokens[i]
        return ("eof", "")

    def next(self):
        tok = self.peek()
        self.i += 1
        return tok

    def accept(self, value):
        if self.peek()[1] == value and self.peek()[0] in ("op", "kw"):
            self.i += 1
            return True
        return False

    def expect(self, value):
        if not self.accept(value):
            raise LuaReadError("Expected %r, got %r" % (value, self.peek()[1]))

    # Statements

    def read_module(self) -> Dict[str, Any]:
        out = {}
        while self.peek()[0] != "eof":
            kind, value = self.peek()
            if kind == "kw" and value == "local":
                self.next()
                if self.accept("function"):
                    self.skip_block(opened=1)
                    continue
                names = [self.next()[1]]
                while self.accept(","):
                    names.append(self.next()[1])
                if self.accept("="):
                    values = self.read_exprlist()
                    for n, v in zip(names, values):
                        out[n] = v
                continue
            if kind == "kw" and value == "return":
                self.next()
                if self.peek()[0] != "eof":
                    out["return"] = self.read_expr()
                continue
            if kind == "kw" and value in ("for", "while"):
                # The block opens at its "do"
                while self.next() != ("kw", "do"):
                    if self.peek()[0] == "eof":
                        raise LuaReadError("Unclosed block")
                self.skip_block(opened=1)
                continue
            if kind == "kw" and value in ("function", "if", "do"):
                self.next()
                self.skip_block(opened=1)
                continue
            if kind == "kw" and value == "repeat":
                self.next()
                self.skip_block(opened=1, closer="until")
                self.read_expr()
                continue
            if kind == "name":
                start = self.i
                path = self.read_lhs()
                if path is not None and self.accept("="):
                    out[path] = self.read_expr()
                    continue
                # A bare function call such as foo(bar) or foo.bar(): skip it
                self.i = start
                self.read_expr()
                continue
            # ; or anything we do not understand
            self.next()
        return out

    def skip_block(self, opened, closer="end"):
        depth = opened
        while depth:
            kind, value = self.next()
            if kind == "eof":
                raise LuaReadError("Unclosed block")
            if kind != "kw":
                continue
            if value in ("function", "if", "do"):
                depth += 1
            elif value == "repeat":
                depth += 1
            elif value in ("end", "until"):
                depth -= 1

    def read_lhs(self):
        parts = [self.next()[1]]
        while True:
            if self.accept("."):
                parts.append(self.next()[1])
            elif self.peek()[1] == "[" and self.peek()[0] == "op":
                self.next()
                key = self.read_expr()
                self.expect("]")
                parts.append(str(key))
            else:
                break
        if self.peek()[1] in ("(", ":") or self.peek()[0] in ("str", "longstr"):
            return None
        return ".".join(parts)

    # Expressions

    def read_exprlist(self):
        values = [self.read_expr()]
        while self.accept(","):
            values.append(self.read_expr())
        return values

    def read_expr(self):
        start = self.i
        value = self.read_unary()
        if self.peek()[1] in _BINARY_OPS and self.peek()[0] in ("op", "kw"):
            while self.peek()[1] in _BINARY_OPS and self.peek()[0] in ("op", "kw"):
                self.next()
                self.read_unary()
            return LuaRef(self.source(start))
        return value

    def read_unary(self):
        if self.peek()[1] in ("not", "-", "#", "~") and self.peek()[0] in ("op", "kw"):
            start = self.i
            self.next()
            value = self.read_unary()
            if isinstance(value, (int, float)) and self.tokens[start][1] == "-":
                return -value
            return LuaRef(self.source(start))
        return self.read_primary()

    def read_primary(self):
        kind, value = self.peek()
        if kind == "str":
            self.next()
            return _unescape(value[1:-1])
        if kind == "longstr":
            self.next()
            body = value[value.index("[", 1) + 1 : value.rindex("]", 0, -1)]
            return body[1:] if body.startswith("\n") else body
        if kind == "num":
            self.next()
            if value.lower().startswith("0x"):
                return int(value, 16)
            number = float(value)
            return int(number) if number.is_integer() and "." not in value else number
        if kind == "kw" and value in ("true", "false"):
            self.next()
            return value == "true"
        if kind == "kw" and value == "nil":
            self.next()
            return None
        if kind == "op" and value == "{":
            return self.read_table()
        if kind == "kw" and value == "function":
            start = self.i
            self.next()
            self.skip_block(opened=1)
            return LuaRef(self.source(start))
        if kind == "op" and value == "(":
            start = self.i
            self.next()
            self.read_expr()
            self.expect(")")
            self.read_suffixes()
            return LuaRef(self.source(start))
        if kind == "name":
            start = self.i
            self.next()
            self.read_suffixes()
            return LuaRef(self.source(start))
        if kind == "op" and value == "...":
            self.next()
            return LuaRef("...")
        raise LuaReadError("Unexpected %r" % value)

    def read_suffixes(self):
        while True:
            kind, value = self.peek()
            if kind == "op" and value == ".":
                self.next()
                self.next()
            elif kind == "op" and value == "[":
                self.next()
                self.read_expr()
                self.expect("]")
            elif kind == "op" and value == ":":
                self.next()
                self.next()
                self.read_call_args()
            elif (kind == "op" and value in ("(", "{")) or kind in ("str", "longstr"):
                self.read_call_args()
            else:
                break

    def read_call_args(self):
        kind, value = self.peek()
        if kind in ("str", "longstr"):
            self.next()
        elif value == "{":
            self.read_table()
        else:
            self.expect("(")
            if not self.accept(")"):
                self.read_exprlist()
                self.expect(")")

    def read_table(self):
        self.expect("{")
        out = {}
        n = 0
        while not self.accept("}"):
            kind, value = self.peek()
            if kind == "op" and value == "[":
                self.next()
                key = self.read_expr()
                self.expect("]")
                self.expect("=")
                out[key] = self.read_expr()
            elif kind == "name" and self.peek(1) == ("op", "="):
                self.next()
                self.next()
                out[value] = self.read_expr()
            else:
                n += 1
                out[n] = self.read_expr()
            if not (self.accept(",") or self.accept(";")):
                self.expect("}")
                break
        return out

    def source(self, start):
        parts = []
        for kind, value in self.tokens[start : self.i]:
            if parts and (kind in ("name", "kw", "num") and parts[-1][0] in ("name", "kw", "num")):
                parts.append(("space", " "))
            parts.append((kind, value))
        return "".join(v for _, v in parts)


def _unescape(text: str) -> str:
    out = []
    i = 0
    while i < len(text):
        c = text[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        nxt = text[i + 1 : i + 2]
        if nxt in _ESCAPES:
            out.append(_ESCAPES[nxt])
            i += 2
        elif nxt.isdigit():
            m = re.match(r"\d{1,3}", text[i + 1 :])
            out.append(chr(int(m.group(0))))
            i += 1 + len(m.group(0))
        else:
            out.append(nxt)
            i += 2
    return "".join(out)


# =============================================================================
# Functions
# =============================================================================


def read_lua_module(text: str) -> Dict[str, Any]:
    """
    Read the top-level assignments of a Lua module.

    Parameters
    ----------
    text
        Source of the module

    Returns
    -------
    dict
        Maps each assigned name, written as a dotted path such as
        ``game.constants.mod.domains``, to its value. Lua tables become dicts:
        positional entries get the keys 1, 2, 3 and so on, and an entry set to
        nil is kept with the value None. The value of the module's ``return``
        statement is stored under the key ``return``.
    """
    return _Reader(text).read_module()
