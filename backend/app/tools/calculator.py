"""A safe calculator. It parses the expression into a syntax tree and evaluates only
whitelisted node types, so model output is never passed to eval()."""

import ast
import math
import operator
from typing import Any

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolContext, ToolError, ToolResult

BINARY_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
UNARY_OPS: dict[type[ast.unaryop], Any] = {ast.UAdd: operator.pos, ast.USub: operator.neg}
FUNCTIONS: dict[str, Any] = {
    name: getattr(math, name)
    for name in ("sqrt", "log", "log10", "log2", "exp", "sin", "cos", "tan", "floor", "ceil", "factorial")
} | {"abs": abs, "round": round, "min": min, "max": max}
CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
MAX_EXPONENT = 1000  # 10**1000 is fine; 10**10**10 would hang the server


def evaluate(expression: str) -> float | int:
    try:
        tree = ast.parse(expression.replace("^", "**"), mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"Could not parse expression: {expression!r}") from exc
    return _eval(tree.body)


def _eval(node: ast.AST) -> Any:
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int | float)
        and not isinstance(node.value, bool)
    ):
        return node.value
    if isinstance(node, ast.Name) and node.id in CONSTANTS:
        return CONSTANTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPS:
        return UNARY_OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in BINARY_OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise ToolError("Exponent too large.")
        try:
            return BINARY_OPS[type(node.op)](left, right)
        except ZeroDivisionError as exc:
            raise ToolError("Division by zero.") from exc
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in FUNCTIONS
        and not node.keywords
    ):
        args = [_eval(arg) for arg in node.args]
        if node.func.id == "factorial" and (not args or args[0] > 1000):
            raise ToolError("factorial() argument too large.")
        try:
            return FUNCTIONS[node.func.id](*args)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ToolError(f"{node.func.id}(): {exc}") from exc
    raise ToolError(f"Unsupported expression element: {ast.dump(node)[:60]}")


class Calculator(Tool):
    name = "calculator"
    description = (
        "Evaluate an arithmetic expression exactly. Supports + - * / // % ** (or ^), parentheses, "
        "pi, e, and functions sqrt, log, log10, log2, exp, sin, cos, tan, floor, ceil, factorial, "
        "abs, round, min, max. Use it for any non-trivial math instead of calculating in your head."
    )

    class Args(BaseModel):
        expression: str = Field(max_length=300, description="e.g. '(1250 * 0.07) / 12' or 'sqrt(2) ** 3'")

    async def execute(self, args: "Calculator.Args", context: ToolContext) -> ToolResult:
        try:
            value = evaluate(args.expression)
        except OverflowError as exc:
            raise ToolError("Result is too large.") from exc
        text = f"{value:.12g}" if isinstance(value, float) else str(value)
        if len(text) > 500:
            raise ToolError("Result is too large to display.")
        return ToolResult(content=text, summary=f"{args.expression} = {text}")
