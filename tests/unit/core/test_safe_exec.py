"""Tests for handling untrusted tool arguments."""

import pytest

from app.lib.safe_exec import run_command, safe_math, validate_host

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "expression, expected",
    [("48271 * 9137", 441052127), ("2 + 2*5", 12), ("-3 % 5", 2), ("sqrt(16) + 2**3", 12), ("1 + 2^40", 2**40 + 1)],
)
def test_safe_math(expression, expected):
    assert safe_math(expression) == expected


@pytest.mark.parametrize(
    "expression",
    ["().__class__", "__import__('os')", "open('x')", "9**9**9", "(9**999)**999", "'a' * 9", "1+" * 999],
)
def test_safe_math_refuses(expression):
    with pytest.raises((ValueError, SyntaxError)):
        safe_math(expression)


@pytest.mark.parametrize("host", ["example.com", "8.8.8.8", "::1", "localhost"])
def test_validate_host(host):
    assert validate_host(host) == host


@pytest.mark.parametrize("host", ["x; id", "$(id)", "-f", "a b", "", "a.com|id", "`id`"])
def test_validate_host_refuses(host):
    with pytest.raises(ValueError):
        validate_host(host)


def test_run_command_does_not_use_a_shell():
    assert run_command(["echo", "$(id); ls"]) == "$(id); ls"
