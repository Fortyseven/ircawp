"""
Ping
"""

from ..ToolBase import tool
from app.lib.public_web import resolve_public
from app.lib.safe_exec import run_command, validate_host


# Simple decorator usage - description from docstring
@tool(
    name="network_ping",
    description="Ping a public domain or IP address to check if it's reachable and measure network latency. Returns response times and packet loss information.",
    expertise_areas=[
        "networking",
        "connectivity",
        "diagnostics",
        "latency",
        "availability",
    ],
)
def network_ping(domain_or_ip: str) -> str:
    """
    Perform a ping for a given domain or IP address to test connectivity.

    Args:
        domain_or_ip: The domain name or IP address to ping (e.g., 'google.com', '8.8.8.8')
    """
    try:
        host = validate_host(domain_or_ip)
        # Private addresses are refused, or anyone could map the bot's own network.
        # Ping the checked address: the name might resolve differently next time.
        address = resolve_public(host, 0)[0]
        return f"Pinging {host}:\n" + run_command(["ping", "-c", "2", address])
    except Exception as e:
        return f"Error: could not ping: {e}"
