"""Safe replacements for `eval` and shell calls on untrusted (LLM-supplied) input."""

import ast
import ipaddress
import math
import operator
import re
import subprocess

_MAX_EXPRESSION_CHARS = 500
_MAX_RESULT_BITS = 10_000

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_CONSTANTS = {"pi": math.pi, "e": math.e}
_FUNCTIONS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "log": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "radians": math.radians,
    "degrees": math.degrees,
    "floor": math.floor,
    "ceil": math.ceil,
}

_HOSTNAME = re.compile(
    r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
)


def _power(base, exponent):
    # Integer powers can grow without limit (9**9**9 would hang the bot)
    if isinstance(base, int) and isinstance(exponent, int):
        if abs(exponent) * max(base.bit_length(), 1) > _MAX_RESULT_BITS:
            raise ValueError("result is too large")
    return base**exponent


def _evaluate(node):
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTANTS:
        return _CONSTANTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_evaluate(node.operand))
    if isinstance(node, ast.BinOp):
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow):
            return _power(left, right)
        if type(node.op) in _BINARY:
            return _BINARY[type(node.op)](left, right)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _FUNCTIONS
        and not node.keywords
    ):
        return _FUNCTIONS[node.func.id](*(_evaluate(arg) for arg in node.args))
    raise ValueError("only numbers, arithmetic and basic math functions are supported")


def safe_math(expression: str) -> int | float:
    """Evaluate an arithmetic expression without executing any Python."""
    if len(expression) > _MAX_EXPRESSION_CHARS:
        raise ValueError("expression is too long")
    # Models often write powers as 2^40. Replaced in the text, not handled as an
    # operator, because Python gives ^ a lower precedence than +.
    expression = expression.strip().replace("^", "**")
    return _evaluate(ast.parse(expression, mode="eval"))


def validate_host(value: str) -> str:
    """Return a bare hostname or IP address, or raise ValueError.

    Rejects anything else, including a leading "-", which would be read as a
    command-line option.
    """
    value = value.strip()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        pass
    if not _HOSTNAME.fullmatch(value):
        raise ValueError(f"not a valid hostname or IP address: {value!r}")
    return value


def run_command(args: list[str], timeout: float = 15) -> str:
    """Run a command without a shell and return its combined output."""
    result = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        errors="replace",
        timeout=timeout,
    )
    return result.stdout.strip() or f"(no output, exit code {result.returncode})"
