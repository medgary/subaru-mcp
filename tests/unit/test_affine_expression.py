"""The affine compiler: what it accepts, what it refuses, and how exact it is."""

from fractions import Fraction

import pytest

from subaru_mcp.registry.affine import Affine, AffineExpressionError, compile_affine


def test_the_eight_approved_expressions_keep_their_exact_meaning() -> None:
    expected = {
        "x*100/255": (Fraction(100, 255), Fraction(0)),
        "x-40": (Fraction(1), Fraction(-40)),
        "(x-128)*100/128": (Fraction(100, 128), Fraction(-100)),
        "x": (Fraction(1), Fraction(0)),
        "x/4": (Fraction(1, 4), Fraction(0)),
        "x/100": (Fraction(1, 100), Fraction(0)),
    }
    for expression, (slope, offset) in expected.items():
        affine = compile_affine(expression)
        assert (affine.slope, affine.offset) == (slope, offset), expression


def test_a_number_may_start_with_a_dot() -> None:
    affine = compile_affine("x*.078125-5")
    assert (affine.slope, affine.offset) == (Fraction(5, 64), Fraction(-5))


def test_the_result_is_a_rational_not_a_float() -> None:
    affine = compile_affine("x*100/255")
    assert isinstance(affine.slope, Fraction)
    assert affine.apply(255) == Fraction(100)
    assert affine.apply(1) == Fraction(100, 255)


def test_a_division_by_a_constant_is_exact() -> None:
    affine = compile_affine("32+9*(x-40)/5")
    assert (affine.slope, affine.offset) == (Fraction(9, 5), Fraction(-40))
    assert affine.apply(40) == Fraction(32)


def test_a_whole_number_is_not_wrapped_in_a_fraction_of_one() -> None:
    affine = compile_affine("x*7.5")
    assert affine.slope == Fraction(15, 2)
    assert affine.offset == Fraction(0)


@pytest.mark.parametrize(
    "expression",
    [
        "x*x",
        "x/x",
        "1/x",
        "x**2",
        "abs(x)",
        "",
        "   ",
        "x+",
        "(x",
        "x)",
        "x*1e5",
        "x%100",
        "x,2",
        "sin(x)",
    ],
)
def test_anything_outside_the_grammar_is_refused(expression: str) -> None:
    with pytest.raises(AffineExpressionError):
        compile_affine(expression)


def test_a_nested_expression_is_refused_instead_of_recursing() -> None:
    with pytest.raises(AffineExpressionError):
        compile_affine("(" * 40 + "x" + ")" * 40)


def test_a_too_long_expression_is_refused() -> None:
    with pytest.raises(AffineExpressionError):
        compile_affine("x" + "+1" * 200)


def test_the_affine_pair_refuses_values_that_are_not_integers() -> None:
    affine = compile_affine("x")
    with pytest.raises(AffineExpressionError):
        affine.apply(1.5)  # type: ignore[arg-type]


def test_the_affine_pair_holds_rationals_only() -> None:
    with pytest.raises(AffineExpressionError):
        Affine(1, 0)  # type: ignore[arg-type]
