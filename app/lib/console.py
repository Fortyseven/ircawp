"""Console that can log arbitrary text."""

from rich.console import Console
from rich.errors import MarkupError


class SafeConsole(Console):
    """
    Rich console whose `log` never fails on its input.

    Log lines mix our markup with user, web and model text. Something like
    "[/b]" in that text is invalid markup, which would otherwise raise and fail
    the message being processed.
    """

    def log(self, *objects, _stack_offset: int = 1, **kwargs) -> None:
        # One extra frame, so logs still show the caller's file and line
        offset = _stack_offset + 1
        try:
            super().log(*objects, _stack_offset=offset, **kwargs)
        except MarkupError:
            super().log(*objects, _stack_offset=offset, **{**kwargs, "markup": False})
