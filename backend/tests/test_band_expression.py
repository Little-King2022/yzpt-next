from __future__ import annotations

import numpy as np
import pytest

from app.core import UserError
from app.phenotyping.expression import evaluate_expression, validate_expression


def inputs():
    arrays = {1: np.array([[1, 2, 0], [4, 5, 6]], dtype="float64"),
              2: np.array([[3, 2, 0], [8, 5, 2]], dtype="float64")}
    valid = {band: np.ones(value.shape, dtype=bool) for band, value in arrays.items()}
    return arrays, valid


def test_normalized_difference_and_all_input_nodata():
    arrays, valid = inputs()
    valid[2][1, 1] = False
    assert validate_expression("(b2-b1)/(b2+b1)", 2) == [1, 2]
    values, mask = evaluate_expression("(b2-b1)/(b2+b1)", arrays, valid)
    np.testing.assert_allclose(values, [[0.5, 0, 0], [1 / 3, 0, -0.5]])
    np.testing.assert_array_equal(mask, [[True, True, False], [True, False, True]])


def test_supported_functions_where_and_small_signed_power():
    arrays, valid = inputs()
    expression = "clip(where(b1 > 0, sqrt(abs(b1 - b2)) + log(b1) + exp(0), 0), 0, 3)"
    values, mask = evaluate_expression(expression, arrays, valid)
    assert mask.all()
    assert values[0, 0] == pytest.approx(np.sqrt(2) + 1)
    assert values[0, 2] == 0
    assert values[1, 2] == 3
    values, mask = evaluate_expression("maximum(minimum(b1, b2), 1) ** -0.5", arrays, valid)
    assert mask.all()
    np.testing.assert_allclose(values, 1 / np.sqrt(np.maximum(np.minimum(arrays[1], arrays[2]), 1)))


def test_domain_overflow_and_invalid_inputs_become_missing():
    arrays, valid = inputs()
    values, mask = evaluate_expression("exp(b1 * 1000)", arrays, valid)
    assert not mask[0, 0] and values[0, 0] == 0
    assert mask[0, 2] and values[0, 2] == 1
    arrays[1][1, 0] = np.inf
    _, mask = evaluate_expression("where(b1 > 0, 1, 0)", arrays, valid)
    assert not mask[1, 0]
    valid[2][0, 0] = False
    _, mask = evaluate_expression("where(b1 > 0, b1, b2)", arrays, valid)
    assert not mask[0, 0]  # All participating bands remain subject to nodata.


@pytest.mark.parametrize("expression", [
    "__import__('os').system('echo unsafe')", "b1.__class__", "b1[0]", "[b1]", "{1: b1}",
    "(lambda: b1)()", "sum(b1)", "np.sqrt(b1)", "open('x')", "b1; b2", "b1 // 2",
    "b1 % 2", "b1 @ b2", "b1 & b2", "b1 and b2", "b1 if b2 else 0", "b1 < b2 < 3",
    "b1 ** b2", "b1 ** 9", "b1 ** (1+1)", "b1 ** -9", "abs(b1, b2)", "clip(b1, min=0, max=1)",
    "sqrt(*b1)", "b0", "b257", "b01", "b1 + True", "b1 + 1j", "b1 + 1e999", "1 + 2",
])
def test_unsafe_or_unsupported_syntax_is_rejected(expression):
    with pytest.raises(UserError) as error:
        validate_expression(expression, 256)
    assert error.value.code == "invalid_band_expression"


def test_resource_band_and_window_validation():
    with pytest.raises(UserError):
        validate_expression("b3 + 1", 2)
    assert validate_expression("b256 + b1", 256) == [1, 256]
    assert validate_expression("b256 + b1", 512) == [1, 256]
    for expression in ("b1" + "+1" * 100, "abs(" * 17 + "b1" + ")" * 17, "b1" + " " * 1024):
        with pytest.raises(UserError):
            validate_expression(expression, 2)
    arrays, valid = inputs()
    with pytest.raises(UserError):
        evaluate_expression("b3 + 1", arrays, valid)
    with pytest.raises(UserError):
        evaluate_expression("b1+b2", arrays | {2: np.ones((3, 3))}, valid)
    with pytest.raises(UserError):
        evaluate_expression("b1", {1: np.array([[object()]], dtype=object)}, {1: np.ones((1, 1), dtype=bool)})


def test_source_windows_are_not_mutated_and_no_python_evaluation(monkeypatch):
    import builtins

    arrays, valid = inputs()
    previous = {band: value.copy() for band, value in arrays.items()}
    assert_allclose = np.testing.assert_allclose
    assert_array_equal = np.testing.assert_array_equal

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Python code evaluation is forbidden")

    monkeypatch.setattr(builtins, "eval", forbidden)
    monkeypatch.setattr(builtins, "exec", forbidden)
    values, mask = evaluate_expression("b1 ** 2 + b2", arrays, valid)
    assert_allclose(values, previous[1] ** 2 + previous[2])
    assert mask.all()
    for band in arrays:
        assert_array_equal(arrays[band], previous[band])
