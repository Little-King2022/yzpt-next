"""Bounded AST interpretation of raster arithmetic; expressions never execute Python code."""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass

import numpy as np

from ..core import UserError

MAX_LENGTH = 1024
MAX_NODES = 128
MAX_DEPTH = 16
MAX_EXPONENT = 8
_BAND = re.compile(r"b([1-9][0-9]{0,2})\Z", re.ASCII)
_FUNCTIONS = {
    "abs": (1, np.abs), "sqrt": (1, np.sqrt), "log": (1, np.log), "exp": (1, np.exp),
    "minimum": (2, np.minimum), "maximum": (2, np.maximum),
    "where": (3, np.where), "clip": (3, np.clip),
}
_BINARY = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply,
           ast.Div: np.divide, ast.Pow: np.power}
_COMPARE = {ast.Lt: np.less, ast.LtE: np.less_equal, ast.Gt: np.greater,
            ast.GtE: np.greater_equal, ast.Eq: np.equal, ast.NotEq: np.not_equal}


def _error(title: str) -> UserError:
    return UserError(title, "invalid_band_expression")


def _constant(node: ast.AST) -> float | None:
    sign = 1
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        sign = -1 if isinstance(node.op, ast.USub) else 1
        node = node.operand
    if not isinstance(node, ast.Constant) or type(node.value) not in (int, float):
        return None
    try:
        value = sign * float(node.value)
    except (OverflowError, ValueError):
        return None
    return value if math.isfinite(value) else None


@dataclass(frozen=True)
class ParsedExpression:
    tree: ast.Expression
    bands: tuple[int, ...]


def _parse(expression: str, band_count: int) -> ParsedExpression:
    if type(band_count) is not int or band_count < 1:
        raise _error("影像须包含至少一个波段")
    if not isinstance(expression, str) or not expression.strip():
        raise _error("波段算式不能为空")
    if len(expression) > MAX_LENGTH:
        raise _error(f"波段算式不能超过{MAX_LENGTH}个字符")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError) as error:
        raise _error("波段算式语法无效") from error
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise _error("波段算式过于复杂")
    bands = set()

    def validate(node: ast.AST, depth: int = 0) -> None:
        if depth > MAX_DEPTH:
            raise _error("波段算式嵌套层级过深")
        if isinstance(node, ast.Expression):
            validate(node.body, depth + 1)
        elif isinstance(node, ast.Constant):
            if _constant(node) is None:
                raise _error("波段算式只接受有限数值常量")
        elif isinstance(node, ast.Name):
            match = _BAND.fullmatch(node.id)
            if not match or not 1 <= int(match[1]) <= min(band_count, 256):
                raise _error(f"波段引用无效：{node.id}")
            bands.add(int(match[1]))
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            if isinstance(node.op, ast.Pow):
                exponent = _constant(node.right)
                if exponent is None or abs(exponent) > MAX_EXPONENT:
                    raise _error("幂指数须为−8至8之间的字面数值常量")
            validate(node.left, depth + 1)
            validate(node.right, depth + 1)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            validate(node.operand, depth + 1)
        elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
            validate(node.left, depth + 1)
            validate(node.comparators[0], depth + 1)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            definition = _FUNCTIONS.get(node.func.id)
            if definition is None or node.keywords or len(node.args) != definition[0]:
                raise _error("算式函数无效或参数数量不符")
            for argument in node.args:
                validate(argument, depth + 1)
        else:
            raise _error("波段算式包含不支持的操作")

    validate(tree)
    if not bands:
        raise _error("波段算式须引用至少一个影像波段")
    return ParsedExpression(tree, tuple(sorted(bands)))


def validate_expression(expr: str, band_count: int) -> list[int]:
    """Validate syntax and resource limits, returning sorted one-based input bands."""
    return list(_parse(expr, band_count).bands)


def evaluate_expression(
    expr: str, arrays: dict[int, np.ndarray], valid: dict[int, np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    """Evaluate one window using the valid intersection of every referenced band.

    All inputs must have the same window shape. Nonfinite inputs and final outputs
    are missing. Invalid output cells contain zero and are identified by the mask.
    A where branch may guard a domain error, but does not bypass source nodata.
    """
    parsed = _parse(expr, 256)
    shape = None
    values = {}
    output_mask = None
    for band in parsed.bands:
        source, mask = arrays.get(band), valid.get(band)
        if not isinstance(source, np.ndarray) or source.dtype.kind not in "biuf":
            raise _error(f"缺少波段b{band}的数值窗口")
        if not isinstance(mask, np.ndarray) or mask.dtype.kind != "b":
            raise _error(f"缺少波段b{band}的有效像元掩膜")
        if not source.ndim or source.shape != mask.shape or (shape is not None and source.shape != shape):
            raise _error("算式输入的窗口形状不一致")
        shape = source.shape
        values[band] = np.asarray(source, dtype="float64")
        band_mask = np.asarray(mask) & np.isfinite(values[band])
        output_mask = band_mask.copy() if output_mask is None else output_mask & band_mask

    def calculate(node: ast.AST):
        if isinstance(node, ast.Expression):
            return calculate(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return values[int(node.id[1:])]
        if isinstance(node, ast.BinOp):
            return _BINARY[type(node.op)](calculate(node.left), calculate(node.right))
        if isinstance(node, ast.UnaryOp):
            result = calculate(node.operand)
            return np.negative(result) if isinstance(node.op, ast.USub) else result
        if isinstance(node, ast.Compare):
            return _COMPARE[type(node.ops[0])](calculate(node.left), calculate(node.comparators[0]))
        # Only validated, fixed-arity numerical functions can reach this branch.
        return _FUNCTIONS[node.func.id][1](*(calculate(argument) for argument in node.args))

    with np.errstate(all="ignore"):
        result = np.broadcast_to(np.asarray(calculate(parsed.tree), dtype="float64"), shape)
        output_mask &= np.isfinite(result)
        return np.where(output_mask, result, 0.0), output_mask
