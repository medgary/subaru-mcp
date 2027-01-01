"""Compile a RomRaider conversion expression into one affine pair.

The definition file keeps a conversion as free-form text: ``x*100/255``,
``(x-128)*100/128``, ``x*.078125-5``. The product never evaluates that text. The
generator compiles it once, over exact rationals, into ``a*x + b``, and the
reading path only applies two numbers.

The grammar is closed on purpose: ``x``, decimal literals, ``+ - * /``,
parentheses, an optional sign. Anything else is refused together with the
offending text, so a new expression in a future definition file fails the build
instead of being interpreted differently from RomRaider.
"""

import re
from dataclasses import dataclass
from fractions import Fraction

MAX_EXPRESSION_LENGTH = 200
MAX_NESTING_DEPTH = 32
MAX_RATIONAL_BITS = 4096

_NUMBER = re.compile(r"\d+(?:\.\d*)?|\.\d+")
_OPERATORS = "+-*/()"

_Pair = tuple[Fraction, Fraction]


class AffineExpressionError(ValueError):
    """Expression outside the closed affine grammar."""


@dataclass(frozen=True)
class Affine:
    """``slope * x + offset``, held as exact rationals."""

    slope: Fraction
    offset: Fraction

    def __post_init__(self) -> None:
        if not isinstance(self.slope, Fraction) or not isinstance(
            self.offset, Fraction
        ):
            raise AffineExpressionError("Affine parts must be rationals")
        for part in (self.slope, self.offset):
            _guard(part)

    def apply(self, value: int) -> Fraction:
        """Exact value of one raw reading."""
        if type(value) is not int:
            raise AffineExpressionError("Raw value must be an integer")
        return _guard(self.slope * value + self.offset)


def compile_affine(expression: str) -> Affine:
    """Compile one conversion expression; raise instead of guessing."""
    if not isinstance(expression, str) or not expression.strip():
        raise AffineExpressionError("Empty expression")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise AffineExpressionError("Expression is too long")
    slope, offset = _Parser(_tokenize(expression)).parse()
    return Affine(slope, offset)


def _tokenize(expression: str) -> list[str]:
    tokens: list[str] = []
    index = 0
    while index < len(expression):
        character = expression[index]
        if character.isspace():
            index += 1
        elif character in _OPERATORS:
            tokens.append(character)
            index += 1
        elif character in "xX":
            tokens.append("x")
            index += 1
        else:
            number = _NUMBER.match(expression, index)
            if number is None:
                raise AffineExpressionError(f"Unexpected character {character!r}")
            tokens.append(number.group())
            index = number.end()
    if not tokens:
        raise AffineExpressionError("Empty expression")
    return tokens


def _guard(value: Fraction) -> Fraction:
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > (
        MAX_RATIONAL_BITS
    ):
        raise AffineExpressionError("Expression is too complex")
    return value


def _decimal(token: str) -> Fraction:
    whole, _, fraction = token.partition(".")
    digits = f"{whole or '0'}{fraction}"
    return Fraction(int(digits), 10 ** len(fraction))


def _add(left: _Pair, right: _Pair) -> _Pair:
    return (_guard(left[0] + right[0]), _guard(left[1] + right[1]))


def _subtract(left: _Pair, right: _Pair) -> _Pair:
    return (_guard(left[0] - right[0]), _guard(left[1] - right[1]))


def _multiply(left: _Pair, right: _Pair) -> _Pair:
    if left[0] != 0 and right[0] != 0:
        raise AffineExpressionError("Not affine: the expression has x*x")
    slope = _guard(left[0] * right[1] + left[1] * right[0])
    offset = _guard(left[1] * right[1])
    return (slope, offset)


def _divide(left: _Pair, right: _Pair) -> _Pair:
    if right[0] != 0:
        raise AffineExpressionError("Division by a value that depends on x")
    if right[1] == 0:
        raise AffineExpressionError("Division by zero")
    return (_guard(left[0] / right[1]), _guard(left[1] / right[1]))


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens
        self._index = 0
        self._depth = 0

    def parse(self) -> _Pair:
        value = self._expression()
        token = self._peek()
        if token is not None:
            raise AffineExpressionError(f"Unexpected token {token!r}")
        return value

    def _peek(self) -> str | None:
        if self._index < len(self._tokens):
            return self._tokens[self._index]
        return None

    def _take(self) -> str:
        token = self._peek()
        if token is None:
            raise AffineExpressionError("Unexpected end of expression")
        self._index += 1
        return token

    def _expression(self) -> _Pair:
        value = self._term()
        while self._peek() in ("+", "-"):
            operator = self._take()
            right = self._term()
            value = _add(value, right) if operator == "+" else _subtract(value, right)
        return value

    def _term(self) -> _Pair:
        value = self._unary()
        while self._peek() in ("*", "/"):
            operator = self._take()
            right = self._unary()
            value = (
                _multiply(value, right) if operator == "*" else _divide(value, right)
            )
        return value

    def _unary(self) -> _Pair:
        token = self._peek()
        if token in ("+", "-"):
            self._take()
            value = self._unary()
            if token == "-":
                return (-value[0], -value[1])
            return value
        return self._primary()

    def _primary(self) -> _Pair:
        token = self._take()
        if token == "(":
            self._depth += 1
            if self._depth > MAX_NESTING_DEPTH:
                raise AffineExpressionError("Expression is nested too deeply")
            value = self._expression()
            if self._take() != ")":
                raise AffineExpressionError("Unbalanced parentheses")
            self._depth -= 1
            return value
        if token == "x":
            return (Fraction(1), Fraction(0))
        if token in _OPERATORS:
            raise AffineExpressionError(f"Unexpected token {token!r}")
        return (Fraction(0), _guard(_decimal(token)))
