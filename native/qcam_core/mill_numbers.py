"""Finite numeric grammar for the bracketed center offsets in the public arc cases."""
from math import isfinite, sqrt
import re

_LITERAL = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_SPACE = " \t"


def _checked(value):
    if not isfinite(value) or abs(value) > 1_000_000.:
        raise ValueError("Expression is outside the numeric range.")
    return value


class _Reader:
    def __init__(self, text, start):
        self.text = text
        self.index = start
        self.left = 96

    def _eat(self, word):
        while self.index < len(self.text) and self.text[self.index] in _SPACE:
            self.index += 1
        end = self.index + len(word)
        if self.text[self.index:end].upper() != word:
            return False
        self.index = end
        return True

    def _atom(self, depth):
        self.left -= 1
        if depth > 12 or self.left < 0:
            raise ValueError("Expression exceeds the review budget.")
        sign = -1. if self._eat("-") else 1.
        if sign == 1.:
            self._eat("+")
        if self._eat("SQRT"):
            result = self._square(depth + 1)
            if result < 0:
                raise ValueError("Negative square root.")
            return sign * sqrt(result)
        if self.text.startswith("[", self.index):
            return sign * self._square(depth + 1)
        match = _LITERAL.match(self.text, self.index)
        if not match or len(match[0]) > 32:
            raise ValueError("Expected a finite decimal.")
        self.index = match.end()
        return _checked(sign * float(match[0]))

    def _product(self, depth):
        value = self._atom(depth)
        while self._eat("*"):
            value = _checked(value * self._atom(depth))
        return value

    def _square(self, depth):
        if not self._eat("["):
            raise ValueError("Expected an opening bracket.")
        value = self._product(depth)
        while not self._eat("]"):
            if self._eat("+"):
                value = _checked(value + self._product(depth))
            elif self._eat("-"):
                value = _checked(value - self._product(depth))
            else:
                raise ValueError("Unsupported expression or unclosed bracket.")
        return value


def offset_value(text, start):
    """Read one bracketed expression. No variables, lookups or execution."""
    reader = _Reader(text, start)
    return reader._square(1), reader.index
