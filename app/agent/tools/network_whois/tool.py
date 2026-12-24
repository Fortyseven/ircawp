"""
Whois
"""

from ..ToolBase import tool
from app.lib.safe_exec import run_command, validate_host


# Simple decorator usage - description from docstring
@tool(
    name="network_whois",
    description="Look up domain registration information using WHOIS. Returns registrant details, registration date, nameservers, and other domain metadata.",
    expertise_areas=[
        "domain-information",
        "dns",
        "registration",
        "network-data",
        "web-infrastructure",
    ],
)
def network_whois(domain: str) -> str:
    """
    Perform a WHOIS lookup for a given domain to retrieve registration information.

    Args:
        domain: The domain name to look up (e.g., 'example.com', 'google.com')
    """
    try:
        return run_command(["whois", validate_host(domain)])
    except Exception as e:
        return f"Error performing WHOIS lookup. -- {e}"
