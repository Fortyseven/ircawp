"""Calculator."""

from app.lib.safe_exec import safe_math

from ..ToolBase import tool


@tool(
    name="calculator",
    description=(
        "Evaluate a mathematical expression. Supports + - * / // % **, parentheses, "
        "pi, e, and the functions sqrt, log (natural), log10, log2, exp, sin, cos, tan "
        "(radians), radians, degrees, floor, ceil, abs, min, max and round(x, decimals)."
    ),
    expertise_areas=["mathematics", "calculations", "arithmetic", "algebra"],
)
def calculator(expression: str) -> str:
    """
    Evaluate a mathematical expression.

    Args:
        expression: The expression to evaluate, e.g. "round(sqrt(2) * 100, 2)"
    """
    try:
        result = safe_math(expression)
    except Exception as e:
        return f"Error evaluating expression: {e}"
    if isinstance(result, float):
        # Drops floating-point noise: 0.1 + 0.2 is 0.30000000000000004
        result = float(f"{result:.15g}")
    return f"Result: {result}"
