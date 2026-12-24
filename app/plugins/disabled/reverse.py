"""
Bot plugin that reverses the query string.
"""

from app.agent import Agent


TRIGGERS = ["reverse"]
DESCRIPTION = "Reverses the query string."


def execute(query: str, agent: Agent) -> tuple[str, str]:
    if not query:
        return "No query provided for reverse plugin.", ""

    return query[::-1], ""
