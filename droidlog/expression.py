"""Wireshark-style filter expressions: tag == "Wifi" && level >= W && !(app == "com.termux")."""

import operator
import re

from .parsers import LEVELS

_TOKEN = re.compile(r'\s*(?:(&&|\|\||==|!=|>=|<=|[()!<>~])|"((?:[^"\\]|\\.)*)"|([^\s()!<>=~&|"]+))')
_KEYWORDS = {"and": "&&", "or": "||", "not": "!"}
_COMPARE = {"==", "!=", ">=", "<=", ">", "<", "~"}
_ORDER = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le,
          "==": operator.eq, "!=": operator.ne}
_LEVEL_WORDS = {"verbose": "V", "debug": "D", "info": "I", "warning": "W", "warn": "W",
                "error": "E", "fatal": "F"}
_NUMBERS = {"pid": lambda line, apps: line.pid, "tid": lambda line, apps: line.tid,
            "uid": lambda line, apps: -1 if line.uid is None else line.uid,
            "level": lambda line, apps: LEVELS.index(line.level)}
_TEXTS = {"tag": lambda line, apps: line.tag,
          "msg": lambda line, apps: line.message, "message": lambda line, apps: line.message,
          "app": lambda line, apps: apps.name(line) or "",
          "text": lambda line, apps: f"{line.tag}\n{line.message}\n{apps.name(line) or ''}"}


class ExpressionError(ValueError):
    pass


def quote(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _tokens(text):
    found, pos = [], 0
    while text[pos:].strip():
        match = _TOKEN.match(text, pos)
        if not match:
            raise ExpressionError(f"unexpected {text[pos:].strip()[0]!r}")
        pos = match.end()
        op, quoted, word = match.groups()
        if op:
            found.append(("op", op))
        elif quoted is not None:
            found.append(("str", re.sub(r"\\(.)", r"\1", quoted)))
        elif word.lower() in _KEYWORDS:
            found.append(("op", _KEYWORDS[word.lower()]))
        else:
            found.append(("word", word))
    return found


class _Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self, ahead=0):
        index = self.pos + ahead
        return self.tokens[index] if index < len(self.tokens) else (None, None)

    def take(self):
        token = self.peek()
        self.pos += 1
        return token

    def accept(self, op):
        if self.peek() == ("op", op):
            self.pos += 1
            return True
        return False

    def parse(self):
        test = self.either()
        if self.pos < len(self.tokens):
            raise ExpressionError(f"unexpected {self.peek()[1]!r}")
        return test

    def either(self):
        tests = [self.both()]
        while self.accept("||"):
            tests.append(self.both())
        return tests[0] if len(tests) == 1 else lambda l, a: any(t(l, a) for t in tests)

    def both(self):
        tests = [self.negated()]
        while self.accept("&&"):
            tests.append(self.negated())
        return tests[0] if len(tests) == 1 else lambda l, a: all(t(l, a) for t in tests)

    def negated(self):
        if self.accept("!"):
            inner = self.negated()
            return lambda l, a: not inner(l, a)
        return self.atom()

    def atom(self):
        kind, value = self.take()
        if kind is None:
            raise ExpressionError("the expression ends too early")
        if (kind, value) == ("op", "("):
            inner = self.either()
            if not self.accept(")"):
                raise ExpressionError("missing )")
            return inner
        if kind == "word" and value.lower() in {*_NUMBERS, *_TEXTS} and self.at_operator():
            return self.comparison(value.lower())
        if kind in ("word", "str"):
            needle = value.lower()
            return lambda l, a: needle in _TEXTS["text"](l, a).lower()
        raise ExpressionError(f"unexpected {value!r}")

    def at_operator(self):
        kind, value = self.peek()
        return (kind == "op" and value in _COMPARE) or (
            kind == "word" and value.lower() in ("contains", "matches"))

    def comparison(self, field):
        op = self.take()[1].lower()
        op = "matches" if op == "~" else op
        kind, value = self.take()
        if kind not in ("word", "str"):
            raise ExpressionError(f"{field} {op} needs a value")
        if field in _NUMBERS:
            return self.number(field, op, value)
        get = _TEXTS[field]
        if op == "contains":
            needle = value.lower()
            return lambda l, a: needle in get(l, a).lower()
        if op == "matches":
            try:
                pattern = re.compile(value, re.I)
            except re.error as error:
                raise ExpressionError(f"bad pattern: {error}") from error
            return lambda l, a: pattern.search(get(l, a)) is not None
        if op not in ("==", "!="):
            raise ExpressionError(f"{field} can't use {op}")
        compare = _ORDER[op]
        return lambda l, a: compare(get(l, a), value)

    def number(self, field, op, value):
        if op not in _ORDER:
            raise ExpressionError(f"{field} can't use {op}")
        if field == "level":
            letter = _LEVEL_WORDS.get(value.lower(), value.upper())
            if letter not in LEVELS:
                raise ExpressionError(f"unknown level {value!r}")
            number = LEVELS.index(letter)
        elif value.isdigit():
            number = int(value)
        else:
            raise ExpressionError(f"{field} needs a number, not {value!r}")
        get, compare = _NUMBERS[field], _ORDER[op]
        return lambda l, a: compare(get(l, a), number)


def compile_expression(text):
    """A function (line, apps) -> bool, or None for empty text. Raises ExpressionError."""
    if not text.strip():
        return None
    return _Parser(_tokens(text)).parse()
